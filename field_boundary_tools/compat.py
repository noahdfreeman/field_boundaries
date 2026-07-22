# SPDX-License-Identifier: GPL-3.0-or-later
"""Dependency-free helpers for cross-version QGIS compatibility."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple


def filter_supported_parameters(
    parameters: Dict[str, Any], supported_names: Iterable[str]
) -> Tuple[Dict[str, Any], List[str]]:
    """Return only parameters accepted by an installed algorithm.

    QGIS adds optional Processing parameters over time. Filtering against the
    live registry lets one source package run on multiple supported releases
    without maintaining version-specific copies of the geometry workflow.
    """

    supported = set(supported_names)
    filtered = {key: value for key, value in parameters.items() if key in supported}
    omitted = sorted(key for key in parameters if key not in supported)
    return filtered, omitted

