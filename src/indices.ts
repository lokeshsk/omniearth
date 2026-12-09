/**
 * OmniEarth Universal Multi-Domain Spectral & Biophysical Index Engine (TypeScript)
 * =================================================================================
 * Computes sensor-agnostic radiometric and biophysical indices across remote sensing domains.
 */

export const SUPPORTED_INDICES = [
  "ndvi",
  "kndvi",
  "rvi",
  "dvi",
  "evi",
  "savi",
  "msavi",
  "osavi",
  "ndre",
  "ndpi",
  "nirv",
  "gemi",
  "ndwi",
  "mndwi",
  "awei",
  "ndsi",
  "ndbi",
  "bsi",
  "nbr",
  "bai",
  "clay_ratio",
  "iron_oxide",
  "ferrous"
] as const;

export type SupportedIndex = typeof SUPPORTED_INDICES[number];

const EPSILON = 1e-8;

const REQUIRED_BANDS: Record<string, string[]> = {
  ndvi: ["nir", "red"],
  kndvi: ["nir", "red"],
  rvi: ["nir", "red"],
  dvi: ["nir", "red"],
  evi: ["nir", "red", "blue"],
  savi: ["nir", "red"],
  msavi: ["nir", "red"],
  osavi: ["nir", "red"],
  ndre: ["nir", "rededge"],
  ndpi: ["nir", "red", "swir"],
  nirv: ["nir", "red"],
  gemi: ["nir", "red"],
  ndwi: ["green", "nir"],
  mndwi: ["green", "swir"],
  awei: ["green", "nir", "swir"],
  ndsi: ["green", "swir"],
  ndbi: ["nir", "swir"],
  bsi: ["nir", "red", "blue", "swir"],
  nbr: ["nir", "swir"],
  bai: ["nir", "red"],
  clay_ratio: ["swir", "swir2"],
  iron_oxide: ["red", "blue"],
  ferrous: ["nir", "swir"]
};

export interface IndexInputs {
  nir?: number[] | number;
  red?: number[] | number;
  green?: number[] | number;
  blue?: number[] | number;
  rededge?: number[] | number;
  swir?: number[] | number;
  swir2?: number[] | number;
  lFactor?: number;
}

export interface IndexStats {
  index: string;
  mean: number;
  min: number;
  max: number;
  std: number;
  data: number | number[];
}

function calcScalar(
  idx: string,
  n?: number,
  r?: number,
  g?: number,
  b?: number,
  re?: number,
  s?: number,
  lFactor = 0.5,
  s2?: number
): number {
  const key = idx.toLowerCase();
  const req = REQUIRED_BANDS[key];
  if (!req) {
    throw new Error(`Unsupported index '${idx}'. Supported: ${SUPPORTED_INDICES.join(", ")}`);
  }

  const bandMap: Record<string, number | undefined> = {
    nir: n,
    red: r,
    green: g,
    blue: b,
    rededge: re,
    swir: s,
    swir2: s2
  };
  const missing = req.filter((name) => bandMap[name] === undefined);
  if (missing.length > 0) {
    const legacyMessages: Record<string, string> = {
      ndvi: "Red band required to compute NDVI",
      ndwi: "Green band required to compute NDWI",
      ndre: "RedEdge band required to compute NDRE",
      evi: "Red and Blue bands required to compute EVI",
      nbr: "SWIR band required to compute NBR",
      savi: "Red band required to compute SAVI",
      msavi: "Red band required to compute MSAVI",
      bsi: "Red, Blue, and SWIR bands required to compute BSI",
      mndwi: "Green and SWIR bands required to compute MNDWI"
    };
    if (legacyMessages[key] && missing.some((b) => b !== "nir")) {
      throw new Error(legacyMessages[key]);
    }
    throw new Error(`Missing required band(s) for ${key.toUpperCase()}: ${missing.join(", ")}`);
  }

  switch (key) {
    case "ndvi":
      return (n! - r!) / (n! + r! + EPSILON);
    case "kndvi": {
      const ndvi = (n! - r!) / (n! + r! + EPSILON);
      return Math.tanh(ndvi * ndvi);
    }
    case "rvi":
      return n! / (r! + EPSILON);
    case "dvi":
      return n! - r!;
    case "evi":
      return 2.5 * ((n! - r!) / (n! + 6.0 * r! - 7.5 * b! + 1.0 + EPSILON));
    case "savi":
      return ((1.0 + lFactor) * (n! - r!)) / (n! + r! + lFactor + EPSILON);
    case "msavi": {
      const term = Math.max(0, Math.pow(2.0 * n! + 1.0, 2) - 8.0 * (n! - r!));
      return (2.0 * n! + 1.0 - Math.sqrt(term)) / 2.0;
    }
    case "osavi":
      return (n! - r!) / (n! + r! + 0.16 + EPSILON);
    case "ndre":
      return (n! - re!) / (n! + re! + EPSILON);
    case "ndpi": {
      const combo = 0.74 * r! + 0.26 * s!;
      return (n! - combo) / (n! + combo + EPSILON);
    }
    case "nirv":
      return n! * ((n! - r!) / (n! + r! + EPSILON));
    case "gemi": {
      const eta = (2.0 * (n! * n! - r! * r!) + 1.5 * n! + 0.5 * r!) / (n! + r! + 0.5 + EPSILON);
      return eta * (1.0 - 0.25 * eta) - (r! - 0.125) / (1.0 - r! + EPSILON);
    }
    case "ndwi":
      return (g! - n!) / (g! + n! + EPSILON);
    case "mndwi":
    case "ndsi":
      return (g! - s!) / (g! + s! + EPSILON);
    case "awei":
      return 4.0 * (g! - s!) - (0.25 * n! + 2.75 * s!);
    case "ndbi":
      return (s! - n!) / (s! + n! + EPSILON);
    case "bsi": {
      const num = s! + r! - (n! + b!);
      const denom = s! + r! + (n! + b!) + EPSILON;
      return num / denom;
    }
    case "nbr":
      return (n! - s!) / (n! + s! + EPSILON);
    case "bai":
      return 1.0 / (Math.pow(0.1 - r!, 2) + Math.pow(0.06 - n!, 2) + EPSILON);
    case "clay_ratio":
      return s! / (s2! + EPSILON);
    case "iron_oxide":
      return r! / (b! + EPSILON);
    default:
      return s! / (n! + EPSILON); // ferrous
  }
}

export function computeSpectralIndex(
  index: string,
  inputs: IndexInputs
): IndexStats {
  const idx = index.toLowerCase();
  const { nir, red, green, blue, rededge, swir, swir2, lFactor = 0.5 } = inputs;
  const arrays = [nir, red, green, blue, rededge, swir, swir2].filter((v) => Array.isArray(v)) as number[][];

  if (arrays.length > 0) {
    const len = arrays[0].length;
    const expand = (v?: number[] | number): (number | undefined)[] =>
      Array.isArray(v) ? v : v !== undefined ? new Array(len).fill(v) : new Array(len).fill(undefined);

    const nList = expand(nir);
    const rList = expand(red);
    const gList = expand(green);
    const bList = expand(blue);
    const reList = expand(rededge);
    const sList = expand(swir);
    const s2List = expand(swir2);

    const data = Array.from({ length: len }, (_, i) =>
      calcScalar(idx, nList[i], rList[i], gList[i], bList[i], reList[i], sList[i], lFactor, s2List[i])
    );

    const sum = data.reduce((a, b) => a + b, 0);
    const mean = data.length > 0 ? sum / data.length : 0;
    const min = data.length > 0 ? Math.min(...data) : 0;
    const max = data.length > 0 ? Math.max(...data) : 0;
    const variance = data.length > 0 ? data.reduce((acc, v) => acc + Math.pow(v - mean, 2), 0) / data.length : 0;
    const std = Math.sqrt(variance);

    return { index: idx, mean, min, max, std, data };
  }

  const val = calcScalar(
    idx,
    nir as number | undefined,
    red as number | undefined,
    green as number | undefined,
    blue as number | undefined,
    rededge as number | undefined,
    swir as number | undefined,
    lFactor,
    swir2 as number | undefined
  );
  return { index: idx, mean: val, min: val, max: val, std: 0, data: val };
}
