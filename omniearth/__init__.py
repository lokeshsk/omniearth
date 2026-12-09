"""
OmniEarth
=========
Universal Multi-Modal Open Earth Observation, Hyperspectral, and Weather Data Engine.

Author: Lokesh S. K. (https://lokeshsk.github.io)
Repository: https://github.com/lokeshsk/omniearth
"""

__version__ = "1.7.0"
__author__ = "Lokesh Kumar"

from omniearth.client import OmniEarth
from omniearth.models import AOI, SearchResult, SearchResults, Asset, Category, FilterOptions
from omniearth.indices import (
    SUPPORTED_INDICES,
    evaluate_index,
    compute_spectral_index,
    calculate_ndvi,
    calculate_kndvi,
    calculate_rvi,
    calculate_dvi,
    calculate_ndwi,
    calculate_ndre,
    calculate_evi,
    calculate_nbr,
    calculate_savi,
    calculate_msavi,
    calculate_osavi,
    calculate_ndpi,
    calculate_nirv,
    calculate_gemi,
    calculate_bsi,
    calculate_mndwi,
    calculate_ndsi,
    calculate_ndbi,
    calculate_awei,
    calculate_bai,
)

from omniearth.version_checker import check_for_updates, whats_new

__all__ = [
    "OmniEarth",
    "AOI",
    "SearchResult",
    "SearchResults",
    "Asset",
    "Category",
    "FilterOptions",
    "SUPPORTED_INDICES",
    "evaluate_index",
    "check_for_updates",
    "whats_new",
    "compute_spectral_index",
    "calculate_ndvi",
    "calculate_kndvi",
    "calculate_rvi",
    "calculate_dvi",
    "calculate_ndwi",
    "calculate_ndre",
    "calculate_evi",
    "calculate_nbr",
    "calculate_savi",
    "calculate_msavi",
    "calculate_osavi",
    "calculate_ndpi",
    "calculate_nirv",
    "calculate_gemi",
    "calculate_bsi",
    "calculate_mndwi",
    "calculate_ndsi",
    "calculate_ndbi",
    "calculate_awei",
    "calculate_bai",
]
