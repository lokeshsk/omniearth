"""
OmniEarth Universal Multi-Domain Spectral & Biophysical Index Engine
====================================================================
Sensor-agnostic radiometric and biophysical index engine supporting scalar values,
lists, and 2D NumPy raster arrays across all remote sensing domains:
- Vegetation & Ecology: NDVI, kNDVI, EVI, SAVI, MSAVI, OSAVI, NDRE, RVI, DVI, NDPI, NIRv, GEMI
- Water, Flood & Coast: NDWI, MNDWI, AWEI
- Cryosphere & Snow:    NDSI
- Urban & Land Cover:   NDBI, BSI
- Fire & Thermal:       NBR, BAI
- Geology & Minerals:   CLAY_RATIO, IRON_OXIDE, FERROUS
"""

import json
import math
from typing import Any, Dict, List, Optional, Tuple

EPSILON = 1e-8

INDEX_REQUIRED_BANDS: Dict[str, Tuple[str, ...]] = {
    "ndvi": ("nir", "red"),
    "kndvi": ("nir", "red"),
    "rvi": ("nir", "red"),
    "dvi": ("nir", "red"),
    "evi": ("nir", "red", "blue"),
    "savi": ("nir", "red"),
    "msavi": ("nir", "red"),
    "osavi": ("nir", "red"),
    "ndre": ("nir", "rededge"),
    "ndpi": ("nir", "red", "swir"),
    "nirv": ("nir", "red"),
    "gemi": ("nir", "red"),
    "ndwi": ("green", "nir"),
    "mndwi": ("green", "swir"),
    "awei": ("green", "nir", "swir"),
    "ndsi": ("green", "swir"),
    "ndbi": ("nir", "swir"),
    "bsi": ("nir", "red", "blue", "swir"),
    "nbr": ("nir", "swir"),
    "bai": ("nir", "red"),
    "clay_ratio": ("swir", "swir2"),
    "iron_oxide": ("red", "blue"),
    "ferrous": ("nir", "swir"),
}

SUPPORTED_INDICES: List[str] = list(INDEX_REQUIRED_BANDS.keys())


def _is_array_like(val: Any) -> bool:
    return hasattr(val, "__array__") or hasattr(val, "dtype")


def _math_tanh(x: Any) -> Any:
    if _is_array_like(x):
        import numpy as np
        return np.tanh(x)
    return math.tanh(x)


def _math_sqrt_nonneg(x: Any) -> Any:
    if _is_array_like(x):
        import numpy as np
        return np.sqrt(np.maximum(0.0, x))
    return math.sqrt(max(0.0, x))


def _to_float(val: Optional[Any]) -> Optional[Any]:
    if val is None or _is_array_like(val):
        return val
    return float(val)


def evaluate_index(
    index_name: str,
    nir: Optional[Any] = None,
    red: Optional[Any] = None,
    green: Optional[Any] = None,
    blue: Optional[Any] = None,
    rededge: Optional[Any] = None,
    swir: Optional[Any] = None,
    swir2: Optional[Any] = None,
    l_factor: float = 0.5,
) -> Any:
    """
    Evaluate a supported spectral index over scalars or NumPy arrays.
    Validates required bands using INDEX_REQUIRED_BANDS before evaluation.
    """
    idx = index_name.lower()
    if idx not in INDEX_REQUIRED_BANDS:
        raise ValueError(
            f"Unsupported index '{index_name}'. Supported indices: {', '.join(SUPPORTED_INDICES)}"
        )

    band_map = {
        "nir": _to_float(nir),
        "red": _to_float(red),
        "green": _to_float(green),
        "blue": _to_float(blue),
        "rededge": _to_float(rededge),
        "swir": _to_float(swir),
        "swir2": _to_float(swir2),
    }

    missing = [b for b in INDEX_REQUIRED_BANDS[idx] if band_map[b] is None]
    if missing:
        legacy_messages = {
            "ndvi": "Red band required to compute NDVI",
            "ndwi": "Green band required to compute NDWI",
            "ndre": "RedEdge band required to compute NDRE",
            "evi": "Red and Blue bands required to compute EVI",
            "nbr": "SWIR band required to compute NBR",
            "savi": "Red band required to compute SAVI",
            "msavi": "Red band required to compute MSAVI",
            "bsi": "Red, Blue, and SWIR bands required to compute BSI",
            "mndwi": "Green and SWIR bands required to compute MNDWI",
        }
        if idx in legacy_messages and any(b != "nir" for b in missing):
            raise ValueError(legacy_messages[idx])
        raise ValueError(f"Missing required band(s) for {idx.upper()}: {', '.join(missing)}")

    n = band_map["nir"]
    r = band_map["red"]
    g = band_map["green"]
    b = band_map["blue"]
    re = band_map["rededge"]
    s = band_map["swir"]
    s2 = band_map["swir2"]

    if idx == "ndvi":
        return (n - r) / (n + r + EPSILON)
    if idx == "kndvi":
        ndvi = (n - r) / (n + r + EPSILON)
        return _math_tanh(ndvi * ndvi)
    if idx == "rvi":
        return n / (r + EPSILON)
    if idx == "dvi":
        return n - r
    if idx == "evi":
        return 2.5 * ((n - r) / (n + 6.0 * r - 7.5 * b + 1.0 + EPSILON))
    if idx == "savi":
        return (1.0 + l_factor) * (n - r) / (n + r + l_factor + EPSILON)
    if idx == "msavi":
        term = (2.0 * n + 1.0) ** 2 - 8.0 * (n - r)
        return (2.0 * n + 1.0 - _math_sqrt_nonneg(term)) / 2.0
    if idx == "osavi":
        return (n - r) / (n + r + 0.16 + EPSILON)
    if idx == "ndre":
        return (n - re) / (n + re + EPSILON)
    if idx == "ndpi":
        combo = 0.74 * r + 0.26 * s
        return (n - combo) / (n + combo + EPSILON)
    if idx == "nirv":
        ndvi = (n - r) / (n + r + EPSILON)
        return n * ndvi
    if idx == "gemi":
        eta = (2.0 * (n * n - r * r) + 1.5 * n + 0.5 * r) / (n + r + 0.5 + EPSILON)
        return eta * (1.0 - 0.25 * eta) - ((r - 0.125) / (1.0 - r + EPSILON))
    if idx == "ndwi":
        return (g - n) / (g + n + EPSILON)
    if idx in ("mndwi", "ndsi"):
        return (g - s) / (g + s + EPSILON)
    if idx == "awei":
        return 4.0 * (g - s) - (0.25 * n + 2.75 * s)
    if idx == "ndbi":
        return (s - n) / (s + n + EPSILON)
    if idx == "bsi":
        num = (s + r) - (n + b)
        denom = (s + r) + (n + b) + EPSILON
        return num / denom
    if idx == "nbr":
        return (n - s) / (n + s + EPSILON)
    if idx == "bai":
        return 1.0 / (((0.1 - r) ** 2) + ((0.06 - n) ** 2) + EPSILON)
    if idx == "clay_ratio":
        return s / (s2 + EPSILON)
    if idx == "iron_oxide":
        return r / (b + EPSILON)
    return s / (n + EPSILON)  # ferrous


def _calc_scalar_or_array(
    index_name: str,
    n: Optional[float],
    r: Optional[float] = None,
    g: Optional[float] = None,
    b: Optional[float] = None,
    re: Optional[float] = None,
    s: Optional[float] = None,
    l: float = 0.5,
    s2: Optional[float] = None,
) -> float:
    """Internal formula evaluator for scalar pixel values."""
    return float(
        evaluate_index(
            index_name=index_name,
            nir=n,
            red=r,
            green=g,
            blue=b,
            rededge=re,
            swir=s,
            swir2=s2,
            l_factor=l,
        )
    )


def compute_spectral_index(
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
    Computes a remote sensing spectral index over scalars or lists/arrays.
    Returns a dictionary with summary statistics (mean, min, max, std) and data.
    """
    idx = index.lower()
    seq_inputs = [v for v in (nir, red, green, blue, rededge, swir, swir2) if isinstance(v, (list, tuple))]

    if seq_inputs:
        length = len(seq_inputs[0])
        def _expand(v: Any) -> List[Any]:
            return list(v) if isinstance(v, (list, tuple)) else [v] * length

        n_list = _expand(nir)
        r_list = _expand(red)
        g_list = _expand(green)
        b_list = _expand(blue)
        re_list = _expand(rededge)
        s_list = _expand(swir)
        s2_list = _expand(swir2)

        data = [
            _calc_scalar_or_array(
                idx,
                n_list[i],
                r_list[i],
                g_list[i],
                b_list[i],
                re_list[i],
                s_list[i],
                l=l_factor,
                s2=s2_list[i],
            )
            for i in range(length)
        ]
        mean_val = sum(data) / len(data) if data else 0.0
        min_val = min(data) if data else 0.0
        max_val = max(data) if data else 0.0
        variance = sum((x - mean_val) ** 2 for x in data) / len(data) if data else 0.0
        std_val = variance ** 0.5
    else:
        val = _calc_scalar_or_array(idx, nir, red, green, blue, rededge, swir, l=l_factor, s2=swir2)
        data = val
        mean_val = float(val)
        min_val = float(val)
        max_val = float(val)
        std_val = 0.0

    stats = {
        "index": idx,
        "mean": mean_val,
        "min": min_val,
        "max": max_val,
        "std": std_val,
        "data": data,
    }

    if outpath:
        with open(outpath, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)

    return stats


def calculate_ndvi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for NDVI."""
    return compute_spectral_index("ndvi", nir=nir, red=red)


def calculate_kndvi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Kernel NDVI (kNDVI)."""
    return compute_spectral_index("kndvi", nir=nir, red=red)


def calculate_rvi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Ratio Vegetation Index (RVI)."""
    return compute_spectral_index("rvi", nir=nir, red=red)


def calculate_dvi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Difference Vegetation Index (DVI)."""
    return compute_spectral_index("dvi", nir=nir, red=red)


def calculate_ndwi(green: Any, nir: Any) -> Dict[str, Any]:
    """Convenience function for NDWI (McFeeters)."""
    return compute_spectral_index("ndwi", nir=nir, green=green)


def calculate_ndre(nir: Any, rededge: Any) -> Dict[str, Any]:
    """Convenience function for NDRE."""
    return compute_spectral_index("ndre", nir=nir, rededge=rededge)


def calculate_evi(nir: Any, red: Any, blue: Any) -> Dict[str, Any]:
    """Convenience function for EVI."""
    return compute_spectral_index("evi", nir=nir, red=red, blue=blue)


def calculate_nbr(nir: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for NBR."""
    return compute_spectral_index("nbr", nir=nir, swir=swir)


def calculate_savi(nir: Any, red: Any, l_factor: float = 0.5) -> Dict[str, Any]:
    """Convenience function for SAVI."""
    return compute_spectral_index("savi", nir=nir, red=red, l_factor=l_factor)


def calculate_msavi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for MSAVI."""
    return compute_spectral_index("msavi", nir=nir, red=red)


def calculate_osavi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for OSAVI."""
    return compute_spectral_index("osavi", nir=nir, red=red)


def calculate_ndpi(nir: Any, red: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Normalized Difference Phenology Index (NDPI)."""
    return compute_spectral_index("ndpi", nir=nir, red=red, swir=swir)


def calculate_nirv(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Near-Infrared Reflectance of Vegetation (NIRv)."""
    return compute_spectral_index("nirv", nir=nir, red=red)


def calculate_gemi(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Global Environment Monitoring Index (GEMI)."""
    return compute_spectral_index("gemi", nir=nir, red=red)


def calculate_bsi(nir: Any, red: Any, blue: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Bare Soil Index (BSI)."""
    return compute_spectral_index("bsi", nir=nir, red=red, blue=blue, swir=swir)


def calculate_mndwi(green: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Modified NDWI (MNDWI)."""
    return compute_spectral_index("mndwi", green=green, swir=swir)


def calculate_ndsi(green: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Normalized Difference Snow Index (NDSI)."""
    return compute_spectral_index("ndsi", green=green, swir=swir)


def calculate_ndbi(nir: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Normalized Difference Built-up Index (NDBI)."""
    return compute_spectral_index("ndbi", nir=nir, swir=swir)


def calculate_awei(green: Any, nir: Any, swir: Any) -> Dict[str, Any]:
    """Convenience function for Automated Water Extraction Index (AWEI)."""
    return compute_spectral_index("awei", green=green, nir=nir, swir=swir)


def calculate_bai(nir: Any, red: Any) -> Dict[str, Any]:
    """Convenience function for Burned Area Index (BAI)."""
    return compute_spectral_index("bai", nir=nir, red=red)
