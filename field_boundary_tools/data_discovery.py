# SPDX-License-Identifier: GPL-3.0-or-later
"""Filename and layer-name heuristics for discovering field-boundary inputs."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple


SUPPORTED_VECTOR_SUFFIXES = {
    ".fgb",
    ".geojson",
    ".gpkg",
    ".json",
    ".kml",
    ".parquet",
    ".shp",
    ".sqlite",
}

SUPPORTED_RASTER_SUFFIXES = {".tif", ".tiff"}

OFFICIAL_FTW_STATE_PATTERN = re.compile(
    r"^US_([A-Z]{2})\.parquet$", re.IGNORECASE
)

ROLE_PATTERNS: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "aoi": (
        ("aoi buffer", 100),
        ("county boundary", 95),
        ("county boundaries", 95),
        ("counties", 75),
        ("county", 45),
        ("aoi", 80),
    ),
    "crop_sequence_boundaries": (
        ("crop sequence boundaries", 110),
        ("crop sequence boundary", 110),
        ("crop sequence", 95),
        ("csb", 85),
    ),
    "cultivated_layer": (
        ("cultivated data layer", 120),
        ("cultivated layer", 115),
        ("cultivated", 95),
    ),
    "cdl_2025": (
        ("2025 10m cdls", 130),
        ("2025 30m cdls", 125),
        ("2025 cdl", 120),
        ("cdl 2025", 120),
    ),
    "cdl_2024": (
        ("2024 10m cdls", 130),
        ("2024 30m cdls", 125),
        ("2024 cdl", 120),
        ("cdl 2024", 120),
    ),
    "irrigation": (
        ("lgrip30 l3", 150),
        ("lgrip30", 145),
        ("conus irrigation data layer", 140),
        ("irrigation data layer", 120),
        ("irrigation", 90),
        ("irrigated", 85),
    ),
    "ftw": (
        ("fields of the world", 110),
        ("fieldsoftheworld", 105),
        ("ftw", 80),
    ),
    "clu": (
        ("common land unit", 110),
        ("common land units", 110),
        ("clu", 80),
    ),
    "parcels": (
        ("tax parcel", 110),
        ("cadastral", 95),
        ("parcel", 85),
    ),
    "roads": (
        ("primary roads", 105),
        ("secondary roads", 105),
        ("local roads", 105),
        ("prisecroads", 100),
        ("tiger roads", 95),
        ("road", 70),
        ("street", 55),
    ),
    "hydrography": (
        ("nhd flowline", 110),
        ("flowline", 100),
        ("hydrography", 95),
        ("stream", 70),
    ),
    "buildings": (
        ("building footprints", 110),
        ("building footprint", 110),
        ("buildings", 90),
        ("building", 80),
    ),
    "wind_turbines": (
        ("uswtdb", 130),
        ("wind turbine database", 125),
        ("wind turbines", 115),
        ("wind turbine", 110),
    ),
    "solar": (
        ("uspvdb", 140),
        ("large scale solar photovoltaic", 130),
        ("industrial solar", 120),
        ("solar photovoltaic database", 120),
    ),
    "padus": (
        ("pad us", 110),
        ("padus", 110),
        ("protected areas", 75),
    ),
}


def normalized_label(*parts: str) -> str:
    return " ".join(
        re.sub(r"[^a-z0-9]+", " ", str(part).lower()).strip() for part in parts
    ).strip()


def role_scores(label: str) -> Dict[str, int]:
    normalized = normalized_label(label)
    scores: Dict[str, int] = {}
    for role, patterns in ROLE_PATTERNS.items():
        score = max((weight for pattern, weight in patterns if pattern in normalized), default=0)
        if score:
            scores[role] = score
    return scores


def best_role(label: str) -> Optional[Tuple[str, int]]:
    scores = role_scores(label)
    if not scores:
        return None
    return max(scores.items(), key=lambda item: (item[1], item[0]))


def official_ftw_state(path: Path) -> Optional[str]:
    """Return the state code encoded by an official FTW US_XX.parquet file."""

    match = OFFICIAL_FTW_STATE_PATTERN.fullmatch(path.name)
    return match.group(1).upper() if match else None


def candidate_paths(folder: Path) -> Iterator[Path]:
    """Yield supported vector/raster files and GDBs without entering GDBs."""

    for root, directories, files in os.walk(str(folder)):
        root_path = Path(root)
        # Completed generator outputs live under the selected data folder. Never
        # rediscover those results as source data on a later run.
        if {"input_inventory.json", "run_summary.txt"}.issubset(set(files)):
            directories[:] = []
            continue
        geodatabases = [name for name in directories if name.lower().endswith(".gdb")]
        for name in sorted(geodatabases):
            yield root_path / name
        directories[:] = [
            name
            for name in directories
            if not name.lower().endswith(".gdb") and not name.startswith(".")
        ]
        for name in sorted(files):
            path = root_path / name
            suffix = path.suffix.lower()
            if suffix not in SUPPORTED_VECTOR_SUFFIXES | SUPPORTED_RASTER_SUFFIXES:
                continue
            if suffix == ".json":
                try:
                    beginning = path.read_text(encoding="utf-8", errors="ignore")[:4096]
                except OSError:
                    continue
                if '"FeatureCollection"' not in beginning and '"Feature"' not in beginning:
                    continue
            yield path

