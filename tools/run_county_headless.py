# SPDX-License-Identifier: GPL-3.0-or-later
"""Run one county from a terminal configured with QGIS Python."""

import argparse
import os
import sys
from pathlib import Path

from qgis.core import QgsApplication, QgsProcessingFeedback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data_folder", type=Path)
    parser.add_argument("state")
    parser.add_argument("county_fips")
    args = parser.parse_args()
    prefix = Path(os.environ.get("QGIS_PREFIX_PATH", QgsApplication.prefixPath()))
    QgsApplication.setPrefixPath(str(prefix), True)
    plugins = prefix / "python" / "plugins"
    if plugins.is_dir(): sys.path.insert(0, str(plugins))
    app = QgsApplication([], False)
    app.initQgis()
    from processing.core.Processing import Processing
    Processing.initialize()
    from field_boundary_tools.location_catalog import state_index_for_usps
    from field_boundary_tools.provider import FieldBoundaryToolsProvider
    provider = FieldBoundaryToolsProvider()
    registry = QgsApplication.processingRegistry()
    registry.addProvider(provider)
    import processing
    try:
        result = processing.run("field_boundary_tools:create_county_field_layer", {
            "STATE": state_index_for_usps(args.state), "COUNTY": args.county_fips,
            "DATA_FOLDER": str(args.data_folder), "MIN_CULTIVATED_PERCENT": 50,
            "ROAD_BUFFER": 30, "STREAM_BUFFER": 20, "BUILDING_BUFFER": 50,
            "TURBINE_DIAMETER": 60, "TURBINE_DRIVEWAY_WIDTH": 24,
            "MINIMUM_AREA_ACRES": 2,
        }, feedback=QgsProcessingFeedback())
        print(result)
    finally:
        registry.removeProvider(provider)
        app.exitQgis()


if __name__ == "__main__":
    main()
