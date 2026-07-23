# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless integration test intended to run inside each supported QGIS build."""

from __future__ import annotations

import os
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

from osgeo import gdal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qgis.core import QgsApplication, QgsGeometry, Qgis, QgsVectorLayer


def main() -> None:
    # The smoke test verifies deterministic local processing; live Overpass
    # coverage is validated separately against Benton County.
    os.environ["FIELD_BOUNDARY_TOOLS_DISABLE_OSM_DOWNLOAD"] = "1"
    prefix = os.environ.get("QGIS_PREFIX_PATH", "/usr")
    QgsApplication.setPrefixPath(prefix, True)
    app = QgsApplication([], False)
    app.initQgis()
    provider = None
    temporary_root = None
    smoke_passed = False
    try:
        plugin_candidates = (
            Path(prefix) / "python" / "plugins",  # OSGeo4W / Windows
            Path(prefix) / "share" / "qgis" / "python" / "plugins",  # Linux
        )
        for qgis_plugins in plugin_candidates:
            if qgis_plugins.is_dir() and str(qgis_plugins) not in sys.path:
                sys.path.insert(0, str(qgis_plugins))
        from processing.core.Processing import Processing

        Processing.initialize()
        from field_boundary_tools.provider import FieldBoundaryToolsProvider

        provider = FieldBoundaryToolsProvider()
        registry = QgsApplication.processingRegistry()
        if not registry.addProvider(provider):
            raise AssertionError("Could not register Field Boundary Tools provider")

        algorithm_id = "field_boundary_tools:create_county_field_layer"
        algorithm = registry.algorithmById(algorithm_id)
        if algorithm is None:
            raise AssertionError(f"Algorithm was not registered: {algorithm_id}")

        import processing

        fixture = ROOT / "tests" / "fixtures" / "pilot_minimal"
        from field_boundary_tools.location_catalog import state_index_for_usps

        temporary_root = Path(tempfile.mkdtemp(prefix="field_boundary_smoke_"))
        source_folder = temporary_root / "source_data"
        shutil.copytree(fixture, source_folder)
        csb_fixture = QgsVectorLayer(
            str(source_folder / "prepared" / "crop_sequence_boundaries.geojson"),
            "csb_fixture",
            "ogr",
        )
        if not csb_fixture.isValid():
            raise AssertionError("Could not open CSB fixture for raster setup")
        extent = csb_fixture.extent()
        turbine_point = next(csb_fixture.getFeatures()).geometry().pointOnSurface().asPoint()
        turbine_fixture = {
            "type": "FeatureCollection",
            "crs": {
                "type": "name",
                "properties": {"name": "urn:ogc:def:crs:EPSG::5070"},
            },
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "case_id": 1,
                        "t_state": "IN",
                        "xlong": -86.5,
                        "ylat": 40.3,
                    },
                    "geometry": {
                        "type": "Point",
                        "coordinates": [turbine_point.x(), turbine_point.y()],
                    },
                }
            ],
        }
        (source_folder / "uswtdb.geojson").write_text(
            json.dumps(turbine_fixture), encoding="utf-8"
        )
        solar_fixture = {
            "type": "FeatureCollection",
            "crs": turbine_fixture["crs"],
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "case_id": 1,
                        "p_state": "IN",
                        "p_area": 1256,
                        "p_name": "Smoke Test Solar",
                    },
                    "geometry": json.loads(
                        QgsGeometry.fromPointXY(turbine_point).buffer(20.0, 8).asJson()
                    ),
                }
            ],
        }
        (source_folder / "uspvdb.geojson").write_text(
            json.dumps(solar_fixture), encoding="utf-8"
        )
        pixel_size = 30.0
        raster_width = max(1, math.ceil(extent.width() / pixel_size))
        raster_height = max(1, math.ceil(extent.height() / pixel_size))
        cultivated_path = source_folder / "2025_cultivated_layer.tif"
        cultivated_dataset = gdal.GetDriverByName("GTiff").Create(
            str(cultivated_path),
            raster_width,
            raster_height,
            1,
            gdal.GDT_Byte,
            options=["COMPRESS=LZW", "TILED=YES"],
        )
        cultivated_dataset.SetGeoTransform(
            (extent.xMinimum(), pixel_size, 0.0, extent.yMaximum(), 0.0, -pixel_size)
        )
        cultivated_dataset.SetProjection(csb_fixture.crs().toWkt())
        cultivated_band = cultivated_dataset.GetRasterBand(1)
        cultivated_band.Fill(2)
        cultivated_band.SetNoDataValue(0)
        cultivated_band.FlushCache()
        cultivated_dataset = None
        for raster_name, crop_name in (
            ("2025_10m_cdls.tif", "Corn"),
            ("2024_10m_cdls.tif", "Soybeans"),
        ):
            cdl_dataset = gdal.GetDriverByName("GTiff").Create(
                str(source_folder / raster_name),
                raster_width,
                raster_height,
                1,
                gdal.GDT_Byte,
                options=["COMPRESS=LZW", "TILED=YES"],
            )
            cdl_dataset.SetGeoTransform(
                (extent.xMinimum(), pixel_size, 0.0, extent.yMaximum(), 0.0, -pixel_size)
            )
            cdl_dataset.SetProjection(csb_fixture.crs().toWkt())
            cdl_band = cdl_dataset.GetRasterBand(1)
            cdl_code = 1 if crop_name == "Corn" else 5
            cdl_band.Fill(cdl_code)
            # The 2025 fixture intentionally omits the RAT. Official CDL
            # downloads can keep it in an external .aux sidecar which users
            # may not copy with the GeoTIFF; the built-in code table must work.
            if raster_name.startswith("2024"):
                rat = gdal.RasterAttributeTable()
                rat.CreateColumn("Class_Names", gdal.GFT_String, gdal.GFU_Name)
                rat.SetRowCount(256)
                rat.SetValueAsString(cdl_code, 0, crop_name)
                cdl_band.SetDefaultRAT(rat)
            cdl_band.FlushCache()
            cdl_dataset = None
        irrigation_dataset = gdal.GetDriverByName("GTiff").Create(
            str(source_folder / "LGRIP30_L3_2020_N40W90_002_202408210000.tif"),
            raster_width,
            raster_height,
            1,
            gdal.GDT_Byte,
            options=["COMPRESS=LZW", "TILED=YES"],
        )
        irrigation_dataset.SetGeoTransform(
            (extent.xMinimum(), pixel_size, 0.0, extent.yMaximum(), 0.0, -pixel_size)
        )
        irrigation_dataset.SetProjection(csb_fixture.crs().toWkt())
        irrigation_dataset.GetRasterBand(1).Fill(2)
        irrigation_dataset = None
        del csb_fixture
        parquet_path = source_folder / "US_IN.parquet"
        parquet_supported = gdal.GetDriverByName("Parquet") is not None
        if parquet_supported:
            processing.run(
                "native:savefeatures",
                {
                    "INPUT": str(
                        source_folder
                        / "prepared"
                        / "crop_sequence_boundaries.geojson"
                    ),
                    "OUTPUT": str(parquet_path),
                },
            )
            parquet_layer = QgsVectorLayer(str(parquet_path), "ftw_smoke", "ogr")
            if not parquet_layer.isValid():
                raise AssertionError(
                    f"QGIS {Qgis.QGIS_VERSION} could not create/read GeoParquet"
                )
            del parquet_layer
        else:
            parquet_path.write_bytes(b"Parquet driver fallback fixture")
            try:
                processing.run(
                    algorithm_id,
                    {
                        "STATE": state_index_for_usps("IN"),
                        "COUNTY": "18023",
                        "DATA_FOLDER": str(source_folder),
                    },
                )
            except Exception as error:
                if "GDAL Parquet driver" not in str(error):
                    raise AssertionError(
                        f"Unexpected Parquet fallback error: {error}"
                    ) from error
            else:
                raise AssertionError("Missing Parquet driver did not produce a clear error")
            parquet_path.unlink()
        result = processing.run(
            algorithm_id,
            {
                "STATE": state_index_for_usps("IN"),
                "COUNTY": "18023",
                "DATA_FOLDER": str(source_folder),
                "MIN_CULTIVATED_PERCENT": 50.0,
                "ROAD_BUFFER": 30.0,
                "STREAM_BUFFER": 20.0,
                "BUILDING_BUFFER": 50.0,
                "TURBINE_DIAMETER": 60.0,
                "MINIMUM_AREA_ACRES": 2.0,
            },
        )
        layer = QgsVectorLayer(str(result["OUTPUT"]), "smoke_output", "ogr")
        no_hydro_layer = QgsVectorLayer(
            str(result["OUTPUT_NO_HYDRO"]), "smoke_output_no_hydro", "ogr"
        )
        if not layer.isValid():
            raise AssertionError("Generated output layer is invalid")
        if not no_hydro_layer.isValid():
            raise AssertionError("Output without hydrography carving is invalid")
        if layer.featureCount() != 2:
            raise AssertionError(
                f"Expected 2 carved field features; found {layer.featureCount()}"
            )
        names = set(layer.fields().names())
        expected_fields = {
            "ag_source",
            "cult_pct",
            "field_id",
            "county_fips",
            "acres",
            "cdl25_crop1",
            "cdl25_code1",
            "cdl25_pct1",
            "cdl24_crop1",
            "cdl24_code1",
            "cdl24_pct1",
            "irr_pct",
            "solar_pct",
        }
        if not expected_fields.issubset(names):
            raise AssertionError(f"Missing output fields: {expected_fields - names}")
        features = list(layer.getFeatures())
        expected_source = "FTW" if parquet_supported else "CSB"
        if {feature["ag_source"] for feature in features} != {expected_source}:
            raise AssertionError(
                f"Unexpected agricultural boundary source; expected {expected_source}"
            )
        if any(not feature.geometry().isGeosValid() for feature in features):
            raise AssertionError("Output contains an invalid geometry")
        turbine_geometry = QgsGeometry.fromPointXY(turbine_point)
        if any(feature.geometry().intersects(turbine_geometry) for feature in features):
            raise AssertionError("Wind turbine base was not carved from final fields")
        if {feature["cdl25_crop1"] for feature in features} != {"Corn"}:
            raise AssertionError("2025 CDL top crop was not attributed")
        if {feature["cdl24_crop1"] for feature in features} != {"Soybeans"}:
            raise AssertionError("2024 CDL top crop was not attributed")
        if any(abs(float(feature["irr_pct"]) - 100.0) > 0.01 for feature in features):
            raise AssertionError("Binary irrigation percentage was not attributed")
        if not any(float(feature["solar_pct"] or 0.0) > 0.0 for feature in features):
            raise AssertionError("Industrial solar percentage was not attributed")
        total_acres = sum(float(feature["acres"]) for feature in features)
        if not 489.0 <= total_acres <= 490.0:
            raise AssertionError(f"Unexpected total acreage: {total_acres}")
        inventory = json.loads(Path(result["INVENTORY"]).read_text(encoding="utf-8"))
        review_path = Path(result["REVIEW"])
        if not review_path.is_file():
            raise AssertionError("Interactive HTML review was not created")
        review_html = review_path.read_text(encoding="utf-8")
        for expected in (
            'id="swipe"',
            'id="left-layer"',
            'id="right-layer"',
            "field_boundary_review_data/csb.js",
            "field_boundary_review_data/clu.js",
            "field_boundary_review_data/ftw.js",
            "field_boundary_review_data/parcels.js",
            "field_boundary_review_data/hydrography.js",
            "field_boundary_review_data/roads.js",
            "field_boundary_review_data/wind_turbines.js",
            "field_boundary_review_data/turbine_driveways.js",
            "field_boundary_review_data/solar.js",
            "field_boundary_review_data/final_fields_hydro_carved.js",
            "field_boundary_review_data/final_fields_no_hydro.js",
            "field_boundary_review_data/cultivated.png",
            'value="cdl2025"',
            'value="cdl2024"',
            'value="irrigation"',
            'value="cultivated"',
            'type="checkbox" name="reference-overlay"',
            'value="hydrography"',
            'value="roads"',
            'value="wind_turbines"',
            'value="turbine_driveways"',
            'value="solar"',
            'id="basemap-select"',
            'value="satellite"',
            'value="streets"',
            'id="panel-toggle"',
            "Final - Hydro Carved",
            "Final - No Hydro Carving",
            "World_Imagery/MapServer/tile",
            "Final Fields",
            "Raw CSB",
        ):
            if expected not in review_html:
                raise AssertionError(f"HTML review is missing: {expected}")
        review_data = review_path.parent / "field_boundary_review_data"
        csb_js = review_data / "csb.js"
        clu_js = review_data / "clu.js"
        ftw_js = review_data / "ftw.js"
        parcels_js = review_data / "parcels.js"
        hydrography_js = review_data / "hydrography.js"
        roads_js = review_data / "roads.js"
        wind_turbines_js = review_data / "wind_turbines.js"
        turbine_driveways_js = review_data / "turbine_driveways.js"
        solar_js = review_data / "solar.js"
        final_js = review_data / "final_fields_hydro_carved.js"
        final_no_hydro_js = review_data / "final_fields_no_hydro.js"
        cultivated_png = review_data / "cultivated.png"
        cdl_2025_png = review_data / "cdl_2025.png"
        cdl_2024_png = review_data / "cdl_2024.png"
        irrigation_png = review_data / "irrigation.png"
        if not all(
            path.is_file()
            for path in (
                csb_js,
                clu_js,
                ftw_js,
                parcels_js,
                hydrography_js,
                roads_js,
                wind_turbines_js,
                turbine_driveways_js,
                solar_js,
                final_js,
                final_no_hydro_js,
            )
        ):
            raise AssertionError("HTML review JavaScript data files are missing")
        if not cultivated_png.is_file() or cultivated_png.stat().st_size == 0:
            raise AssertionError("Cultivated Layer review PNG is missing")
        for raster_png in (cdl_2025_png, cdl_2024_png, irrigation_png):
            if not raster_png.is_file() or raster_png.stat().st_size == 0:
                raise AssertionError(f"Review raster PNG is missing: {raster_png.name}")
        if "FeatureCollection" not in csb_js.read_text(encoding="utf-8"):
            raise AssertionError("CSB review data are not valid GeoJSON JavaScript")
        if f'"ag_source":"{expected_source}"' not in final_js.read_text(encoding="utf-8"):
            raise AssertionError("Final review data omit the expected source attribute")
        final_review_text = final_js.read_text(encoding="utf-8")
        if '"cdl25_crop1":"Corn"' not in final_review_text or '"irr_pct":100.0' not in final_review_text:
            raise AssertionError("Final review data omit CDL or irrigation attributes")
        review_inventory = inventory["processing"].get("html_review", {})
        layer_counts = review_inventory.get("layer_feature_counts", {})
        if layer_counts.get("final_fields_hydro_carved") != 2:
            raise AssertionError("Inventory has the wrong HTML review feature count")
        if layer_counts.get("final_fields_no_hydro") != 2:
            raise AssertionError("Inventory has the wrong no-hydro review feature count")
        if layer_counts.get("roads") != 1 or layer_counts.get("hydrography") != 0:
            raise AssertionError("Reference overlay review counts are incorrect")
        if layer_counts.get("wind_turbines") != 1:
            raise AssertionError("Wind turbine reference overlay count is incorrect")
        if layer_counts.get("turbine_driveways") != 0:
            raise AssertionError("Offline smoke test should not create driveway candidates")
        if layer_counts.get("solar") != 1:
            raise AssertionError("Industrial solar reference overlay count is incorrect")
        if layer_counts.get("clu") != 0 or layer_counts.get("parcels") != 0:
            raise AssertionError("Unavailable optional review layers were not empty")
        if layer_counts.get("cultivated_layer") != 1:
            raise AssertionError("Cultivated Layer was not added to the HTML review")
        for raster_role in ("cdl_2025_raster", "cdl_2024_raster", "irrigation_raster"):
            if layer_counts.get(raster_role) != 1:
                raise AssertionError(f"HTML review raster count is wrong: {raster_role}")
        expected_ftw_review = 2 if parquet_supported else 0
        if layer_counts.get("ftw") != expected_ftw_review:
            raise AssertionError("Inventory has the wrong FTW review feature count")
        if not review_inventory.get("imagery_requires_internet"):
            raise AssertionError("Inventory does not disclose imagery network use")
        ftw_records = inventory["selected_roles"].get("ftw", [])
        cultivated_records = inventory["selected_roles"].get("cultivated_layer", [])
        for role in ("cdl_2025", "cdl_2024", "irrigation", "wind_turbines", "solar"):
            if role not in inventory["selected_roles"]:
                raise AssertionError(f"Raster attribution role was not discovered: {role}")
        if not cultivated_records or Path(cultivated_records[0]["path"]).name != (
            "2025_cultivated_layer.tif"
        ):
            raise AssertionError("USDA Cultivated Layer raster was not discovered")
        cultivated_processing = inventory["processing"].get("cultivated_filter", {})
        if not cultivated_processing.get("applied"):
            raise AssertionError("Inventory says the Cultivated Layer was not applied")
        if parquet_supported:
            if not ftw_records or Path(ftw_records[0]["path"]).name != "US_IN.parquet":
                raise AssertionError("Official US_IN.parquet was not discovered as FTW")
        elif ftw_records:
            raise AssertionError("FTW was unexpectedly present after fallback test cleanup")
        print(
            f"QGIS_SMOKE_OK version={Qgis.QGIS_VERSION} "
            f"features={len(features)} acres={total_acres:.3f} "
            f"parquet={'read' if parquet_supported else 'clear-fallback'}"
        )
        del inventory
        del features
        del layer
        del no_hydro_layer
        del result
        smoke_passed = True
    finally:
        if provider is not None:
            QgsApplication.processingRegistry().removeProvider(provider)
        if temporary_root is not None:
            shutil.rmtree(temporary_root, ignore_errors=True)
        # Older official QGIS containers can segfault during interpreter/QGIS
        # teardown after every functional assertion has passed. CI uses an
        # explicit process exit only after the success sentinel was emitted;
        # local runs and failures still perform normal QGIS shutdown.
        if smoke_passed and os.environ.get("FIELD_BOUNDARY_CI_HARD_EXIT") == "1":
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0)
        app.exitQgis()


if __name__ == "__main__":
    main()
