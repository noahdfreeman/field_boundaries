# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline state and county catalog used by the Processing interface."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional


CATALOG_DIRECTORY = Path(__file__).with_name("county_catalog")


@lru_cache(maxsize=1)
def states() -> List[Dict[str, Any]]:
    """Return the bundled states and county equivalents in display order."""

    records: List[Dict[str, Any]] = []
    for path in sorted(CATALOG_DIRECTORY.glob("*.json")):
        with path.open("r", encoding="utf-8") as stream:
            record = json.load(stream)
        record["counties"] = sorted(
            record.get("counties", []), key=lambda item: item["name"]
        )
        records.append(record)
    return sorted(records, key=lambda item: item["name"])


def state_labels() -> List[str]:
    return [f"{record['name']} ({record['usps']})" for record in states()]


def state_for_index(index: int) -> Dict[str, Any]:
    records = states()
    if not records:
        raise ValueError("The bundled state/county catalog is empty")
    if index < 0 or index >= len(records):
        raise ValueError(f"State selection is out of range: {index}")
    return records[index]


def state_index_for_usps(usps: str) -> int:
    wanted = usps.upper()
    for index, record in enumerate(states()):
        if record["usps"] == wanted:
            return index
    raise ValueError(f"Unknown state or territory code: {usps}")


def counties_for_state_index(index: int) -> List[Dict[str, str]]:
    return list(state_for_index(index)["counties"])


def county_for_fips(state: Dict[str, Any], county_fips: str) -> Optional[Dict[str, str]]:
    wanted = str(county_fips).strip().zfill(5)
    for county in state["counties"]:
        if county["fips"] == wanted:
            return county
    return None


def safe_name(value: str) -> str:
    """Convert a display name to a filesystem-safe, readable token."""

    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_")
    return cleaned or "unknown"

