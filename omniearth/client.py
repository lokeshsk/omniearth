"""
OmniEarth Main Client
=====================
The primary interface for searching and downloading multi-modal Earth data.
"""

import os
import concurrent.futures
from pathlib import Path
from typing import List, Optional, Union, Dict, Any, Sequence, Tuple
from omniearth.models import AOI, SearchResult, SearchResults, Category, FilterOptions
from omniearth.config import config
from omniearth.providers.base import BaseProvider
from omniearth.providers.cdse import CDSEProvider, UUID_REGEX
from omniearth.providers.optical import OpticalProvider
from omniearth.providers.hyperspectral import HyperspectralProvider
from omniearth.providers.sar import SARProvider
from omniearth.providers.weather import WeatherProvider
from omniearth.providers.soil import SoilProvider
from omniearth.providers.elevation import ElevationProvider
from omniearth.providers.landcover import LandcoverProvider
from omniearth.providers.atmosphere import AtmosphereProvider
from omniearth.providers.fire import FireProvider
from omniearth.providers.ocean import OceanProvider
from omniearth.providers.altimetry import AltimetryProvider
from omniearth.providers.precipitation import PrecipitationProvider
from omniearth.providers.hydrology import HydrologyProvider
from omniearth.providers.nightlights import NightlightsProvider
from omniearth.indices import compute_spectral_index


class OmniEarth:
    """
    Universal Multi-Modal Earth Observation and Environmental Data Client.

    Example:
        import omniearth as oe

        client = oe.OmniEarth()
        results = client.search(
            category="hyperspectral",
            bbox=[78.50, 20.65, 78.60, 20.72],
            max_cloud_cover=20
        )
        client.download(results[0], outdir="./data")
    """

    def __init__(self, env_path: Optional[str] = None):
        if env_path:
            config._load_environment(env_path)

        # Register core provider adapters
        self._providers: Dict[Category, BaseProvider] = {
            Category.OPTICAL: OpticalProvider(),
            Category.HYPERSPECTRAL: HyperspectralProvider(),
            Category.SAR: SARProvider(),
            Category.WEATHER: WeatherProvider(),
            Category.SOIL: SoilProvider(),
            Category.ELEVATION: ElevationProvider(),
            Category.LANDCOVER: LandcoverProvider(),
            Category.ATMOSPHERE: AtmosphereProvider(),
            Category.FIRE: FireProvider(),
            Category.OCEAN: OceanProvider(),
            Category.ALTIMETRY: AltimetryProvider(),
            Category.PRECIPITATION: PrecipitationProvider(),
            Category.HYDROLOGY: HydrologyProvider(),
            Category.NIGHTLIGHTS: NightlightsProvider()
        }
        self._cdse_provider = CDSEProvider()

        # Non-blocking version update check
        try:
            from omniearth.version_checker import check_for_updates
            import omniearth
            check_for_updates(current_version=omniearth.__version__, is_cli=False)
        except Exception:
            pass

    def list_categories(self) -> List[str]:
        """Returns all supported data categories."""
        return [c.value for c in Category]

    @classmethod
    def get_provider_warnings(cls) -> List[str]:
        """Returns all recorded upstream provider warning notifications."""
        return BaseProvider.get_warnings()

    @classmethod
    def clear_provider_warnings(cls) -> None:
        """Clears all recorded upstream provider warning notifications."""
        BaseProvider.clear_warnings()

    def get_warnings(self) -> List[str]:
        """Returns all recorded upstream provider warning notifications."""
        return BaseProvider.get_warnings()

    def clear_warnings(self) -> None:
        """Clears all recorded upstream provider warning notifications."""
        BaseProvider.clear_warnings()

    def _resolve_aoi(
        self,
        aoi: Optional[AOI] = None,
        bbox: Optional[List[float]] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None
    ) -> AOI:
        if aoi:
            return aoi
        if geojson:
            return AOI.from_geojson(geojson)
        if bbox:
            return AOI.from_bounds(bbox[0], bbox[1], bbox[2], bbox[3])
        if point:
            lon, lat = point[:2]
            rad = point[2] if len(point) > 2 else 5.0
            return AOI.from_point(lon, lat, radius_km=rad)
        raise ValueError("Must specify an AOI using 'aoi', 'bbox' ([min_lon, min_lat, max_lon, max_lat]), 'point' (lon, lat), or 'geojson'.")

    def search(
        self,
        category: Union[Category, str],
        aoi: Optional[AOI] = None,
        bbox: Optional[List[float]] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        max_cloud_cover: Optional[float] = None,
        bands: Optional[List[str]] = None,
        variables: Optional[List[str]] = None,
        depth: Optional[str] = None,
        dataset: Optional[str] = None,
        year: Optional[int] = None,
        level: Optional[str] = "sr",
        limit: int = 10,
        provider: Optional[str] = None,
        format: Optional[str] = None
    ) -> SearchResults:
        """
        Universal search across any satellite, meteorological, soil, elevation, or land cover provider.
        """
        cat_enum = Category(category) if isinstance(category, str) else category
        resolved_aoi = self._resolve_aoi(aoi, bbox, point, geojson)

        effective_start = start_date
        effective_end = end_date
        if year and not effective_start and not effective_end:
            effective_start = f"{year}-01-01"
            effective_end = f"{year}-12-31"

        filters = FilterOptions(
            max_cloud_cover=max_cloud_cover,
            bands=bands,
            variables=variables,
            depth=depth,
            dataset=dataset,
            year=year,
            level=level,
            limit=limit,
            provider=provider,
            format=format
        )

        if provider == "cdse" or dataset == "cdse" or (format in ("safe", "raw") and cat_enum in (Category.OPTICAL, Category.SAR, Category.OCEAN, Category.ATMOSPHERE)):
            self._cdse_provider.category = cat_enum
            results = self._cdse_provider.search(
                aoi=resolved_aoi,
                start_date=effective_start,
                end_date=effective_end,
                filters=filters
            )
        else:
            base_prov = self._providers.get(cat_enum)
            if not base_prov:
                raise ValueError(f"Unsupported category '{cat_enum}'. Supported: {self.list_categories()}")
            results = base_prov.search(
                aoi=resolved_aoi,
                start_date=effective_start,
                end_date=effective_end,
                filters=filters
            )

        results.sort(key=lambda x: getattr(x, "datetime", None) or "", reverse=True)
        return SearchResults(results, client=self)

    def search_and_download(
        self,
        category: Union[Category, str],
        aoi: Optional[AOI] = None,
        bbox: Optional[List[float]] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        max_cloud_cover: Optional[float] = None,
        bands: Optional[Union[str, List[str]]] = None,
        variables: Optional[List[str]] = None,
        depth: Optional[str] = None,
        dataset: Optional[str] = None,
        year: Optional[int] = None,
        level: Optional[str] = "sr",
        limit: int = 10,
        asset_key: Optional[str] = None,
        outdir: Optional[str] = None,
        resume: bool = True,
        multipart: bool = True,
        max_workers: int = 4,
        provider: Optional[str] = None,
        format: Optional[str] = None,
        verify_checksum: bool = False,
        composite: Optional[str] = None,
        **kwargs
    ) -> List[str]:
        """
        Searches for scenes and immediately downloads all matching results in parallel.
        Returns list of downloaded absolute file paths.
        """
        bands_list = [b.strip() for b in bands.split(",")] if isinstance(bands, str) else bands
        results = self.search(
            category=category,
            aoi=aoi,
            bbox=bbox,
            point=point,
            geojson=geojson,
            start_date=start_date,
            end_date=end_date,
            max_cloud_cover=max_cloud_cover,
            bands=bands_list,
            variables=variables,
            depth=depth,
            dataset=dataset,
            year=year,
            level=level,
            limit=limit,
            provider=provider,
            format=format
        )
        download_kwargs = {
            "asset_key": asset_key,
            "outdir": outdir,
            "max_workers": max_workers,
            "resume": resume,
            "multipart": multipart
        }
        if format is not None:
            download_kwargs["format"] = format
        if bands is not None:
            download_kwargs["bands"] = bands
        if verify_checksum:
            download_kwargs["verify_checksum"] = verify_checksum
        if composite is not None:
            download_kwargs["composite"] = composite
        download_kwargs.update(kwargs)
        return results.download_all(**download_kwargs)

    def get_item(
        self,
        category: Union[Category, str],
        item_id: str,
        provider: Optional[str] = None
    ) -> Optional[SearchResult]:
        """
        Directly retrieves a specific STAC item or CDSE product by ID without running a spatial search query.
        """
        cat_enum = Category(category) if isinstance(category, str) else category
        clean_id = item_id.strip()

        is_cdse_hint = bool(UUID_REGEX.match(clean_id)) or (
            clean_id.startswith(("S1", "S2", "S3", "S5P")) and any(x in clean_id for x in ("_MSIL", "_GRD", "_RAW", ".SAFE", "_OL_", "_SL_"))
        )

        if provider == "cdse" or (is_cdse_hint and cat_enum in (Category.OPTICAL, Category.SAR, Category.OCEAN, Category.ATMOSPHERE)):
            res = self._cdse_provider.get_item(clean_id)
            if res:
                return res

        base_prov = self._providers.get(cat_enum)
        if not base_prov:  # pragma: no cover
            raise ValueError(f"Unsupported category '{cat_enum}'. Supported: {self.list_categories()}")

        item = base_prov.get_item(clean_id)
        if not item and cat_enum in (Category.OPTICAL, Category.SAR, Category.OCEAN, Category.ATMOSPHERE):
            item = self._cdse_provider.get_item(clean_id)
        return item

    def estimate_download_size(
        self,
        results: Union[SearchResult, Sequence[SearchResult]],
        asset_key: Optional[str] = None,
        timeout: float = 5.0,
    ) -> Dict[str, Any]:
        """
        Estimate total download size (bytes and MB) for one or more SearchResult items
        using asset metadata or lightweight HTTP HEAD Content-Length probes.
        """
        import requests

        items_list = [results] if isinstance(results, SearchResult) else list(results)
        entries = []
        total_bytes = 0
        unknown_count = 0

        for r in items_list:
            resolved = r.resolve_asset_key(asset_key) if asset_key else None
            url = r.get_download_url(preferred_key=resolved or "data")
            size_b: Optional[int] = None
            target_asset = r.assets.get(resolved) if resolved and resolved in r.assets else (
                next(iter(r.assets.values()), None)
            )
            if target_asset and target_asset.size_bytes is not None:
                size_b = int(target_asset.size_bytes)
            elif url and url.startswith(("http://", "https://")):
                try:
                    resp = requests.head(url, allow_redirects=True, timeout=timeout)
                    cl = resp.headers.get("Content-Length") or resp.headers.get("content-length")
                    if cl and str(cl).isdigit():
                        size_b = int(cl)
                except Exception:
                    size_b = None

            if size_b is not None:
                total_bytes += size_b
            else:
                unknown_count += 1

            entries.append({
                "id": r.id,
                "category": r.category.value,
                "asset": resolved or (target_asset.key if target_asset else None),
                "url": url,
                "size_bytes": size_b,
                "size_mb": round(size_b / (1024.0 * 1024.0), 3) if size_b is not None else None,
            })

        return {
            "count": len(entries),
            "total_bytes": total_bytes,
            "total_mb": round(total_bytes / (1024.0 * 1024.0), 3),
            "unknown_count": unknown_count,
            "items": entries,
        }

    def download(
        self,
        result: SearchResult,
        asset_key: Optional[str] = None,
        outdir: Optional[str] = None,
        resume: bool = True,
        multipart: bool = True,
        max_workers: int = 4,
        format: Optional[str] = None,
        bands: Optional[Union[str, List[str]]] = None,
        verify_checksum: bool = False,
        composite: Optional[str] = None,
        folder: bool = False,
        zip: bool = False,
        clip_aoi: Optional[Any] = None,
        cog: bool = False,
        **kwargs
    ) -> str:
        """
        Downloads a search result asset to local storage with multipart and resumable support.
        Supports optional windowed AOI clipping (clip_aoi) and Cloud-Optimized GeoTIFF overviews (cog).
        """
        base_outdir = outdir or config.default_outdir
        target_outdir = os.path.join(base_outdir, result.id) if (folder or zip) else base_outdir
        os.makedirs(target_outdir, exist_ok=True)

        resolved_key = result.resolve_asset_key(asset_key) if asset_key else None

        is_cdse_dl = (
            result.provider == "cdse"
            or format in ("safe", "raw", "node", "band")
            or (bands is not None and result.provider == "cdse")
        )

        if clip_aoi is not None and not is_cdse_dl and not composite:
            from omniearth.processors import clip_raster_to_aoi
            asset_url = result.get_download_url(preferred_key=resolved_key or "data")
            clip_target = os.path.join(target_outdir, f"{result.id}_{resolved_key or 'clipped'}.tif")
            if asset_url and asset_url.startswith(("http://", "https://", "s3://")):
                try:
                    return clip_raster_to_aoi(asset_url, clip_aoi, clip_target, cog=cog)
                except Exception:
                    pass

        if is_cdse_dl:
            downloaded = self._cdse_provider.download(
                result=result,
                asset_key=resolved_key,
                outdir=target_outdir,
                resume=resume,
                multipart=multipart,
                max_workers=max_workers,
                format=format,
                bands=bands,
                verify_checksum=verify_checksum
            )
        else:
            provider = self._providers.get(result.category)
            if not provider:
                raise ValueError(f"No provider found for category '{result.category}'")

            downloaded = provider.download(
                result=result,
                asset_key=resolved_key,
                outdir=target_outdir,
                resume=resume,
                multipart=multipart,
                max_workers=max_workers
            )

        if clip_aoi is not None and isinstance(downloaded, str) and downloaded.lower().endswith((".tif", ".tiff", ".jp2")):
            from omniearth.processors import clip_raster_to_aoi
            clip_out = str(Path(downloaded).with_name(f"{Path(downloaded).stem}_clipped.tif"))
            downloaded = clip_raster_to_aoi(downloaded, clip_aoi, clip_out, cog=cog)

        if composite:
            from omniearth.processors import create_composite_from_downloaded
            comp_path = create_composite_from_downloaded(
                directory_or_files=downloaded,
                composite_type=composite,
                cog=cog
            )
            if comp_path:
                return comp_path

        if zip and not (isinstance(downloaded, str) and downloaded.endswith(".zip")):
            if os.path.exists(target_outdir):
                import shutil
                zip_base = os.path.join(base_outdir, result.id)
                return shutil.make_archive(zip_base, "zip", target_outdir)

        return downloaded

    def download_all(
        self,
        result: SearchResult,
        asset_keys: Optional[List[str]] = None,
        outdir: Optional[str] = None,
        max_workers: int = 4,
        resume: bool = True,
        multipart: bool = True,
        format: Optional[str] = None,
        bands: Optional[Union[str, List[str]]] = None,
        verify_checksum: bool = False,
        composite: Optional[str] = None,
        folder: bool = True,
        zip: bool = False,
        **kwargs
    ) -> Dict[str, str]:
        """
        Downloads multiple or all assets of a search result concurrently.
        Returns a dictionary mapping asset_key -> downloaded absolute file path.
        """
        base_outdir = outdir or config.default_outdir
        target_outdir = os.path.join(base_outdir, result.id) if (folder or zip) else base_outdir
        os.makedirs(target_outdir, exist_ok=True)

        raw_keys = asset_keys
        if not raw_keys:
            raw_keys = [
                k for k, a in result.assets.items()
                if not k.startswith("s3_") and not (a.href or "").startswith("s3://")
            ]
        if not raw_keys and result.provider != "cdse" and not bands:
            raise ValueError(f"No assets found to download for result '{result.id}'")

        seen_hrefs = set()
        keys_to_download = []
        duplicate_key_map = {}

        for k in raw_keys:
            asset = result.assets.get(k)
            href = (asset.href.split("?")[0]) if (asset and asset.href) else None
            if href:
                if href in seen_hrefs:
                    for prev_k in keys_to_download:
                        prev_asset = result.assets.get(prev_k)
                        if prev_asset and (prev_asset.href or "").split("?")[0] == href:
                            duplicate_key_map[k] = prev_k
                            break
                    continue
                seen_hrefs.add(href)
            keys_to_download.append(k)

        if result.provider == "cdse" or format in ("safe", "raw", "node", "band") or bands:
            dl_path = self.download(
                result=result,
                outdir=target_outdir,
                resume=resume,
                multipart=multipart,
                max_workers=max_workers,
                format=format,
                bands=bands,
                verify_checksum=verify_checksum,
                composite=composite,
                folder=False,
                zip=False,
                **kwargs
            )
            res_dict = {"data": dl_path}
            if zip:
                if isinstance(dl_path, str) and dl_path.endswith(".zip"):
                    res_dict["zip"] = dl_path
                elif os.path.exists(target_outdir):
                    import shutil
                    zip_base = os.path.join(base_outdir, result.id)
                    res_dict["zip"] = shutil.make_archive(zip_base, "zip", target_outdir)
            return res_dict

        results_dict: Dict[str, str] = {}
        has_extra = bool(verify_checksum or kwargs)
        extra = {}
        if verify_checksum:
            extra["verify_checksum"] = verify_checksum
        extra.update(kwargs)

        if keys_to_download:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(keys_to_download)))) as executor:
                if has_extra:
                    future_to_key = {
                        executor.submit(
                            self.download,
                            result,
                            k,
                            target_outdir,
                            resume,
                            multipart,
                            1,
                            **extra
                        ): k
                        for k in keys_to_download
                    }
                else:
                    future_to_key = {
                        executor.submit(
                            self.download,
                            result,
                            k,
                            target_outdir,
                            resume,
                            multipart,
                            1
                        ): k
                        for k in keys_to_download
                    }
                for future in concurrent.futures.as_completed(future_to_key):
                    k = future_to_key[future]
                    results_dict[k] = future.result()

        for dup_k, canon_k in duplicate_key_map.items():
            if canon_k in results_dict:
                results_dict[dup_k] = results_dict[canon_k]

        if composite:
            from omniearth.processors import create_composite_from_downloaded
            comp_path = create_composite_from_downloaded(
                directory_or_files=list(results_dict.values()),
                composite_type=composite
            )
            if comp_path:
                results_dict["composite"] = comp_path

        if zip and os.path.exists(target_outdir):
            import shutil
            zip_base = os.path.join(base_outdir, result.id)
            zip_path = shutil.make_archive(zip_base, "zip", target_outdir)
            results_dict["zip"] = zip_path

        return results_dict

    def download_many(
        self,
        results: List[SearchResult],
        asset_key: Optional[str] = None,
        outdir: Optional[str] = None,
        max_workers: int = 4,
        resume: bool = True,
        multipart: bool = True,
        format: Optional[str] = None,
        bands: Optional[Union[str, List[str]]] = None,
        verify_checksum: bool = False,
        composite: Optional[str] = None,
        clip_aoi: Optional[Any] = None,
        mosaic_path: Optional[str] = None,
        cog: bool = False,
        **kwargs
    ) -> Union[List[str], str]:
        """
        Downloads assets for multiple search results concurrently across worker threads.
        Optionally clips each to clip_aoi or mosaics them into mosaic_path.
        """
        if not results:
            return []

        paths: List[Optional[str]] = [None] * len(results)
        has_extra = bool(
            format is not None
            or bands is not None
            or verify_checksum
            or composite is not None
            or clip_aoi is not None
            or cog
            or kwargs
        )
        extra = {}
        if format is not None:
            extra["format"] = format
        if bands is not None:
            extra["bands"] = bands
        if verify_checksum:
            extra["verify_checksum"] = verify_checksum
        if composite is not None:
            extra["composite"] = composite
        if clip_aoi is not None:
            extra["clip_aoi"] = clip_aoi
        if cog:
            extra["cog"] = cog
        extra.update(kwargs)

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(results))) as executor:
            if has_extra:
                future_to_idx = {
                    executor.submit(
                        self.download,
                        r,
                        asset_key,
                        outdir,
                        resume,
                        multipart,
                        1,
                        **extra
                    ): idx
                    for idx, r in enumerate(results)
                }
            else:
                future_to_idx = {
                    executor.submit(
                        self.download,
                        r,
                        asset_key,
                        outdir,
                        resume,
                        multipart,
                        1
                    ): idx
                    for idx, r in enumerate(results)
                }
            for future in concurrent.futures.as_completed(future_to_idx):
                idx = future_to_idx[future]
                paths[idx] = future.result()

        resolved_paths = [p for p in paths if p is not None]
        if mosaic_path and resolved_paths:
            from omniearth.processors import mosaic_rasters
            return mosaic_rasters(resolved_paths, mosaic_path, cog=cog)
        return resolved_paths

    # Convenience shortcuts
    def get_weather(self, bbox: List[float], start_date: Optional[str] = None, end_date: Optional[str] = None, variables: Optional[List[str]] = None) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch weather for a bbox."""
        results = self.search(category=Category.WEATHER, bbox=bbox, start_date=start_date, end_date=end_date, variables=variables)
        return results[0] if results else None

    def get_soil(self, bbox: List[float], depth: Optional[str] = "0-5cm", variables: Optional[List[str]] = None) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch SoilGrids 3D profile for a bbox."""
        results = self.search(category=Category.SOIL, bbox=bbox, depth=depth, variables=variables)
        return results[0] if results else None

    def get_elevation(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        dataset: str = "copernicus"
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch DEM tile for an AOI."""
        results = self.search(category=Category.ELEVATION, bbox=bbox, aoi=aoi, point=point, geojson=geojson, dataset=dataset)
        return results[0] if results else None

    def get_landcover(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        year: int = 2021
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch ESA WorldCover map tile for an AOI."""
        results = self.search(category=Category.LANDCOVER, bbox=bbox, aoi=aoi, point=point, geojson=geojson, year=year)
        return results[0] if results else None

    def get_atmosphere(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        variables: Optional[List[str]] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch atmospheric & air quality trace gases."""
        results = self.search(category=Category.ATMOSPHERE, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date, end_date=end_date, variables=variables)
        return results[0] if results else None

    def get_fire(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch active fire hotspots and thermal anomalies."""
        results = self.search(category=Category.FIRE, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_ocean(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch Sentinel-3 ocean color & SST data."""
        results = self.search(category=Category.OCEAN, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_altimetry(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch Sentinel-6 radar altimetry & wave height."""
        results = self.search(category=Category.ALTIMETRY, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_precipitation(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch GPM & CHIRPS high-resolution rainfall."""
        results = self.search(category=Category.PRECIPITATION, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_hydrology(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch SMAP root-zone soil moisture."""
        results = self.search(category=Category.HYDROLOGY, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_nightlights(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Instant convenience shortcut to fetch VIIRS Black Marble nocturnal lights."""
        results = self.search(category=Category.NIGHTLIGHTS, bbox=bbox, aoi=aoi, point=point, geojson=geojson, start_date=start_date)
        return results[0] if results else None

    def get_optical(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        max_cloud_cover: float = 20.0,
        level: str = "sr"
    ) -> Optional[SearchResult]:
        """Convenience shortcut to fetch an Optical scene (Sentinel-2 L2A SR or L1C TOA)."""
        results = self.search(
            category=Category.OPTICAL,
            bbox=bbox,
            aoi=aoi,
            point=point,
            geojson=geojson,
            start_date=start_date,
            end_date=end_date,
            max_cloud_cover=max_cloud_cover,
            level=level,
            limit=1
        )
        return results[0] if results else None

    def get_sar(
        self,
        bbox: Optional[List[float]] = None,
        aoi: Optional[AOI] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Optional[SearchResult]:
        """Convenience shortcut to fetch a Sentinel-1 SAR scene."""
        results = self.search(
            category=Category.SAR,
            bbox=bbox,
            aoi=aoi,
            point=point,
            geojson=geojson,
            start_date=start_date,
            end_date=end_date,
            limit=1
        )
        return results[0] if results else None

    def compute_index(
        self,
        index: str,
        nir: Optional[Any] = None,
        red: Optional[Any] = None,
        green: Optional[Any] = None,
        blue: Optional[Any] = None,
        rededge: Optional[Any] = None,
        swir: Optional[Any] = None,
        l_factor: float = 0.5,
        outpath: Optional[str] = None,
        swir2: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Computes remote sensing radiometric & biophysical indices across all supported
        domains (NDVI, kNDVI, RVI, DVI, EVI, SAVI, MSAVI, OSAVI, NDRE, NDPI, NIRv, GEMI,
        NDWI, MNDWI, AWEI, NDSI, NDBI, BSI, NBR, BAI, clay_ratio, iron_oxide, ferrous).
        """
        return compute_spectral_index(
            index=index,
            nir=nir,
            red=red,
            green=green,
            blue=blue,
            rededge=rededge,
            swir=swir,
            l_factor=l_factor,
            outpath=outpath,
            swir2=swir2,
        )

    def clip_raster(self, source: str, aoi: Any, output_path: str, cog: bool = False) -> str:
        """Clip a local raster or remote COG URL to an AOI polygon/bbox."""
        from omniearth.processors import clip_raster_to_aoi
        return clip_raster_to_aoi(source=source, aoi=aoi, output_path=output_path, cog=cog)

    def mosaic_rasters(self, input_paths: Sequence[str], output_path: str, cog: bool = False) -> str:
        """Merge multiple raster tiles into a single mosaic GeoTIFF/COG."""
        from omniearth.processors import mosaic_rasters
        return mosaic_rasters(input_paths=input_paths, output_path=output_path, cog=cog)

    def reproject_raster(
        self,
        input_path: str,
        output_path: str,
        dst_crs: str = "EPSG:4326",
        resolution: Optional[Union[float, Tuple[float, float]]] = None,
        resampling: str = "bilinear",
        cog: bool = False,
    ) -> str:
        """Reproject and optionally resample a raster to dst_crs and target resolution."""
        from omniearth.processors import reproject_and_resample
        return reproject_and_resample(
            input_path=input_path,
            output_path=output_path,
            dst_crs=dst_crs,
            resolution=resolution,
            resampling=resampling,
            cog=cog,
        )

    def align_stack(
        self,
        input_paths: Sequence[str],
        output_path: str,
        reference_path: Optional[str] = None,
        resampling: str = "bilinear",
        cog: bool = False,
    ) -> str:
        """Align multi-modal rasters onto one reference pixel grid into a stacked GeoTIFF/COG."""
        from omniearth.processors import align_stack
        return align_stack(
            input_paths=input_paths,
            output_path=output_path,
            reference_path=reference_path,
            resampling=resampling,
            cog=cog,
        )

    def mask_clouds(
        self,
        raster_path: str,
        mask_path: str,
        output_path: str,
        sensor: str = "s2_scl",
        invalid_values: Optional[Sequence[int]] = None,
        cog: bool = False,
    ) -> Dict[str, Any]:
        """Apply Sentinel-2 SCL or Landsat QA_PIXEL quality masking to a raster."""
        from omniearth.processors import apply_quality_mask
        return apply_quality_mask(
            raster_path=raster_path,
            mask_path=mask_path,
            output_path=output_path,
            sensor=sensor,
            invalid_values=invalid_values,
            cog=cog,
        )

    def temporal_composite(
        self,
        raster_paths: Sequence[str],
        output_path: str,
        nodata: Optional[float] = None,
        cog: bool = False,
    ) -> str:
        """Create a cloud-free NaN-safe temporal median composite across multiple dates."""
        from omniearth.processors import temporal_median_composite
        return temporal_median_composite(
            raster_paths=raster_paths,
            output_path=output_path,
            nodata=nodata,
            cog=cog,
        )

    def compute_raster_index(
        self,
        index: str,
        band_paths: Dict[str, str],
        output_path: str,
        l_factor: float = 0.5,
        scale: float = 1.0,
        cog: bool = False,
    ) -> str:
        """Compute any spectral index on GeoTIFF band rasters and export a float32 GeoTIFF/COG."""
        from omniearth.processors import calculate_index_raster
        return calculate_index_raster(
            index_name=index,
            band_paths=band_paths,
            output_path=output_path,
            l_factor=l_factor,
            scale=scale,
            cog=cog,
        )

    def zonal_stats(self, raster_path: str, aoi: Any, band: int = 1) -> List[Dict[str, Any]]:
        """Compute polygon zonal statistics (min/max/mean/median/std/sum) over a raster."""
        from omniearth.processors import compute_zonal_stats
        return compute_zonal_stats(raster_path=raster_path, aoi=aoi, band=band)

    def sample_points(
        self,
        raster_path: str,
        points: Sequence[Tuple[float, float]],
        band: int = 1,
    ) -> List[Dict[str, Any]]:
        """Extract raster values at WGS84 (lon, lat) coordinates."""
        from omniearth.processors import sample_raster_points
        return sample_raster_points(raster_path=raster_path, points=points, band=band)

    def preview_raster(
        self,
        raster_path: str,
        output_path: str,
        bands: Optional[Tuple[int, int, int]] = None,
        max_size: int = 512,
    ) -> str:
        """Render a quicklook RGB/grayscale PNG thumbnail from any GeoTIFF/COG."""
        from omniearth.processors import create_quicklook_png
        return create_quicklook_png(
            raster_path=raster_path,
            output_path=output_path,
            bands=bands,
            max_size=max_size,
        )

    def get_time_series(
        self,
        category: Union[Category, str],
        aoi: Optional[AOI] = None,
        bbox: Optional[List[float]] = None,
        point: Optional[tuple] = None,
        geojson: Optional[Union[str, dict, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        variables: Optional[List[str]] = None,
        max_cloud_cover: Optional[float] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """
        Extracts a chronological time-series of observations across the given AOI and date range.
        """
        cat_enum = Category(category) if isinstance(category, str) else category
        results = self.search(
            category=cat_enum,
            aoi=aoi,
            bbox=bbox,
            point=point,
            geojson=geojson,
            start_date=start_date,
            end_date=end_date,
            variables=variables,
            max_cloud_cover=max_cloud_cover,
            limit=limit
        )

        if cat_enum in (Category.WEATHER, Category.ATMOSPHERE) and results:
            raw = results[0].properties.get("_raw_data", {})
            hourly = raw.get("hourly", {})
            times = hourly.get("time", [])
            series = []
            for idx, t in enumerate(times):
                record = {"datetime": t}
                for k, v in hourly.items():
                    if k != "time" and isinstance(v, list) and idx < len(v):
                        record[k] = v[idx]
                series.append(record)
            return series

        sorted_results = sorted(results, key=lambda r: r.datetime or "")
        return [
            {
                "id": r.id,
                "datetime": r.datetime,
                "category": r.category.value,
                "collection": r.collection,
                "cloud_cover": r.properties.get("eo:cloud_cover"),
                "assets": list(r.assets.keys())
            }
            for r in sorted_results
        ]
