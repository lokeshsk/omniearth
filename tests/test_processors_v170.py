import json
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from omniearth.indices import (
    SUPPORTED_INDICES,
    calculate_awei,
    calculate_bai,
    calculate_dvi,
    calculate_gemi,
    calculate_kndvi,
    calculate_ndbi,
    calculate_ndpi,
    calculate_ndsi,
    calculate_nirv,
    calculate_osavi,
    calculate_rvi,
    compute_spectral_index,
    evaluate_index,
)
from omniearth.processors import (
    _open_raster_uri,
    _parse_aoi_geometries,
    align_stack,
    apply_quality_mask,
    calculate_dnbr,
    calculate_index_raster,
    clip_raster_to_aoi,
    compute_index_from_downloaded,
    compute_zonal_stats,
    create_quicklook_png,
    mosaic_rasters,
    reproject_and_resample,
    sample_raster_points,
    temporal_median_composite,
)


def _write_raster(path: Path, data: np.ndarray, origin=(78.50, 20.72), res=0.01, crs="EPSG:4326", nodata=None):
    arr = data if data.ndim == 3 else data[None, ...]
    transform = from_origin(origin[0], origin[1], res, res)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=arr.shape[1],
        width=arr.shape[2],
        count=arr.shape[0],
        dtype=arr.dtype,
        crs=crs,
        transform=transform,
        nodata=nodata,
    ) as dst:
        dst.write(arr)


def test_all_23_spectral_indices_accuracy_and_helpers():
    n, r, g, b, re, s, s2 = 0.6, 0.2, 0.3, 0.1, 0.35, 0.25, 0.125

    ndvi = (n - r) / (n + r)
    assert evaluate_index("ndvi", nir=n, red=r) == pytest.approx(ndvi, rel=1e-5)
    assert calculate_kndvi(n, r)["mean"] == pytest.approx(np.tanh(ndvi ** 2), rel=1e-5)
    assert calculate_rvi(n, r)["mean"] == pytest.approx(n / r, rel=1e-5)
    assert calculate_dvi(n, r)["mean"] == pytest.approx(n - r, rel=1e-5)
    assert calculate_osavi(n, r)["mean"] == pytest.approx((n - r) / (n + r + 0.16), rel=1e-5)
    combo = 0.74 * r + 0.26 * s
    assert calculate_ndpi(n, r, s)["mean"] == pytest.approx((n - combo) / (n + combo), rel=1e-5)
    assert calculate_nirv(n, r)["mean"] == pytest.approx(n * ndvi, rel=1e-5)

    eta = (2.0 * (n ** 2 - r ** 2) + 1.5 * n + 0.5 * r) / (n + r + 0.5)
    expected_gemi = eta * (1.0 - 0.25 * eta) - (r - 0.125) / (1.0 - r)
    assert calculate_gemi(n, r)["mean"] == pytest.approx(expected_gemi, rel=1e-5)

    assert calculate_ndsi(g, s)["mean"] == pytest.approx((g - s) / (g + s), rel=1e-5)
    assert calculate_ndbi(n, s)["mean"] == pytest.approx((s - n) / (s + n), rel=1e-5)
    assert calculate_awei(g, n, s)["mean"] == pytest.approx(4.0 * (g - s) - (0.25 * n + 2.75 * s), rel=1e-5)
    assert calculate_bai(n, r)["mean"] == pytest.approx(1.0 / ((0.1 - r) ** 2 + (0.06 - n) ** 2), rel=1e-5)
    assert compute_spectral_index("clay_ratio", swir=s, swir2=s2)["mean"] == pytest.approx(s / s2, rel=1e-5)
    assert compute_spectral_index("iron_oxide", red=r, blue=b)["mean"] == pytest.approx(r / b, rel=1e-5)
    assert compute_spectral_index("ferrous", nir=n, swir=s)["mean"] == pytest.approx(s / n, rel=1e-5)

    # Array / sequence input without nir
    ndsi_seq = compute_spectral_index("ndsi", green=[0.6, 0.4], swir=[0.2, 0.2])
    assert len(ndsi_seq["data"]) == 2
    assert ndsi_seq["mean"] > 0

    # NumPy array evaluation (exercises _is_array_like / np.tanh / np.sqrt)
    arr_n = np.array([[0.6, 0.7]], dtype="float32")
    arr_r = np.array([[0.2, 0.1]], dtype="float32")
    assert evaluate_index("kndvi", nir=arr_n, red=arr_r).shape == (1, 2)
    assert evaluate_index("msavi", nir=arr_n, red=arr_r).shape == (1, 2)
    assert len(SUPPORTED_INDICES) == 23

    with pytest.raises(ValueError, match="Missing required band"):
        evaluate_index("clay_ratio", swir=0.4)


def test_uri_and_aoi_parsers(tmp_path):
    assert _open_raster_uri("https://example.com/a.tif") == "/vsicurl/https://example.com/a.tif"
    assert _open_raster_uri("s3://bucket/a.tif") == "/vsis3/bucket/a.tif"
    assert _open_raster_uri("/tmp/a.tif") == "/tmp/a.tif"

    fc_file = tmp_path / "aoi.geojson"
    geom = {"type": "Polygon", "coordinates": [[[78.5, 20.6], [78.6, 20.6], [78.6, 20.7], [78.5, 20.7], [78.5, 20.6]]]}
    fc_file.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geom}]}))
    assert len(_parse_aoi_geometries(str(fc_file))) == 1
    assert len(_parse_aoi_geometries(json.dumps({"type": "Feature", "geometry": geom}))) == 1
    assert len(_parse_aoi_geometries(geom)) == 1

    with pytest.raises(ValueError, match="Unsupported AOI"):
        _parse_aoi_geometries(12345)
    with pytest.raises(ValueError, match="Unsupported GeoJSON"):
        _parse_aoi_geometries({"type": "Unknown"})


def test_clip_mosaic_reproject_and_align(tmp_path):
    # Large 300x300 raster for tiled + COG overviews path (>= 256)
    big = np.arange(300 * 300, dtype="float32").reshape(300, 300)
    big_tif = tmp_path / "big.tif"
    _write_raster(big_tif, big, origin=(78.0, 21.0), res=0.005)

    # Clip directly with COG overviews
    clipped = clip_raster_to_aoi(
        big_tif,
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[78.1, 19.6], [79.4, 19.6], [79.4, 20.9], [78.1, 20.9], [78.1, 19.6]]]}},
        tmp_path / "clipped_cog.tif",
        cog=True,
    )
    with rasterio.open(clipped) as ds:
        assert ds.width < 300
        assert ds.overviews(1)

    with pytest.raises(ValueError, match="no valid geometries"):
        clip_raster_to_aoi(big_tif, {"type": "FeatureCollection", "features": []}, tmp_path / "bad.tif")

    # Adjacent tiles mosaic
    t1 = tmp_path / "tile1.tif"
    t2 = tmp_path / "tile2.tif"
    _write_raster(t1, np.full((10, 10), 10.0, dtype="float32"), origin=(78.0, 20.1), res=0.01)
    _write_raster(t2, np.full((10, 10), 20.0, dtype="float32"), origin=(78.1, 20.1), res=0.01)
    mosaic_out = mosaic_rasters([t1, t2], tmp_path / "mosaic.tif", cog=True)
    with rasterio.open(mosaic_out) as mds:
        assert mds.width == 20

    with pytest.raises(ValueError, match="at least one input"):
        mosaic_rasters([], tmp_path / "empty.tif")

    # Reproject & resample
    reproj_out = reproject_and_resample(
        t1,
        tmp_path / "utm.tif",
        dst_crs="EPSG:32644",
        resolution=1000.0,
        resampling="bilinear",
    )
    with rasterio.open(reproj_out) as rds:
        assert rds.crs.to_epsg() == 32644

    with pytest.raises(ValueError, match="Unsupported resampling"):
        reproject_and_resample(t1, tmp_path / "bad_resamp.tif", resampling="magic")

    # Align heterogeneous grid (t2 has different origin than t1) onto t1
    stacked_out = align_stack([t1, t2], tmp_path / "stack.tif", reference_path=t1)
    with rasterio.open(stacked_out) as sds:
        assert sds.count == 2
        assert sds.shape == (10, 10)

    with pytest.raises(ValueError, match="at least one input"):
        align_stack([], tmp_path / "empty_stack.tif")


def test_quality_mask_temporal_composite_and_raster_indices(tmp_path):
    raster_p = tmp_path / "reflectance.tif"
    scl_p = tmp_path / "scl.tif"
    qa_p = tmp_path / "qa.tif"

    _write_raster(raster_p, np.full((10, 10), 0.5, dtype="float32"), nodata=-9999.0)
    scl = np.full((10, 10), 4, dtype="uint8")  # 4 = vegetation (valid)
    scl[:2, :] = 9  # high probability cloud (20% invalid)
    _write_raster(scl_p, scl)

    res_scl = apply_quality_mask(raster_p, scl_p, tmp_path / "masked_scl.tif", sensor="s2_scl")
    assert res_scl["valid_pixel_pct"] == 80.0
    assert res_scl["valid_pixels"] == 80

    qa = np.zeros((10, 10), dtype="uint16")
    qa[0, :] = 1 << 3  # Landsat cloud bit
    _write_raster(qa_p, qa)
    res_qa = apply_quality_mask(raster_p, qa_p, tmp_path / "masked_qa.tif", sensor="landsat_qa")
    assert res_qa["valid_pixel_pct"] == 90.0

    with pytest.raises(ValueError, match="Unsupported quality mask sensor"):
        apply_quality_mask(raster_p, scl_p, tmp_path / "bad.tif", sensor="modis_qc")

    # Temporal median composite
    d1 = tmp_path / "d1.tif"
    d2 = tmp_path / "d2.tif"
    d3 = tmp_path / "d3.tif"
    _write_raster(d1, np.full((6, 6), 0.2, dtype="float32"), nodata=-9999.0)
    arr2 = np.full((6, 6), 0.4, dtype="float32")
    arr2[0, 0] = -9999.0
    _write_raster(d2, arr2, nodata=-9999.0)
    _write_raster(d3, np.full((6, 6), 0.6, dtype="float32"), nodata=-9999.0)

    comp = temporal_median_composite([d1, d2, d3], tmp_path / "median.tif")
    with rasterio.open(comp) as cds:
        data = cds.read(1)
        assert data[1, 1] == pytest.approx(0.4, rel=1e-4)
        assert data[0, 0] == pytest.approx(0.4, rel=1e-4)

    with pytest.raises(ValueError, match="at least one raster"):
        temporal_median_composite([], tmp_path / "empty_med.tif")

    # Generic raster spectral index + scale + directory discovery + dNBR
    scene_dir = tmp_path / "S2_SCENE"
    scene_dir.mkdir()
    (scene_dir / "metadata.json").write_text("{}")
    _write_raster(scene_dir / "S2_B08_10m.tif", np.full((8, 8), 6000.0, dtype="float32"))
    _write_raster(scene_dir / "S2_B04_10m.tif", np.full((8, 8), 2000.0, dtype="float32"))
    _write_raster(scene_dir / "S2_B03_10m.tif", np.full((8, 8), 3000.0, dtype="float32"))
    _write_raster(scene_dir / "S2_B11_20m.tif", np.full((8, 8), 1000.0, dtype="float32"))

    kndvi_out = compute_index_from_downloaded(scene_dir, "kndvi", scale=0.0001)
    with rasterio.open(kndvi_out) as kds:
        assert kds.read(1)[0, 0] == pytest.approx(np.tanh(0.5 ** 2), rel=1e-4)

    ndsi_out = compute_index_from_downloaded(
        [scene_dir / "S2_B03_10m.tif", scene_dir / "S2_B11_20m.tif"],
        "ndsi",
        output_path=tmp_path / "ndsi.tif",
        scale=0.0001,
    )
    with rasterio.open(ndsi_out) as nds:
        assert nds.read(1)[0, 0] == pytest.approx(0.5, rel=1e-4)

    with pytest.raises(ValueError, match="Unsupported index"):
        calculate_index_raster("unknown_idx", {}, tmp_path / "u.tif")
    with pytest.raises(ValueError, match="Missing required band"):
        calculate_index_raster("evi", {"nir": scene_dir / "S2_B08_10m.tif"}, tmp_path / "m.tif")

    dnbr_out = calculate_dnbr(d3, d1, tmp_path / "dnbr.tif")
    with rasterio.open(dnbr_out) as dds:
        assert dds.read(1)[0, 0] == pytest.approx(0.4, rel=1e-4)


def test_zonal_stats_point_sampling_and_quicklook_png(tmp_path):
    tif = tmp_path / "zonal.tif"
    arr = np.arange(100, dtype="float32").reshape(10, 10)
    arr[0, 0] = -9999.0
    _write_raster(tif, arr, origin=(78.0, 20.1), res=0.01, nodata=-9999.0)

    stats = compute_zonal_stats(tif, [78.01, 20.02, 78.08, 20.09])
    assert len(stats) == 1
    assert stats[0]["valid_count"] > 0
    assert stats[0]["mean"] is not None

    assert compute_zonal_stats(tif, {"type": "FeatureCollection", "features": []}) == []

    # Empty/all-nodata raster for zonal & PNG nodata branches
    empty_tif = tmp_path / "all_nodata.tif"
    _write_raster(empty_tif, np.full((6, 6), -9999.0, dtype="float32"), origin=(78.0, 20.1), res=0.01, nodata=-9999.0)
    z_empty = compute_zonal_stats(empty_tif, [78.01, 20.02, 78.05, 20.08])
    assert z_empty[0]["valid_count"] == 0
    assert z_empty[0]["mean"] is None

    # Point sampling
    pts = sample_raster_points(tif, [(78.015, 20.085), (78.002, 20.098)])
    assert len(pts) == 2
    assert pts[0]["value"] is not None
    assert pts[1]["value"] is None  # hits [0, 0] nodata cell
    assert sample_raster_points(tif, []) == []

    # Quicklook PNG (1-band grayscale, 3-band RGB, custom bands, and all-nodata)
    png_gray = create_quicklook_png(tif, tmp_path / "gray.png", max_size=64)
    assert Path(png_gray).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    rgb_tif = tmp_path / "rgb.tif"
    rgb = np.stack([np.full((12, 12), 100.0, dtype="float32")] * 3, axis=0)
    _write_raster(rgb_tif, rgb)
    png_rgb = create_quicklook_png(rgb_tif, tmp_path / "rgb.png")
    assert Path(png_rgb).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    png_custom = create_quicklook_png(rgb_tif, tmp_path / "custom.png", bands=(3, 2, 1))
    assert Path(png_custom).exists()

    png_nodata = create_quicklook_png(empty_tif, tmp_path / "nodata.png")
    assert Path(png_nodata).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
