"""
OmniEarth Universal Geospatial & Raster Processing Engine
=========================================================
Provides cloud-native COG windowed AOI clipping, multi-tile mosaicking, CRS
reprojection/resampling, multi-modal stack alignment, SCL/QA_PIXEL cloud-shadow
masking, temporal median compositing, multi-domain spectral index raster generation,
zonal statistics, point sampling, and pure-Python PNG quicklook rendering.
"""

import json
import logging
import struct
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

logger = logging.getLogger(__name__)

try:
    import rasterio
    HAS_RASTERIO = True
except ImportError:  # pragma: no cover
    HAS_RASTERIO = False


DEFAULT_S2_INVALID_SCL = (0, 1, 3, 8, 9, 10)  # nodata, defective, cloud shadow, med/high cloud, cirrus

BAND_ALIASES: Dict[str, Tuple[str, List[str]]] = {
    "nir": ("b08", ["nir", "b8", "b5", "nir08", "b8a"]),
    "red": ("b04", ["red", "b4"]),
    "green": ("b03", ["green", "b3"]),
    "blue": ("b02", ["blue", "b2"]),
    "rededge": ("b05", ["rededge", "b5", "re1"]),
    "swir": ("b11", ["swir16", "swir1", "swir", "b6"]),
    "swir2": ("b12", ["swir22", "swir2", "b7"]),
}


def check_rasterio_available() -> None:
    """Verifies that rasterio is installed before running geospatial conversions."""
    if not HAS_RASTERIO:
        raise ImportError(
            "Geospatial raster processing requires 'rasterio'.\n"
            "Install optional geospatial dependencies using:\n"
            "  pip install 'omniearth[gis]'\n"
            "or with uv:\n"
            "  uv add rasterio"
        )


def _open_raster_uri(source: Union[str, Path]) -> str:
    """Convert HTTP(S)/S3 URLs to GDAL /vsicurl/ or /vsis3/ virtual paths when needed."""
    s = str(source)
    if s.startswith(("http://", "https://")):
        return f"/vsicurl/{s}"
    if s.startswith("s3://"):
        return f"/vsis3/{s[5:]}"
    return s


def _parse_aoi_geometries(aoi: Any) -> List[Dict[str, Any]]:
    """Normalize bbox, GeoJSON string/path, Feature, FeatureCollection, or Geometry into GeoJSON geometry dicts."""
    if isinstance(aoi, (list, tuple)) and len(aoi) == 4:
        w, s, e, n = [float(x) for x in aoi]
        return [{
            "type": "Polygon",
            "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
        }]

    obj = aoi
    if isinstance(aoi, Path) or (isinstance(aoi, str) and not aoi.lstrip().startswith("{")):
        with open(aoi, "r", encoding="utf-8") as f:
            obj = json.load(f)
    elif isinstance(aoi, str):
        obj = json.loads(aoi)

    if not isinstance(obj, dict):
        raise ValueError("Unsupported AOI format. Expected bbox [w, s, e, n] or GeoJSON.")

    gtype = obj.get("type")
    if gtype == "FeatureCollection":
        return [feat["geometry"] for feat in obj.get("features", []) if feat.get("geometry")]
    if gtype == "Feature":
        return [obj["geometry"]] if obj.get("geometry") else []
    if "coordinates" in obj:
        return [obj]
    raise ValueError("Unsupported GeoJSON structure for AOI.")


def _resampling_enum(name: str):
    from rasterio.enums import Resampling
    mapping = {
        "nearest": Resampling.nearest,
        "bilinear": Resampling.bilinear,
        "cubic": Resampling.cubic,
        "average": Resampling.average,
        "mode": Resampling.mode,
    }
    key = name.lower()
    if key not in mapping:
        raise ValueError(f"Unsupported resampling method '{name}'. Supported: {', '.join(mapping)}")
    return mapping[key]


def _write_geotiff(
    out_path: Union[str, Path],
    data: Any,
    profile: Dict[str, Any],
    cog: bool = False,
) -> str:
    """Write a 2D or 3D NumPy array to a tiled GeoTIFF (with overviews if cog=True)."""
    check_rasterio_available()
    from rasterio.enums import Resampling

    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    arr = data if data.ndim == 3 else data[None, ...]

    write_profile = dict(profile)
    write_profile.update(
        driver="GTiff",
        count=arr.shape[0],
        height=arr.shape[1],
        width=arr.shape[2],
        compress=write_profile.get("compress") or "deflate",
    )
    if arr.shape[1] >= 256 and arr.shape[2] >= 256:
        write_profile.setdefault("tiled", True)
        write_profile.setdefault("blockxsize", 256)
        write_profile.setdefault("blockysize", 256)
    else:
        write_profile.pop("tiled", None)
        write_profile.pop("blockxsize", None)
        write_profile.pop("blockysize", None)

    with rasterio.open(out_p, "w", **write_profile) as dst:
        dst.write(arr)
        if cog and min(arr.shape[1], arr.shape[2]) >= 4:
            factors = [f for f in (2, 4, 8, 16) if min(arr.shape[1], arr.shape[2]) // f >= 1]
            if factors:
                dst.build_overviews(factors, Resampling.average)
                dst.update_tags(ns="rio_overview", resampling="average")

    return str(out_p.resolve())


def clip_raster_to_aoi(
    source: Union[str, Path],
    aoi: Any,
    output_path: Union[str, Path],
    cog: bool = False,
) -> str:
    """
    Clip a local raster or remote Cloud-Optimized GeoTIFF (COG) URL to an AOI
    using windowed reads (for HTTP/S3 byte-range streaming) and polygon masking.
    """
    check_rasterio_available()
    import numpy as np
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom
    from rasterio.windows import Window, from_bounds
    from shapely.geometry import shape

    geoms_4326 = _parse_aoi_geometries(aoi)
    if not geoms_4326:
        raise ValueError("AOI contains no valid geometries to clip.")

    uri = _open_raster_uri(source)
    with rasterio.open(uri) as src:
        geoms_src = [transform_geom("EPSG:4326", src.crs, g) for g in geoms_4326]
        bounds_list = [shape(g).bounds for g in geoms_src]
        minx = min(b[0] for b in bounds_list)
        miny = min(b[1] for b in bounds_list)
        maxx = max(b[2] for b in bounds_list)
        maxy = max(b[3] for b in bounds_list)

        raw_win = from_bounds(minx, miny, maxx, maxy, transform=src.transform)
        clipped_win = raw_win.intersection(Window(0, 0, src.width, src.height))
        col_off = int(clipped_win.col_off)
        row_off = int(clipped_win.row_off)
        width = max(1, int(round(clipped_win.width)))
        height = max(1, int(round(clipped_win.height)))
        win = Window(col_off, row_off, min(width, src.width - col_off), min(height, src.height - row_off))

        win_transform = src.window_transform(win)
        arr = src.read(window=win)

        mask_outside = geometry_mask(
            geoms_src,
            transform=win_transform,
            invert=False,
            out_shape=(arr.shape[1], arr.shape[2]),
            all_touched=True,
        )

        nodata_val = src.nodata if src.nodata is not None else (np.nan if np.issubdtype(arr.dtype, np.floating) else 0)
        if np.any(mask_outside):
            arr = arr.copy()
            arr[:, mask_outside] = nodata_val

        profile = src.profile.copy()
        profile.update(transform=win_transform, nodata=nodata_val)
        return _write_geotiff(output_path, arr, profile, cog=cog)


def mosaic_rasters(
    input_paths: Sequence[Union[str, Path]],
    output_path: Union[str, Path],
    cog: bool = False,
) -> str:
    """Merge multiple overlapping or adjacent raster tiles into a single mosaic GeoTIFF/COG."""
    check_rasterio_available()
    from rasterio.merge import merge

    if not input_paths:
        raise ValueError("mosaic_rasters requires at least one input raster path.")

    datasets = [rasterio.open(_open_raster_uri(p)) for p in input_paths]
    try:
        mosaic_arr, out_transform = merge(datasets)
        profile = datasets[0].profile.copy()
        profile.update(transform=out_transform)
        return _write_geotiff(output_path, mosaic_arr, profile, cog=cog)
    finally:
        for ds in datasets:
            ds.close()


def reproject_and_resample(
    input_path: Union[str, Path],
    output_path: Union[str, Path],
    dst_crs: str = "EPSG:4326",
    resolution: Optional[Union[float, Tuple[float, float]]] = None,
    resampling: str = "bilinear",
    cog: bool = False,
) -> str:
    """Reproject a raster to a target CRS and/or resample to a target spatial resolution."""
    check_rasterio_available()
    import numpy as np
    from rasterio.warp import calculate_default_transform, reproject

    resamp = _resampling_enum(resampling)
    with rasterio.open(_open_raster_uri(input_path)) as src:
        transform, width, height = calculate_default_transform(
            src.crs,
            dst_crs,
            src.width,
            src.height,
            *src.bounds,
            resolution=resolution,
        )
        dst_arr = np.empty((src.count, height, width), dtype=src.dtypes[0])
        for b in range(1, src.count + 1):
            reproject(
                source=rasterio.band(src, b),
                destination=dst_arr[b - 1],
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=transform,
                dst_crs=dst_crs,
                resampling=resamp,
            )
        profile = src.profile.copy()
        profile.update(crs=dst_crs, transform=transform)
        return _write_geotiff(output_path, dst_arr, profile, cog=cog)


def _read_aligned_band(src: Any, band: int, dst_crs: Any, dst_transform: Any, height: int, width: int, resampling: str = "bilinear"):
    """Read a band reprojected onto an exact reference grid when CRS/transform/shape differ."""
    import numpy as np
    from rasterio.warp import reproject

    if src.crs == dst_crs and src.transform == dst_transform and src.height == height and src.width == width:
        return src.read(band).astype("float32")

    out = np.empty((height, width), dtype="float32")
    reproject(
        source=rasterio.band(src, band),
        destination=out,
        src_transform=src.transform,
        src_crs=src.crs,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        resampling=_resampling_enum(resampling),
    )
    return out


def align_stack(
    input_paths: Sequence[Union[str, Path]],
    output_path: Union[str, Path],
    reference_path: Optional[Union[str, Path]] = None,
    resampling: str = "bilinear",
    cog: bool = False,
) -> str:
    """
    Align heterogeneous multi-modal rasters onto one shared pixel grid (CRS, transform, dimensions)
    and stack them into a single multi-band GeoTIFF/COG.
    """
    check_rasterio_available()
    import numpy as np

    if not input_paths:
        raise ValueError("align_stack requires at least one input raster.")

    ref = reference_path or input_paths[0]
    with rasterio.open(_open_raster_uri(ref)) as ref_ds:
        dst_crs = ref_ds.crs
        dst_transform = ref_ds.transform
        height = ref_ds.height
        width = ref_ds.width
        profile = ref_ds.profile.copy()

    bands_out = []
    for p in input_paths:
        with rasterio.open(_open_raster_uri(p)) as src:
            for b in range(1, src.count + 1):
                bands_out.append(_read_aligned_band(src, b, dst_crs, dst_transform, height, width, resampling))

    stack = np.stack(bands_out, axis=0).astype("float32")
    profile.update(dtype="float32", crs=dst_crs, transform=dst_transform)
    return _write_geotiff(output_path, stack, profile, cog=cog)


def apply_quality_mask(
    raster_path: Union[str, Path],
    mask_path: Union[str, Path],
    output_path: Union[str, Path],
    sensor: str = "s2_scl",
    invalid_values: Optional[Sequence[int]] = None,
    cog: bool = False,
) -> Dict[str, Any]:
    """
    Mask clouds, cloud shadows, cirrus, or defective pixels using Sentinel-2 SCL
    or Landsat QA_PIXEL bitflags. Returns summary stats and output file path.
    """
    check_rasterio_available()
    import numpy as np

    sensor_key = sensor.lower()
    if sensor_key not in ("s2_scl", "landsat_qa"):
        raise ValueError("Unsupported quality mask sensor. Use 's2_scl' or 'landsat_qa'.")

    with rasterio.open(_open_raster_uri(raster_path)) as src, rasterio.open(_open_raster_uri(mask_path)) as msrc:
        arr = src.read().astype("float32")
        mask_band = _read_aligned_band(
            msrc, 1, src.crs, src.transform, src.height, src.width, resampling="nearest"
        ).astype("int64")

        if sensor_key == "s2_scl":
            bad_classes = tuple(invalid_values) if invalid_values is not None else DEFAULT_S2_INVALID_SCL
            is_invalid = np.isin(mask_band, bad_classes)
        else:
            # Landsat Collection 2 QA_PIXEL bits: 1=dilated cloud, 2=cirrus, 3=cloud, 4=cloud shadow
            is_invalid = (mask_band & 0b11110) != 0

        if src.nodata is not None:
            is_invalid = is_invalid | (arr[0] == src.nodata)

        arr[:, is_invalid] = np.nan
        profile = src.profile.copy()
        profile.update(dtype="float32", nodata=float("nan"))
        out = _write_geotiff(output_path, arr, profile, cog=cog)

        total_px = int(mask_band.size)
        valid_px = int(np.sum(~is_invalid))
        valid_pct = round((valid_px / total_px) * 100.0, 2) if total_px > 0 else 0.0
        return {
            "output_path": out,
            "valid_pixels": valid_px,
            "total_pixels": total_px,
            "valid_pixel_pct": valid_pct,
        }


def temporal_median_composite(
    raster_paths: Sequence[Union[str, Path]],
    output_path: Union[str, Path],
    nodata: Optional[float] = None,
    cog: bool = False,
) -> str:
    """Compute a per-pixel NaN-safe temporal median composite across multiple co-registered dates."""
    check_rasterio_available()
    import numpy as np

    if not raster_paths:
        raise ValueError("temporal_median_composite requires at least one raster path.")

    with rasterio.open(_open_raster_uri(raster_paths[0])) as ref_ds:
        dst_crs = ref_ds.crs
        dst_transform = ref_ds.transform
        height = ref_ds.height
        width = ref_ds.width
        profile = ref_ds.profile.copy()
        band_count = ref_ds.count

    per_band_medians = []
    for b in range(1, band_count + 1):
        slices = []
        for p in raster_paths:
            with rasterio.open(_open_raster_uri(p)) as src:
                arr = _read_aligned_band(src, b, dst_crs, dst_transform, height, width)
                nd = nodata if nodata is not None else src.nodata
                if nd is not None and not np.isnan(nd):
                    arr[arr == nd] = np.nan
                slices.append(arr)
        stack = np.stack(slices, axis=0)
        per_band_medians.append(np.nanmedian(stack, axis=0).astype("float32"))

    out_arr = np.stack(per_band_medians, axis=0)
    profile.update(dtype="float32", nodata=float("nan"))
    return _write_geotiff(output_path, out_arr, profile, cog=cog)


def create_rgb_composite(
    red_path: Union[str, Path],
    green_path: Union[str, Path],
    blue_path: Union[str, Path],
    output_path: Union[str, Path],
    compress: str = "deflate",
    cog: bool = False,
) -> str:
    """
    Combines Red, Green, and Blue single-band raster files into a 3-band GeoTIFF composite.
    Preserves spatial CRS, resolution, and georeferencing metadata.
    """
    check_rasterio_available()
    import numpy as np

    r_p = Path(red_path)
    g_p = Path(green_path)
    b_p = Path(blue_path)
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with rasterio.open(r_p) as src_r, rasterio.open(g_p) as src_g, rasterio.open(b_p) as src_b:
        profile = src_r.profile.copy()
        profile.update(compress=compress)
        r_data = src_r.read(1)
        g_data = src_g.read(1)
        b_data = src_b.read(1)
        arr = np.stack([r_data, g_data, b_data], axis=0)

    resolved = _write_geotiff(out_p, arr, profile, cog=cog)
    try:
        from rasterio.enums import ColorInterp
        with rasterio.open(resolved, "r+") as dst:
            dst.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
    except Exception:  # pragma: no cover
        pass
    return resolved


def calculate_index_raster(
    index_name: str,
    band_paths: Dict[str, Union[str, Path]],
    output_path: Union[str, Path],
    l_factor: float = 0.5,
    scale: float = 1.0,
    cog: bool = False,
) -> str:
    """
    Compute any spectral index supported in omniearth.indices on GeoTIFF raster bands
    and write a georeferenced float32 GeoTIFF/COG output.
    """
    check_rasterio_available()
    from omniearth.indices import INDEX_REQUIRED_BANDS, SUPPORTED_INDICES, evaluate_index

    idx = index_name.lower()
    if idx not in INDEX_REQUIRED_BANDS:
        raise ValueError(f"Unsupported index '{index_name}'. Supported indices: {', '.join(SUPPORTED_INDICES)}")

    normalized = {k.lower(): v for k, v in band_paths.items() if v is not None}
    req = INDEX_REQUIRED_BANDS[idx]
    missing = [b for b in req if b not in normalized]
    if missing:
        raise ValueError(f"Missing required band raster(s) for {idx.upper()}: {', '.join(missing)}")

    ref_key = req[0]
    with rasterio.open(_open_raster_uri(normalized[ref_key])) as ref_ds:
        dst_crs = ref_ds.crs
        dst_transform = ref_ds.transform
        height = ref_ds.height
        width = ref_ds.width
        profile = ref_ds.profile.copy()

    arrays: Dict[str, Any] = {}
    for b_key in req:
        with rasterio.open(_open_raster_uri(normalized[b_key])) as src:
            arr = _read_aligned_band(src, 1, dst_crs, dst_transform, height, width)
            if scale != 1.0:
                arr = arr * float(scale)
            arrays[b_key] = arr

    result = evaluate_index(idx, **arrays, l_factor=l_factor).astype("float32")
    profile.update(dtype="float32", nodata=float("nan"))
    return _write_geotiff(output_path, result, profile, cog=cog)


def calculate_ndvi(
    red_path: Union[str, Path],
    nir_path: Union[str, Path],
    output_path: Union[str, Path],
    cog: bool = False,
) -> str:
    """Computes Normalized Difference Vegetation Index (NDVI) raster GeoTIFF."""
    return calculate_index_raster(
        "ndvi",
        {"red": red_path, "nir": nir_path},
        output_path=output_path,
        cog=cog,
    )


def calculate_dnbr(
    pre_nbr_path: Union[str, Path],
    post_nbr_path: Union[str, Path],
    output_path: Union[str, Path],
    cog: bool = False,
) -> str:
    """Compute Differenced Normalized Burn Ratio (dNBR = pre_NBR - post_NBR) GeoTIFF."""
    check_rasterio_available()
    with rasterio.open(_open_raster_uri(pre_nbr_path)) as pre_ds, rasterio.open(_open_raster_uri(post_nbr_path)) as post_ds:
        pre_arr = pre_ds.read(1).astype("float32")
        post_arr = _read_aligned_band(
            post_ds, 1, pre_ds.crs, pre_ds.transform, pre_ds.height, pre_ds.width
        )
        dnbr = (pre_arr - post_arr).astype("float32")
        profile = pre_ds.profile.copy()
        profile.update(dtype="float32", nodata=float("nan"))
        return _write_geotiff(output_path, dnbr, profile, cog=cog)


def _discover_bands(files: Sequence[Path]) -> Dict[str, Path]:
    """Locate matching band files inside a downloaded scene folder or file list."""
    found: Dict[str, Path] = {}
    for canonical, (primary, alts) in BAND_ALIASES.items():
        candidates = [primary.lower()] + [a.lower() for a in alts]
        for f in files:
            fname = f.name.lower()
            if f.suffix.lower() not in (".jp2", ".tif", ".tiff"):
                continue
            matched = False
            for c in candidates:
                if f"_{c}_" in fname or f"_{c}." in fname or fname.startswith(f"{c}_") or fname.startswith(f"{c}."):
                    matched = True
                    break
                if f"-{c}-" in fname or f"-{c}." in fname:
                    matched = True
                    break
            if matched:
                found[canonical] = f
                break
    return found


def compute_index_from_downloaded(
    directory_or_files: Union[str, Path, Sequence[Union[str, Path]]],
    index_name: str,
    output_path: Optional[Union[str, Path]] = None,
    l_factor: float = 0.5,
    scale: float = 1.0,
    cog: bool = False,
) -> str:
    """Auto-discover bands in a downloaded scene directory/list and generate any spectral index GeoTIFF."""
    check_rasterio_available()
    if isinstance(directory_or_files, (list, tuple)):
        files = [Path(f) for f in directory_or_files]
        directory = files[0].parent if files else Path(".")
    else:
        directory = Path(directory_or_files)
        files = sorted(directory.glob("*.*"))

    band_paths = _discover_bands(files)
    out = Path(output_path) if output_path else (directory / f"{directory.name}_{index_name.upper()}.tif")
    return calculate_index_raster(
        index_name=index_name,
        band_paths=band_paths,
        output_path=out,
        l_factor=l_factor,
        scale=scale,
        cog=cog,
    )


def create_composite_from_downloaded(
    directory_or_files: Union[str, Path, List[Union[str, Path]]],
    composite_type: str = "rgb",
    output_path: Optional[Union[str, Path]] = None,
    cog: bool = False,
) -> Optional[str]:
    """
    Finds matching band files in a directory or list of file paths and merges them
    into a 3-band GeoTIFF composite.
    Supported types: 'rgb'/'true-color', 'false-color'/'cir', 'swir'/'geology'.
    """
    check_rasterio_available()

    if isinstance(directory_or_files, (list, tuple)):
        files = [Path(f) for f in directory_or_files]
        directory = files[0].parent if files else Path(".")
    else:
        directory = Path(directory_or_files)
        files = list(directory.glob("*.*"))

    band_paths = _discover_bands(files)

    c_type = composite_type.lower()
    if c_type in ("rgb", "true-color"):
        keys = ("red", "green", "blue")
        suffix = "RGB"
    elif c_type in ("false-color", "cir"):
        keys = ("nir", "red", "green")
        suffix = "FalseColor"
    elif c_type in ("swir", "geology"):
        keys = ("swir2", "nir", "red")
        suffix = "SWIR"
    else:
        raise ValueError(f"Unsupported composite type: '{composite_type}'. Supported: 'rgb', 'false-color', 'swir'")

    slot_labels = ("Red/NIR band", "Green/Red band", "Blue/Green band")
    missing = [slot_labels[i] for i, k in enumerate(keys) if k not in band_paths]
    if missing:
        raise FileNotFoundError(
            f"Cannot create {composite_type} composite: missing band file(s): {', '.join(missing)}"
        )

    out = Path(output_path) if output_path else (directory / f"{directory.name}_{suffix}.tif")
    return create_rgb_composite(
        band_paths[keys[0]],
        band_paths[keys[1]],
        band_paths[keys[2]],
        out,
        cog=cog,
    )


def compute_zonal_stats(
    raster_path: Union[str, Path],
    aoi: Any,
    band: int = 1,
) -> List[Dict[str, Any]]:
    """
    Compute zonal statistics (count, valid_count, valid_pct, min, max, mean, median, std, sum)
    for one or more AOI polygons/bboxes over a raster.
    """
    check_rasterio_available()
    import numpy as np
    from rasterio.mask import mask as rio_mask
    from rasterio.warp import transform_geom

    geoms_4326 = _parse_aoi_geometries(aoi)
    if not geoms_4326:
        return []

    results = []
    with rasterio.open(_open_raster_uri(raster_path)) as src:
        nodata = src.nodata
        for idx, g_4326 in enumerate(geoms_4326):
            g_src = transform_geom("EPSG:4326", src.crs, g_4326)
            masked_arr, _ = rio_mask(src, [g_src], crop=True, filled=False, indexes=band)
            raw_vals = masked_arr.compressed() if np.ma.isMaskedArray(masked_arr) else masked_arr.ravel()
            vals = raw_vals.astype("float64")
            total_count = int(vals.size)

            valid_mask = ~np.isnan(vals)
            if nodata is not None and not np.isnan(nodata):
                valid_mask = valid_mask & (vals != float(nodata))
            valid_vals = vals[valid_mask]
            valid_count = int(valid_vals.size)

            if valid_count == 0:
                results.append({
                    "feature_index": idx,
                    "count": total_count,
                    "valid_count": 0,
                    "valid_pct": 0.0,
                    "min": None,
                    "max": None,
                    "mean": None,
                    "median": None,
                    "std": None,
                    "sum": None,
                })
            else:
                results.append({
                    "feature_index": idx,
                    "count": total_count,
                    "valid_count": valid_count,
                    "valid_pct": round((valid_count / total_count) * 100.0, 2) if total_count else 100.0,
                    "min": float(np.min(valid_vals)),
                    "max": float(np.max(valid_vals)),
                    "mean": float(np.mean(valid_vals)),
                    "median": float(np.median(valid_vals)),
                    "std": float(np.std(valid_vals)),
                    "sum": float(np.sum(valid_vals)),
                })
    return results


def sample_raster_points(
    raster_path: Union[str, Path],
    points: Sequence[Tuple[float, float]],
    band: int = 1,
) -> List[Dict[str, Any]]:
    """Sample raster pixel values at (lon, lat) EPSG:4326 coordinates."""
    check_rasterio_available()
    import numpy as np
    from rasterio.warp import transform

    if not points:
        return []

    lons = [float(p[0]) for p in points]
    lats = [float(p[1]) for p in points]

    with rasterio.open(_open_raster_uri(raster_path)) as src:
        xs, ys = transform("EPSG:4326", src.crs, lons, lats)
        sampled = list(src.sample(list(zip(xs, ys)), indexes=band))
        nodata = src.nodata
        records = []
        for lon, lat, arr in zip(lons, lats, sampled):
            val = float(arr[0])
            if np.isnan(val) or (nodata is not None and not np.isnan(nodata) and val == float(nodata)):
                out_val: Optional[float] = None
            else:
                out_val = val
            records.append({"lon": lon, "lat": lat, "value": out_val})
        return records


def _encode_png_rgb(rgb_uint8: Any) -> bytes:
    """Encode an (H, W, 3) uint8 NumPy array into PNG bytes using pure Python stdlib zlib/struct."""
    height, width, _ = rgb_uint8.shape
    raw_rows = b"".join(b"\x00" + rgb_uint8[r].tobytes() for r in range(height))
    compressed = zlib.compress(raw_rows, level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")


def create_quicklook_png(
    raster_path: Union[str, Path],
    output_path: Union[str, Path],
    bands: Optional[Tuple[int, int, int]] = None,
    max_size: int = 512,
) -> str:
    """
    Generate a percentile-stretched (2-98%) RGB or grayscale PNG quicklook thumbnail
    from any GeoTIFF/COG without requiring PIL or matplotlib.
    """
    check_rasterio_available()
    import numpy as np
    from rasterio.enums import Resampling

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with rasterio.open(_open_raster_uri(raster_path)) as src:
        scale = min(1.0, float(max_size) / max(src.width, src.height))
        out_h = max(1, int(round(src.height * scale)))
        out_w = max(1, int(round(src.width * scale)))

        if bands is not None:
            band_idx = bands
        elif src.count >= 3:
            band_idx = (1, 2, 3)
        else:
            band_idx = (1, 1, 1)

        channels = []
        for b in band_idx:
            arr = src.read(b, out_shape=(out_h, out_w), resampling=Resampling.bilinear).astype("float32")
            valid = ~np.isnan(arr)
            if src.nodata is not None and not np.isnan(src.nodata):
                valid = valid & (arr != float(src.nodata))
            if np.any(valid):
                lo, hi = np.percentile(arr[valid], [2.0, 98.0])
                span = (hi - lo) if (hi - lo) > 1e-8 else 1.0
                norm = np.clip((arr - lo) / span, 0.0, 1.0)
                norm[~valid] = 0.0
                u8 = (norm * 255.0).astype("uint8")
            else:
                u8 = np.zeros((out_h, out_w), dtype="uint8")
            channels.append(u8)

    rgb = np.stack(channels, axis=-1)
    out_p.write_bytes(_encode_png_rgb(rgb))
    return str(out_p.resolve())
