"""
Comprehensive Tests for OmniEarth Client and Category Resolution
"""

import os
import pytest
from unittest.mock import patch, MagicMock
from omniearth import OmniEarth, Category, AOI, SearchResult, Asset


def test_client_initialization_and_categories():
    client = OmniEarth()
    categories = client.list_categories()
    assert "optical" in categories
    assert "hyperspectral" in categories
    assert "sar" in categories
    assert "weather" in categories
    assert "soil" in categories


def test_client_provider_warnings_methods():
    client = OmniEarth()
    client.clear_warnings()
    assert client.get_warnings() == []
    assert OmniEarth.get_provider_warnings() == []

    from omniearth.providers.base import BaseProvider
    BaseProvider.warn_upstream_issue("test_prov", "https://example.com/api", status_code=502)
    assert len(client.get_warnings()) == 1
    assert "502 Bad Gateway" in client.get_warnings()[0]
    assert len(OmniEarth.get_provider_warnings()) == 1

    OmniEarth.clear_provider_warnings()
    assert client.get_warnings() == []


def test_resolve_aoi():
    client = OmniEarth()
    
    # 1. Direct AOI
    aoi = AOI.from_bounds(10, 20, 11, 21)
    res = client._resolve_aoi(aoi, None, None)
    assert res.min_lon == 10

    # 2. Bbox
    res2 = client._resolve_aoi(None, [10, 20, 11, 21], None)
    assert res2.max_lat == 21

    # 3. Point
    res3 = client._resolve_aoi(None, None, (10.0, 20.0, 2.0))
    assert res3.min_lon < 10.0 < res3.max_lon

    # 4. Error when none provided
    with pytest.raises(ValueError):
        client._resolve_aoi(None, None, None)


def test_invalid_category():
    client = OmniEarth()
    with pytest.raises(ValueError):
        client.search(category="invalid_category", bbox=[10, 20, 11, 21])


def test_client_get_weather_and_soil_shortcuts():
    client = OmniEarth()
    mock_item = SearchResult(
        id="mock_item_01",
        collection="test",
        category=Category.WEATHER,
        provider="test",
        properties={"elevation": 100}
    )
    with patch.object(client, "search", return_value=[mock_item]):
        wx = client.get_weather(bbox=[78.5, 20.65, 78.6, 20.72])
        assert wx.id == "mock_item_01"
        assert wx.properties["elevation"] == 100

        soil = client.get_soil(bbox=[78.5, 20.65, 78.6, 20.72])
        assert soil.id == "mock_item_01"


def test_client_download():
    client = OmniEarth()
    mock_res = SearchResult(
        id="mock_item_01",
        collection="test",
        category=Category.WEATHER,
        provider="test",
        assets={"data": Asset(key="data", href="https://example.com/data.json")}
    )
    with patch.object(client._providers[Category.WEATHER], "download", return_value="/tmp/test.json"):
        path = client.download(mock_res)
        assert path == "/tmp/test.json"


def test_client_env_path_and_empty_shortcuts(tmp_path):
    # Test env_path loading
    env_file = tmp_path / ".env.test"
    env_file.write_text("OMNIEARTH_CACHE_DIR=/tmp/test_cache\n")
    client = OmniEarth(env_path=str(env_file))
    assert client is not None

    # Test get_weather and get_soil when no results returned
    with patch.object(client, "search", return_value=[]):
        assert client.get_weather([10, 20, 11, 21]) is None
        assert client.get_soil([10, 20, 11, 21]) is None


def test_client_search_success_and_unsupported_provider():
    client = OmniEarth()
    mock_res = SearchResult(
        id="s2_item", collection="c", category=Category.OPTICAL, provider="p"
    )
    with patch.object(client._providers[Category.OPTICAL], "search", return_value=[mock_res]) as mock_s:
        res = client.search(
            category="optical",
            bbox=[10, 20, 11, 21],
            start_date="2026-01-01",
            end_date="2026-01-02",
            max_cloud_cover=10.0,
            limit=2
        )
        assert len(res) == 1
        assert res[0].id == "s2_item"
        mock_s.assert_called_once()

    # Test year conversion to date range
    with patch.object(client._providers[Category.OPTICAL], "search", return_value=[mock_res]) as mock_s2:
        client.search(category="optical", bbox=[10, 20, 11, 21], year=2026)
        assert mock_s2.call_args[1]["start_date"] == "2026-01-01"
        assert mock_s2.call_args[1]["end_date"] == "2026-12-31"

    # Unsupported provider in client._providers map
    client._providers = {}
    with pytest.raises(ValueError, match="Unsupported category"):
        client.search(category=Category.OPTICAL, bbox=[10, 20, 11, 21])


def test_client_download_invalid_provider():
    client = OmniEarth()
    mock_res = SearchResult(
        id="mock_unsupported",
        collection="test",
        category=Category.OPTICAL,
        provider="test",
        assets={"data": Asset(key="data", href="https://example.com/data.json")}
    )
    # Remove provider
    client._providers = {}
    with pytest.raises(ValueError, match="No provider found for category"):
        client.download(mock_res)


def test_client_download_all_and_many(tmp_path):
    client = OmniEarth()
    mock_res1 = SearchResult(
        id="res_multi_1",
        collection="sentinel-2-l2a",
        category=Category.OPTICAL,
        provider="aws",
        assets={
            "visual": Asset(key="visual", href="https://example.com/visual.tif"),
            "data": Asset(key="data", href="https://example.com/data.tif"),
        }
    )
    mock_res2 = SearchResult(
        id="res_multi_2",
        collection="sentinel-2-l2a",
        category=Category.OPTICAL,
        provider="aws",
        assets={
            "visual": Asset(key="visual", href="https://example.com/visual2.tif"),
        }
    )

    # 1. download_all with default assets (all)
    with patch.object(client, "download", side_effect=lambda r, k, outdir, resume, multipart, max_workers: f"/tmp/{r.id}_{k}.tif"):
        paths = client.download_all(mock_res1, outdir=str(tmp_path), max_workers=2)
        assert len(paths) == 2
        assert "visual" in paths
        assert "data" in paths
        assert paths["visual"] == "/tmp/res_multi_1_visual.tif"
        assert paths["data"] == "/tmp/res_multi_1_data.tif"

        # download_all with specific asset_keys
        sub_paths = client.download_all(mock_res1, asset_keys=["visual"], outdir=str(tmp_path))
        assert len(sub_paths) == 1
        assert "visual" in sub_paths

    # 2. download_all on empty assets raises ValueError
    mock_res_empty = SearchResult(
        id="empty_assets",
        collection="c",
        category=Category.OPTICAL,
        provider="p",
        assets={}
    )
    with pytest.raises(ValueError, match="No assets found to download"):
        client.download_all(mock_res_empty)

    # 3. download_many with empty list
    assert client.download_many([]) == []

    # 4. download_many with items
    with patch.object(client, "download", side_effect=lambda r, k, outdir, resume, multipart, max_workers: f"/tmp/{r.id}.tif"):
        many_paths = client.download_many([mock_res1, mock_res2], outdir=str(tmp_path), max_workers=2)
        assert len(many_paths) == 2
        assert many_paths == ["/tmp/res_multi_1.tif", "/tmp/res_multi_2.tif"]


def test_client_geojson_resolution():
    client = OmniEarth()
    geo = {
        "type": "Polygon",
        "coordinates": [[[78.0, 20.0], [78.5, 20.5]]]
    }
    with patch.object(client._providers[Category.ELEVATION], "search", return_value=["mock_dem"]) as mock_s:
        res = client.search(category="elevation", geojson=geo)
        assert res == ["mock_dem"]
        assert mock_s.called


def test_client_elevation_and_landcover_shortcuts():
    client = OmniEarth()
    mock_elev = SearchResult(id="dem_01", collection="c", category=Category.ELEVATION, provider="p")
    mock_lc = SearchResult(id="lc_01", collection="c", category=Category.LANDCOVER, provider="p")

    with patch.object(client, "search", return_value=[mock_elev]):
        assert client.get_elevation(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_elev
    with patch.object(client, "search", return_value=[]):
        assert client.get_elevation(bbox=[78.0, 20.0, 78.5, 20.5]) is None

    with patch.object(client, "search", return_value=[mock_lc]):
        assert client.get_landcover(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_lc
    with patch.object(client, "search", return_value=[]):
        assert client.get_landcover(bbox=[78.0, 20.0, 78.5, 20.5]) is None


def test_client_compute_index(tmp_path):
    client = OmniEarth()

    # 1. NDVI scalar & list
    ndvi = client.compute_index("ndvi", nir=0.8, red=0.2)
    assert round(ndvi["mean"], 2) == 0.60
    assert "data" in ndvi

    list_n = [0.8, 0.9]
    list_r = [0.2, 0.1]
    ndvi_list = client.compute_index("ndvi", nir=list_n, red=list_r)
    assert len(ndvi_list["data"]) == 2

    # 2. NDWI
    ndwi = client.compute_index("ndwi", nir=0.8, green=0.3)
    assert ndwi["index"] == "ndwi"

    # 3. NDRE
    ndre = client.compute_index("ndre", nir=0.8, rededge=0.4)
    assert ndre["index"] == "ndre"

    # 4. EVI
    evi = client.compute_index("evi", nir=0.8, red=0.2, blue=0.1)
    assert evi["index"] == "evi"

    # 5. NBR
    nbr = client.compute_index("nbr", nir=0.8, swir=0.3)
    assert nbr["index"] == "nbr"

    # 6. SAVI
    savi = client.compute_index("savi", nir=0.8, red=0.2, l_factor=0.5)
    assert savi["index"] == "savi"
    assert round(savi["mean"], 2) == 0.60

    # 7. MSAVI
    msavi = client.compute_index("msavi", nir=0.8, red=0.2)
    assert msavi["index"] == "msavi"
    assert msavi["mean"] > 0

    # 8. BSI
    bsi = client.compute_index("bsi", nir=0.8, red=0.2, blue=0.1, swir=0.4)
    assert bsi["index"] == "bsi"

    # 9. MNDWI
    mndwi = client.compute_index("mndwi", nir=0.0, green=0.6, swir=0.2)
    assert mndwi["index"] == "mndwi"

    # Error branches
    with pytest.raises(ValueError, match="Red band required to compute NDVI"):
        client.compute_index("ndvi", nir=0.8)
    with pytest.raises(ValueError, match="Green band required to compute NDWI"):
        client.compute_index("ndwi", nir=0.8)
    with pytest.raises(ValueError, match="RedEdge band required to compute NDRE"):
        client.compute_index("ndre", nir=0.8)
    with pytest.raises(ValueError, match="Red and Blue bands required to compute EVI"):
        client.compute_index("evi", nir=0.8, red=0.2)
    with pytest.raises(ValueError, match="SWIR band required to compute NBR"):
        client.compute_index("nbr", nir=0.8)
    with pytest.raises(ValueError, match="Red band required to compute SAVI"):
        client.compute_index("savi", nir=0.8)
    with pytest.raises(ValueError, match="Red band required to compute MSAVI"):
        client.compute_index("msavi", nir=0.8)
    with pytest.raises(ValueError, match="Red, Blue, and SWIR bands required"):
        client.compute_index("bsi", nir=0.8, red=0.2)
    with pytest.raises(ValueError, match="Green and SWIR bands required"):
        client.compute_index("mndwi", nir=0.8, green=0.5)
    with pytest.raises(ValueError, match="Unsupported index"):
        client.compute_index("fake_index", nir=0.8)

    # Save output
    json_path = str(tmp_path / "idx.json")
    client.compute_index("ndvi", nir=0.8, red=0.2, outpath=json_path)
    assert os.path.exists(json_path)


def test_standalone_indices_functions():
    from omniearth.indices import (
        calculate_ndvi,
        calculate_ndwi,
        calculate_ndre,
        calculate_evi,
        calculate_nbr,
        calculate_savi,
        calculate_msavi,
        calculate_bsi,
        calculate_mndwi
    )
    assert calculate_ndvi(0.8, 0.2)["index"] == "ndvi"
    assert calculate_ndwi(0.3, 0.8)["index"] == "ndwi"
    assert calculate_ndre(0.8, 0.4)["index"] == "ndre"
    assert calculate_evi(0.8, 0.2, 0.1)["index"] == "evi"
    assert calculate_nbr(0.8, 0.3)["index"] == "nbr"
    assert calculate_savi(0.8, 0.2)["index"] == "savi"
    assert calculate_msavi(0.8, 0.2)["index"] == "msavi"
    assert calculate_bsi(0.8, 0.2, 0.1, 0.4)["index"] == "bsi"
    assert calculate_mndwi(0.6, 0.2)["index"] == "mndwi"


def test_client_optical_and_sar_shortcuts():
    client = OmniEarth()
    mock_opt = SearchResult(id="opt_01", collection="c", category=Category.OPTICAL, provider="p")
    mock_sar = SearchResult(id="sar_01", collection="c", category=Category.SAR, provider="p")

    with patch.object(client, "search", return_value=[mock_opt]):
        assert client.get_optical(bbox=[78.0, 20.0, 78.5, 20.5], level="toa") == mock_opt
    with patch.object(client, "search", return_value=[]):
        assert client.get_optical(bbox=[78.0, 20.0, 78.5, 20.5]) is None

    with patch.object(client, "search", return_value=[mock_sar]):
        assert client.get_sar(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_sar
    with patch.object(client, "search", return_value=[]):
        assert client.get_sar(bbox=[78.0, 20.0, 78.5, 20.5]) is None


def test_client_get_time_series():
    client = OmniEarth()

    # 1. Weather time series
    mock_weather_res = SearchResult(
        id="wx_feed", collection="wx", category=Category.WEATHER, provider="open_meteo",
        properties={
            "_raw_data": {
                "hourly": {
                    "time": ["2026-10-20T00:00", "2026-10-20T01:00"],
                    "temperature_2m": [22.0, 23.5]
                }
            }
        }
    )
    with patch.object(client, "search", return_value=[mock_weather_res]):
        ts = client.get_time_series(category="weather", bbox=[78.0, 20.0, 78.5, 20.5])
        assert len(ts) == 2
        assert ts[0]["datetime"] == "2026-10-20T00:00"
        assert ts[0]["temperature_2m"] == 22.0

    # 2. Satellite time series
    s1 = SearchResult(id="s1", collection="c", category=Category.OPTICAL, provider="p", datetime="2026-10-02T00:00:00Z", properties={"eo:cloud_cover": 5.0})
    s2 = SearchResult(id="s2", collection="c", category=Category.OPTICAL, provider="p", datetime="2026-10-01T00:00:00Z", properties={"eo:cloud_cover": 10.0})

    with patch.object(client, "search", return_value=[s1, s2]):
        sat_ts = client.get_time_series(category="optical", bbox=[78.0, 20.0, 78.5, 20.5])
        assert len(sat_ts) == 2
        # sorted chronologically
        assert sat_ts[0]["id"] == "s2"
        assert sat_ts[1]["id"] == "s1"


def test_client_new_modalities_shortcuts():
    client = OmniEarth()
    mock_res = SearchResult(id="mock", collection="c", category=Category.ATMOSPHERE, provider="p")

    with patch.object(client, "search", return_value=[mock_res]):
        assert client.get_atmosphere(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_fire(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_ocean(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_altimetry(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_precipitation(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_hydrology(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res
        assert client.get_nightlights(bbox=[78.0, 20.0, 78.5, 20.5]) == mock_res

    # Empty result branch
    with patch.object(client, "search", return_value=[]):
        assert client.get_atmosphere(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_fire(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_ocean(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_altimetry(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_precipitation(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_hydrology(bbox=[78.0, 20.0, 78.5, 20.5]) is None
        assert client.get_nightlights(bbox=[78.0, 20.0, 78.5, 20.5]) is None

    # Atmosphere time series
    mock_atmo_res = SearchResult(
        id="atmo_feed", collection="atmo", category=Category.ATMOSPHERE, provider="copernicus_s5p",
        properties={
            "_raw_data": {
                "hourly": {
                    "time": ["2026-10-20T00:00", "2026-10-20T01:00"],
                    "nitrogen_dioxide": [10.5, 12.0]
                }
            }
        }
    )
    with patch.object(client, "search", return_value=[mock_atmo_res]):
        atmo_ts = client.get_time_series(category="atmosphere", bbox=[78.0, 20.0, 78.5, 20.5])
        assert len(atmo_ts) == 2
        assert atmo_ts[0]["nitrogen_dioxide"] == 10.5


def test_client_get_item():
    client = OmniEarth()
    mock_item = SearchResult(
        id="ENMAP_TEST_1", collection="enmap-hsi-l2a", category=Category.HYPERSPECTRAL, provider="dlr_enmap",
        assets={"image": Asset(key="image", href="https://example.com/enmap.tif")}
    )
    with patch.object(client._providers[Category.HYPERSPECTRAL], "get_item", return_value=mock_item):
        res = client.get_item("hyperspectral", "ENMAP_TEST_1")
        assert res is not None
        assert res.id == "ENMAP_TEST_1"
        assert res.provider == "dlr_enmap"

    with patch.object(client._providers[Category.HYPERSPECTRAL], "get_item", return_value=None):
        assert client.get_item(Category.HYPERSPECTRAL, "NONEXISTENT") is None


def test_client_search_and_download():
    client = OmniEarth()
    mock_res = SearchResult(
        id="SEARCH_DL_TEST", collection="s2", category=Category.OPTICAL, provider="aws",
        assets={"visual": Asset(key="visual", href="https://example.com/s2.tif")}
    )
    from omniearth.models import SearchResults
    results = SearchResults([mock_res], client=client)

    with patch.object(client, "search", return_value=results), \
         patch.object(client, "download_many", return_value=["/tmp/downloaded_s2.tif"]) as mock_dm:
        paths = client.search_and_download(
            category="optical",
            bbox=[78.0, 20.0, 78.5, 20.5],
            outdir="/tmp",
            max_workers=2
        )
        assert paths == ["/tmp/downloaded_s2.tif"]
        mock_dm.assert_called_once_with(
            results=[mock_res],
            asset_key=None,
            outdir="/tmp",
            max_workers=2,
            resume=True,
            multipart=True
        )


def test_client_cdse_routing_and_composites(tmp_path):
    client = OmniEarth()
    mock_cdse_res = SearchResult(
        id="S2A_MSIL2A_20261119_CDSE",
        collection="SENTINEL-2",
        category=Category.OPTICAL,
        provider="cdse",
        properties={"cdse_id": "uuid-123"},
        assets={"full": Asset(key="full", href="https://example.com/s2.zip")}
    )

    # 1. Search routing to CDSE provider
    with patch.object(client._cdse_provider, "search", return_value=[mock_cdse_res]) as mock_cdse_search:
        # via provider="cdse"
        res1 = client.search(category="optical", bbox=[0, 0, 1, 1], provider="cdse")
        assert len(res1) == 1
        assert res1[0].provider == "cdse"

        # via dataset="cdse"
        res2 = client.search(category="optical", bbox=[0, 0, 1, 1], dataset="cdse")
        assert len(res2) == 1

        # via format="safe"
        res3 = client.search(category="optical", bbox=[0, 0, 1, 1], format="safe")
        assert len(res3) == 1

    # 2. get_item routing: UUID hint, S2 SAFE hint, fallback
    with patch.object(client._cdse_provider, "get_item", return_value=mock_cdse_res) as mock_cdse_get:
        # UUID hint
        item_uuid = client.get_item("optical", "01234567-89ab-cdef-0123-456789abcdef")
        assert item_uuid is not None

        # SAFE filename hint
        item_safe = client.get_item("optical", "S2A_MSIL2A_20261119T0530_TEST")
        assert item_safe is not None

        # Explicit provider="cdse"
        item_prov = client.get_item("optical", "ANY_ITEM_ID", provider="cdse")
        assert item_prov is not None

    with patch.object(client._providers[Category.OPTICAL], "get_item", return_value=None), \
         patch.object(client._cdse_provider, "get_item", return_value=mock_cdse_res):
        # Fallback to CDSE
        item_fallback = client.get_item("optical", "UNKNOWN_AWS_ID")
        assert item_fallback is not None

    # 3. Download routing to CDSE provider
    with patch.object(client._cdse_provider, "download", return_value="/tmp/cdse_dl.zip") as mock_cdse_dl:
        dl1 = client.download(mock_cdse_res, outdir="/tmp")
        assert dl1 == "/tmp/cdse_dl.zip"

    # Download with composite
    mock_opt_res = SearchResult(
        id="AWS_OPT_SCENE",
        collection="s2",
        category=Category.OPTICAL,
        provider="aws",
        assets={"visual": Asset(key="visual", href="https://example.com/vis.tif")}
    )
    with patch.object(client._providers[Category.OPTICAL], "download", return_value=str(tmp_path / "bands")), \
         patch("omniearth.processors.create_composite_from_downloaded", return_value=str(tmp_path / "comp_RGB.tif")):
        comp_res = client.download(mock_opt_res, composite="rgb", outdir=str(tmp_path))
        assert comp_res.endswith("comp_RGB.tif")

    # 4. download_all routing with CDSE (returns {"data": dl_path})
    with patch.object(client._cdse_provider, "download", return_value="/tmp/cdse_all.zip"):
        dl_all_cdse = client.download_all(mock_cdse_res, format="safe", outdir="/tmp")
        assert dl_all_cdse == {"data": "/tmp/cdse_all.zip"}

    # download_all with extra kwargs and composite
    with patch.object(client, "download", return_value="/tmp/part.tif"), \
         patch("omniearth.processors.create_composite_from_downloaded", return_value="/tmp/all_comp.tif"):
        dl_all_comp = client.download_all(mock_opt_res, composite="rgb", outdir="/tmp", verify_checksum=True, custom_kw=1)
        assert dl_all_comp["composite"] == "/tmp/all_comp.tif"

    # 5. download_many with extra kwargs
    with patch.object(client, "download", return_value="/tmp/many_part.tif"):
        dl_many_extra = client.download_many([mock_cdse_res], format="safe", bands="rgb", verify_checksum=True, composite="rgb")
        assert dl_many_extra == ["/tmp/many_part.tif"]

    # 6. search_and_download with extra kwargs
    from omniearth.models import SearchResults
    results_sr = SearchResults([mock_cdse_res], client=client)
    with patch.object(client, "search", return_value=results_sr), \
         patch.object(client, "download_many", return_value=["/tmp/snd.zip"]):
        dl_snd = client.search_and_download(
            category="optical",
            bbox=[0, 0, 1, 1],
            format="safe",
            bands="rgb",
            verify_checksum=True,
            composite="rgb"
        )
        assert dl_snd == ["/tmp/snd.zip"]


def test_client_download_folder_and_zip(tmp_path):
    client = OmniEarth()
    mock_res = SearchResult(
        id="scene_zip_01",
        collection="test",
        category=Category.OPTICAL,
        provider="aws",
        assets={
            "visual": Asset(key="visual", href="https://example.com/visual.tif"),
            "preview": Asset(key="preview", href="https://example.com/visual.tif"),
            "data": Asset(key="data", href="https://example.com/data.tif"),
        }
    )
    with patch.object(client._providers[Category.OPTICAL], "download", side_effect=lambda result, asset_key, outdir, resume, multipart, max_workers: os.path.join(outdir, f"{asset_key}.tif")):
        # Single download with zip=True
        zip_path = client.download(mock_res, asset_key="visual", outdir=str(tmp_path), folder=True, zip=True)
        assert zip_path.endswith(".zip")
        assert os.path.exists(zip_path)

        # Download all with zip=True and deduplication mapping verification
        all_res = client.download_all(mock_res, outdir=str(tmp_path / "multi"), folder=True, zip=True)
        assert "zip" in all_res
        assert all_res["zip"].endswith(".zip")
        assert os.path.exists(all_res["zip"])
        assert all_res["preview"] == all_res["visual"]

        # CDSE zip return branch in download_all
        cdse_res = SearchResult(
            id="cdse_item_01",
            collection="c",
            category=Category.OPTICAL,
            provider="cdse",
            assets={}
        )
        with patch.object(client._cdse_provider, "download", return_value="/tmp/mock_cdse.zip"):
            cdse_out = client.download_all(cdse_res, outdir=str(tmp_path), zip=True)
            assert cdse_out["zip"] == "/tmp/mock_cdse.zip"

        with patch.object(client._cdse_provider, "download", return_value=str(tmp_path / "mock_band.tif")):
            cdse_out2 = client.download_all(cdse_res, outdir=str(tmp_path), zip=True)
            assert cdse_out2["zip"].endswith(".zip")
            assert os.path.exists(cdse_out2["zip"])


def test_client_init_update_check_exception(monkeypatch):
    monkeypatch.setattr(
        "omniearth.version_checker.check_for_updates",
        MagicMock(side_effect=RuntimeError("check failed"))
    )
    client = OmniEarth()
    assert client is not None


def test_client_estimate_download_size_clip_mosaic_and_processing(tmp_path, monkeypatch):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from omniearth.models import Asset, SearchResult

    client = OmniEarth()
    r1 = SearchResult(
        id="S2_SZ1",
        collection="sentinel-2-l2a",
        category=Category.OPTICAL,
        provider="aws",
        assets={"visual": Asset(key="visual", href="https://example.com/1.tif", size_bytes=2048)},
    )
    r2 = SearchResult(
        id="S2_SZ2",
        collection="sentinel-2-l2a",
        category=Category.OPTICAL,
        provider="aws",
        assets={"visual": Asset(key="visual", href="https://example.com/2.tif")},
    )
    r3 = SearchResult(
        id="S2_SZ3",
        collection="sentinel-2-l2a",
        category=Category.OPTICAL,
        provider="aws",
        assets={"visual": Asset(key="visual", href="https://example.com/fail.tif")},
    )

    def fake_head(url, **kwargs):
        if "2.tif" in url:
            return MagicMock(headers={"Content-Length": "4096"})
        raise RuntimeError("head failed")

    monkeypatch.setattr("requests.head", fake_head)
    est = client.estimate_download_size([r1, r2, r3], asset_key="visual")
    assert est["count"] == 3
    assert est["total_bytes"] == 6144
    assert est["unknown_count"] == 1

    # Write real local GeoTIFFs for clip fallback & mosaic tests
    tif1 = tmp_path / "t1.tif"
    tif2 = tmp_path / "t2.tif"
    for p, x0 in ((tif1, 78.0), (tif2, 78.1)):
        with rasterio.open(
            p, "w", driver="GTiff", height=10, width=10, count=1, dtype="float32",
            crs="EPSG:4326", transform=from_origin(x0, 20.1, 0.01, 0.01)
        ) as dst:
            dst.write(np.full((1, 10, 10), 0.5, dtype="float32"))

    with monkeypatch.context() as mp:
        # Remote clip success
        mp.setattr("omniearth.processors.clip_raster_to_aoi", lambda source, aoi, output_path, cog=False: str(tif1))
        out_remote = client.download(r1, asset_key="visual", outdir=str(tmp_path), clip_aoi=[78.0, 20.0, 78.1, 20.1], cog=True)
        assert out_remote == str(tif1)

        # Remote clip failure falls back to normal download + local clip
        def clip_remote_fail_local_ok(source, aoi, output_path, cog=False):
            if str(source).startswith("http"):
                raise RuntimeError("remote blocked")
            return str(tif1)

        mp.setattr("omniearth.processors.clip_raster_to_aoi", clip_remote_fail_local_ok)
        with patch.object(client._providers[Category.OPTICAL], "download", return_value=str(tif1)):
            out_fallback = client.download(r1, asset_key="visual", outdir=str(tmp_path), clip_aoi=[78.0, 20.0, 78.1, 20.1])
            assert out_fallback == str(tif1)

    # download_many with clip_aoi + mosaic_path + cog
    with patch.object(client, "download", side_effect=[str(tif1), str(tif2)]):
        m_out = client.download_many(
            [r1, r2], outdir=str(tmp_path), clip_aoi=[78.0, 20.0, 78.2, 20.1],
            mosaic_path=str(tmp_path / "m.tif"), cog=True
        )
        assert os.path.exists(m_out)

    # Client processing wrappers (exercising real rasterio processors)
    clipped = client.clip_raster(str(tif1), [78.01, 20.01, 78.08, 20.08], str(tmp_path / "c.tif"))
    assert os.path.exists(clipped)
    assert os.path.exists(client.mosaic_rasters([str(tif1), str(tif2)], str(tmp_path / "m2.tif")))
    assert os.path.exists(client.reproject_raster(str(tif1), str(tmp_path / "rep.tif"), dst_crs="EPSG:32644"))
    assert os.path.exists(client.align_stack([str(tif1), str(tif2)], str(tmp_path / "st.tif")))

    mask_tif = tmp_path / "scl.tif"
    with rasterio.open(
        mask_tif, "w", driver="GTiff", height=10, width=10, count=1, dtype="uint8",
        crs="EPSG:4326", transform=from_origin(78.0, 20.1, 0.01, 0.01)
    ) as dst:
        dst.write(np.full((1, 10, 10), 4, dtype="uint8"))

    assert client.mask_clouds(str(tif1), str(mask_tif), str(tmp_path / "mk.tif"))["valid_pixel_pct"] == 100.0
    assert os.path.exists(client.temporal_composite([str(tif1), str(tif1)], str(tmp_path / "tc.tif")))
    assert os.path.exists(client.compute_raster_index("ndvi", {"nir": str(tif1), "red": str(tif1)}, str(tmp_path / "ni.tif")))
    assert len(client.zonal_stats(str(tif1), [78.01, 20.01, 78.08, 20.08])) == 1
    assert len(client.sample_points(str(tif1), [(78.05, 20.05)])) == 1
    assert os.path.exists(client.preview_raster(str(tif1), str(tmp_path / "prev.png")))








