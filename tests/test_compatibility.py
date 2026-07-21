# SPDX-License-Identifier: GPL-3.0-or-later
"""Dependency-free checks for compatibility and package structure."""

from __future__ import annotations

import configparser
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PARENT = ROOT
PLUGIN = ROOT / "field_boundary_tools"
FIXTURE = ROOT / "tests" / "fixtures" / "pilot_minimal"
sys.path.insert(0, str(PLUGIN_PARENT))

from field_boundary_tools.compat import filter_supported_parameters
from field_boundary_tools.data_discovery import (
    best_role,
    candidate_paths,
    official_ftw_state,
)
from field_boundary_tools.location_catalog import (
    county_for_fips,
    state_for_index,
    state_index_for_usps,
    states,
)


class CompatibilityTests(unittest.TestCase):
    def test_newer_parameters_are_omitted_on_older_qgis(self):
        supplied = {
            "INPUT": "layer",
            "OUTPUT": "memory:",
            "METHOD": 0,
            "SEPARATE_DISJOINT": False,
        }
        filtered, omitted = filter_supported_parameters(
            supplied, ["INPUT", "OUTPUT"]
        )
        self.assertEqual(filtered, {"INPUT": "layer", "OUTPUT": "memory:"})
        self.assertEqual(omitted, ["METHOD", "SEPARATE_DISJOINT"])

    def test_plugin_metadata_declares_support_contract(self):
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(PLUGIN / "metadata.txt", encoding="utf-8")
        general = parser["general"]
        self.assertEqual(general["version"], "1.0.0")
        self.assertEqual(general["qgisMinimumVersion"], "3.28")
        self.assertEqual(general["qgisMaximumVersion"], "4.99")
        self.assertEqual(general["hasProcessingProvider"].lower(), "true")
        self.assertEqual(general["experimental"].lower(), "false")

    def test_required_plugin_files_exist(self):
        required = {
            "__init__.py",
            "compat.py",
            "county_catalog.js",
            "create_field_layer.py",
            "counties.json",
            "data_discovery.py",
            "DATA_REQUIREMENTS.md",
            "DATA_REQUIREMENTS.html",
            "LICENSE",
            "location_catalog.py",
            "location_widgets.py",
            "metadata.txt",
            "plugin.py",
            "provider.py",
            "README.md",
        }
        # counties.json was replaced by per-state files to keep catalog assets small.
        required.remove("counties.json")
        self.assertTrue(required.issubset({path.name for path in PLUGIN.iterdir()}))
        self.assertEqual(len(list((PLUGIN / "county_catalog").glob("*.json"))), 52)

    def test_minimal_fixture_is_discoverable_without_manifest(self):
        roles = {
            best_role(path.stem)[0]
            for path in candidate_paths(FIXTURE)
            if best_role(path.stem) is not None
        }
        self.assertIn("aoi", roles)
        self.assertIn("crop_sequence_boundaries", roles)
        self.assertIn("roads", roles)

    def test_completed_run_folders_are_not_rediscovered(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            completed = root / "Indiana_Clinton_County_20260720_110818"
            completed.mkdir()
            (completed / "field_boundaries.gpkg").touch()
            (completed / "input_inventory.json").write_text("{}", encoding="utf-8")
            (completed / "run_summary.txt").write_text("done", encoding="utf-8")
            self.assertEqual(list(candidate_paths(root)), [])

    def test_bundled_county_catalog_contains_clinton_indiana(self):
        self.assertEqual(len(states()), 52)
        indiana = state_for_index(state_index_for_usps("IN"))
        self.assertEqual(indiana["name"], "Indiana")
        county = county_for_fips(indiana, "18023")
        self.assertIsNotNone(county)
        self.assertEqual(county["name"], "Clinton County")

    def test_download_guide_has_pad_and_tiger_selectors(self):
        guide = (PLUGIN / "DATA_REQUIREMENTS.html").read_text(encoding="utf-8")
        county_js = (PLUGIN / "county_catalog.js").read_text(encoding="utf-8")
        for control_id in (
            "tiger-state",
            "tiger-county",
            "tiger-download",
            "pad-state",
            "pad-download",
            "lgrip-state",
            "lgrip-downloads",
        ):
            self.assertIn(f'id="{control_id}"', guide)
        self.assertIn('src="county_catalog.js"', guide)
        self.assertIn("${tigerBase}${geoid}_roads.zip", guide)
        self.assertIn("PADUS4_1_State_${stateCode}_GDB_KMZ.zip", guide)
        self.assertIn("LGRIP30_L3_2020_${tile}_002_202408210000", guide)
        self.assertIn('"IN":["N40W90","N30W90"]', guide)
        self.assertIn('["023","Clinton County"]', county_js)
        self.assertIn('["110","Capitol Planning Region"]', county_js)

    def test_discovery_names_cover_documented_roles(self):
        cases = {
            "county_boundary.gpkg": "aoi",
            "crop_sequence_boundaries.geojson": "crop_sequence_boundaries",
            "2025_cultivated_layer.tif": "cultivated_layer",
            "2025_10m_cdls.tif": "cdl_2025",
            "2024_10m_cdls.tif": "cdl_2024",
            "CONUS Irrigation Data Layer.tif": "irrigation",
            "common_land_units.gpkg": "clu",
            "tax_parcels.gpkg": "parcels",
            "nhd_flowline.gpkg": "hydrography",
            "building_footprints.gpkg": "buildings",
            "uswtdb_v9_0.geojson": "wind_turbines",
            "uspvdb_v4_0_20260414.shp": "solar",
            "PAD_US.gpkg": "padus",
        }
        for label, expected in cases.items():
            self.assertEqual(best_role(label)[0], expected, label)

    def test_official_ftw_geoparquet_is_supported(self):
        with tempfile.TemporaryDirectory() as folder:
            parquet = Path(folder) / "US_IN.parquet"
            parquet.touch()
            self.assertIn(parquet, list(candidate_paths(Path(folder))))
        self.assertEqual(official_ftw_state(Path("US_IN.parquet")), "IN")
        self.assertEqual(official_ftw_state(Path("us_ia.parquet")), "IA")
        self.assertIsNone(official_ftw_state(Path("other.parquet")))

    def test_cultivated_geotiff_is_discoverable(self):
        with tempfile.TemporaryDirectory() as folder:
            raster = Path(folder) / "2025_cultivated_layer.tif"
            raster.touch()
            self.assertIn(raster, list(candidate_paths(Path(folder))))

    def test_portable_geometry_repair_is_selected(self):
        source = (PLUGIN / "create_field_layer.py").read_text(encoding="utf-8")
        self.assertNotIn('"METHOD": 1', source)
        self.assertIn('"METHOD": 0', source)
        self.assertNotIn('self.MANIFEST', source)
        self.assertIn('QgsProcessingParameterFile.Folder', source)
        self.assertIn('SCRIPT_VERSION = "1.0.0"', source)
        self.assertIn('"Road exclusion distance (feet)"', source)
        self.assertIn('"Flowline exclusion distance (feet)"', source)
        self.assertIn('"Building exclusion distance (feet)"', source)
        self.assertIn('"Wind turbine base exclusion diameter (feet)"', source)
        self.assertIn("ftw_extent_strategy", source)
        self.assertIn('"native:extractbyextent"', source)
        self.assertIn('"native:pointonsurface"', source)
        self.assertIn('"native:extractbylocation"', source)
        self.assertIn('"native:simplifygeometries"', source)
        self.assertIn('"native:zonalhistogram"', source)
        self.assertNotIn('"agricultural_units_masked"', source)
        self.assertNotIn("QgsProcessingParameterBoolean", source)
        self.assertNotIn("parameterAsBool", source)
        self.assertNotIn("agriculture_by_parcel", source)
        self.assertIn("defaultValue=2.0", source)
        self.assertIn('"Interactive HTML review"', source)

    def test_cdl_class_names_have_portable_fallback(self):
        source = (PLUGIN / "cdl_classes.py").read_text(encoding="utf-8")
        algorithm = (PLUGIN / "create_field_layer.py").read_text(encoding="utf-8")
        self.assertIn('1: "Corn"', source)
        self.assertIn('5: "Soybeans"', source)
        self.assertIn('24: "Winter Wheat"', source)
        self.assertIn("CDL_CLASS_NAMES", algorithm)
        self.assertIn("value == NULL", algorithm)

    def test_html_review_uses_local_boundary_data_and_swipe_comparison(self):
        source = (PLUGIN / "create_field_layer.py").read_text(encoding="utf-8")
        self.assertIn('output_folder / "field_boundary_review.html"', source)
        self.assertIn('output_folder / "field_boundary_review_data"', source)
        self.assertIn('"native:simplifygeometries"', source)
        self.assertIn('"EPSG:4326"', source)
        self.assertIn('id="swipe"', source)
        self.assertIn('id="left-layer"', source)
        self.assertIn('id="right-layer"', source)
        self.assertIn('value="clu"', source)
        self.assertIn('value="ftw"', source)
        self.assertIn('value="cultivated"', source)
        self.assertIn('data_folder / "cultivated.png"', source)
        self.assertIn("image-rendering: pixelated", source)
        self.assertIn("_remove_output_overlaps", source)
        self.assertIn('type="checkbox" name="reference-overlay"', source)
        self.assertNotIn('type="radio" name="reference-overlay"', source)
        self.assertIn('value="hydrography"', source)
        self.assertIn('value="roads"', source)
        self.assertIn("color: '#000000'", source)
        self.assertIn('value="wind_turbines"', source)
        self.assertIn('value="turbine_driveways"', source)
        self.assertIn('value="solar"', source)
        self.assertIn('"solar_pct"', source)
        self.assertIn('id="basemap-select"', source)
        self.assertIn('value="satellite"', source)
        self.assertIn('value="streets"', source)
        self.assertIn('id="panel-toggle"', source)
        self.assertIn("finalFieldsHydroCarved", source)
        self.assertIn("finalFieldsNoHydro", source)
        self.assertIn('value="parcels"', source)
        self.assertIn('value="cdl2025"', source)
        self.assertIn('value="cdl2024"', source)
        self.assertIn('value="irrigation"', source)
        self.assertIn('"cdl25_crop1"', source)
        self.assertIn('"cdl24_crop1"', source)
        self.assertIn('"irr_pct"', source)
        self.assertIn("replaceReviewLayer", source)
        self.assertIn("World_Imagery/MapServer/tile", source)
        self.assertIn("Reference/World_Boundaries_and_Places", source)

    def test_download_guide_documents_cdl_and_irrigation_inputs(self):
        guide = (PLUGIN / "DATA_REQUIREMENTS.html").read_text(encoding="utf-8")
        for expected in (
            "2025_10m_cdls.zip",
            "2024_10m_cdls.zip",
            "2025_10m_cdls.tif",
            "2024_10m_cdls.tif",
            "CONUS Irrigation Data Layer.tif",
            "irr_pct",
            "uswtdbGeoJSON.zip",
            "60-foot-diameter",
        ):
            self.assertIn(expected, guide)


if __name__ == "__main__":
    unittest.main()


