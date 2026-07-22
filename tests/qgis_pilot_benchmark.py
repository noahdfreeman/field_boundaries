# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a real county benchmark inside an installed QGIS Python environment.

Set FIELD_BOUNDARY_PILOT_DATA to a source-data folder. Optional environment
variables: FIELD_BOUNDARY_STATE (default IN), FIELD_BOUNDARY_COUNTY (default
18023), and FIELD_BOUNDARY_BENCHMARK_RUNS (default 2 to demonstrate caching).
The script never deletes source data or prior results.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qgis.core import QgsApplication, QgsProcessingFeedback, QgsVectorLayer


class ConsoleFeedback(QgsProcessingFeedback):
    def pushInfo(self, info: str) -> None:
        print(info, flush=True)

    def pushWarning(self, warning: str) -> None:
        print(f"WARNING: {warning}", flush=True)


def main() -> None:
    data_value = os.environ.get("FIELD_BOUNDARY_PILOT_DATA", "").strip()
    if not data_value:
        raise SystemExit("Set FIELD_BOUNDARY_PILOT_DATA to the local source-data folder")
    data_folder = Path(data_value).resolve()
    prefix = os.environ.get("QGIS_PREFIX_PATH", "/usr")
    QgsApplication.setPrefixPath(prefix, True)
    app = QgsApplication([], False)
    app.initQgis()
    provider = None
    try:
        for candidate in (
            Path(prefix) / "python" / "plugins",
            Path(prefix) / "share" / "qgis" / "python" / "plugins",
        ):
            if candidate.is_dir() and str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
        from processing.core.Processing import Processing

        Processing.initialize()
        from field_boundary_tools.location_catalog import state_index_for_usps
        from field_boundary_tools.provider import FieldBoundaryToolsProvider

        provider = FieldBoundaryToolsProvider()
        QgsApplication.processingRegistry().addProvider(provider)
        import processing

        runs = max(1, int(os.environ.get("FIELD_BOUNDARY_BENCHMARK_RUNS", "2")))
        state = os.environ.get("FIELD_BOUNDARY_STATE", "IN")
        county = os.environ.get("FIELD_BOUNDARY_COUNTY", "18023")
        for run_number in range(1, runs + 1):
            started = time.perf_counter()
            result = processing.run(
                "field_boundary_tools:create_county_field_layer",
                {
                    "STATE": state_index_for_usps(state),
                    "COUNTY": county,
                    "DATA_FOLDER": str(data_folder),
                },
                feedback=ConsoleFeedback(),
            )
            elapsed = time.perf_counter() - started
            output = QgsVectorLayer(str(result["OUTPUT"]), "benchmark", "ogr")
            inventory = json.loads(
                Path(result["INVENTORY"]).read_text(encoding="utf-8")
            )
            print(
                json.dumps(
                    {
                        "run": run_number,
                        "seconds": round(elapsed, 3),
                        "features": output.featureCount(),
                        "output": str(result["OUTPUT"]),
                        "cache_hits": inventory["processing"]["cache_hits"],
                        "cache_misses": inventory["processing"]["cache_misses"],
                    }
                )
            )
            del output
    finally:
        if provider is not None:
            QgsApplication.processingRegistry().removeProvider(provider)
        app.exitQgis()


if __name__ == "__main__":
    main()

