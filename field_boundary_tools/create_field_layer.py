# SPDX-License-Identifier: GPL-3.0-or-later
"""QGIS Processing algorithm for creating a county field-boundary layer.

The user selects a state, county, and local source-data folder. The algorithm
 discovers recognizable vector and raster layers in that folder, runs the consensus-and-carve
workflow, and writes all generated artifacts to a timestamped job folder.
"""

from __future__ import annotations

import html
import hashlib
import heapq
import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import processing
from osgeo import gdal
from .cdl_classes import CDL_CLASS_NAMES
from .compat import filter_supported_parameters
from .data_discovery import (
    SUPPORTED_RASTER_SUFFIXES,
    best_role,
    candidate_paths,
    normalized_label,
    official_ftw_state,
)
from .location_catalog import (
    county_for_fips,
    safe_name,
    state_for_index,
    state_index_for_usps,
    state_labels,
    states,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant
from qgis.core import (
    NULL,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsExpression,
    QgsFeature,
    QgsFeatureRequest,
    QgsGeometry,
    QgsField,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputFile,
    QgsProcessingOutputFolder,
    QgsProcessingOutputVectorLayer,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterNumber,
    QgsProcessingParameterString,
    QgsProcessingUtils,
    QgsProviderRegistry,
    QgsRasterLayer,
    QgsSpatialIndex,
    QgsVectorLayer,
    QgsWkbTypes,
    Qgis,
)


SCRIPT_VERSION = "1.0.0"
CACHE_FORMAT_VERSION = 1
DISCOVERY_CACHE_FORMAT = 5
MINIMUM_QGIS_VERSION_INT = 32800
MINIMUM_QGIS_VERSION = "3.28"
WORKING_CRS = QgsCoordinateReferenceSystem("EPSG:5070")
SQUARE_METERS_PER_ACRE = 4046.8564224
METERS_PER_FOOT = 0.3048
REQUIRED_ALGORITHMS = (
    "native:buffer",
    "native:clip",
    "native:difference",
    "native:deletecolumn",
    "native:dissolve",
    "native:extractbyextent",
    "native:extractbyexpression",
    "native:extractbylocation",
    "native:fieldcalculator",
    "native:fixgeometries",
    "native:intersection",
    "native:mergevectorlayers",
    "native:multiparttosingleparts",
    "native:pointonsurface",
    "native:reprojectlayer",
    "native:savefeatures",
    "native:simplifygeometries",
    "native:zonalhistogram",
)
POLYGON_ROLES = {
    "aoi",
    "crop_sequence_boundaries",
    "ftw",
    "clu",
    "parcels",
    "buildings",
    "padus",
    "solar",
}
ROLE_LABELS = {
    "aoi": "county boundary / AOI",
    "crop_sequence_boundaries": "Crop Sequence Boundaries",
    "cultivated_layer": "USDA Cultivated Layer raster",
    "cdl_2025": "2025 USDA Cropland Data Layer raster",
    "cdl_2024": "2024 USDA Cropland Data Layer raster",
    "irrigation": "CONUS irrigation raster",
    "ftw": "Fields of the World",
    "clu": "Common Land Units",
    "parcels": "parcels",
    "roads": "roads",
    "hydrography": "NHD flowlines / hydrography",
    "buildings": "building footprints",
    "wind_turbines": "USWTDB wind turbines",
    "solar": "USPVDB industrial solar facilities",
    "padus": "PAD-US lands",
}

RASTER_ROLES = {"cultivated_layer", "cdl_2025", "cdl_2024", "irrigation"}

# CDL values which describe background or non-crop land cover. All remaining
# named CDL classes, including double-crop classes, are eligible for the top-3
# crop ranking. Fallow/idle cropland (61) is intentionally excluded.
NON_CROP_CDL_CODES = {
    0, 61, 63, 64, 65, 81, 82, 83, 87, 88, 111, 112, 121, 122, 123,
    124, 131, 141, 142, 143, 152, 176, 190, 195,
}


class CreateCountyFieldLayerAlgorithm(QgsProcessingAlgorithm):
    """Build a cleaned field layer using discovered local datasets."""

    STATE = "STATE"
    COUNTY = "COUNTY"
    DATA_FOLDER = "DATA_FOLDER"
    MIN_CULTIVATED_PERCENT = "MIN_CULTIVATED_PERCENT"
    ROAD_BUFFER = "ROAD_BUFFER"
    STREAM_BUFFER = "STREAM_BUFFER"
    BUILDING_BUFFER = "BUILDING_BUFFER"
    TURBINE_DIAMETER = "TURBINE_DIAMETER"
    TURBINE_DRIVEWAY_WIDTH = "TURBINE_DRIVEWAY_WIDTH"
    MINIMUM_AREA_ACRES = "MINIMUM_AREA_ACRES"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT = "OUTPUT"
    OUTPUT_NO_HYDRO = "OUTPUT_NO_HYDRO"
    INVENTORY = "INVENTORY"
    SUMMARY = "SUMMARY"
    REVIEW = "REVIEW"

    def tr(self, text: str) -> str:
        return QCoreApplication.translate("CreateCountyFieldLayerAlgorithm", text)

    def createInstance(self):
        return CreateCountyFieldLayerAlgorithm()

    def name(self) -> str:
        return "create_county_field_layer"

    def displayName(self) -> str:
        return self.tr(f"Create county field layer - v{SCRIPT_VERSION}")

    def group(self) -> str:
        return self.tr("Field Boundaries")

    def groupId(self) -> str:
        return "field_boundaries"

    def shortHelpString(self) -> str:
        requirements_uri = Path(__file__).with_name("DATA_REQUIREMENTS.html").as_uri()
        return self.tr(
            "<h3>Data needed</h3>"
            "<p><b>Required:</b> a county boundary/AOI polygon and USDA Crop "
            "Sequence Boundaries.</p>"
            "<p><b>Recommended:</b> the USDA Cultivated Layer raster. Class 2 "
            "filters out predominantly non-cultivated polygons and supports CSB "
            "gap recovery without tracing 30-meter raster pixels.</p>"
            "<p><b>Optional:</b> 2024 and 2025 CDL rasters, the CONUS irrigation "
            "raster, Fields of the World, CLU, parcels, roads, NHD flowlines, "
            "buildings, USWTDB wind turbines, USPVDB industrial solar, and PAD-US. Missing optional "
            "layers are skipped.</p>"
            "<p>When turbines and TIGER roads are present, the tool downloads and "
            "caches OpenStreetMap service/track geometry for the county, traces only "
            "routes that connect a turbine to the TIGER network, writes the candidates "
            "to a separate GeoPackage, and carves the high-confidence routes.</p>"
            "<p>When present, each final polygon receives its top three named crop "
            "classes and percentages for both CDL years plus the percentage of "
            "binary irrigation pixels equal to 1.</p>"
            "<p>When USPVDB array-boundary polygons are present, every final field "
            "receives <code>solar_pct</code>, the percent of its area covered by "
            "industrial solar. Solar remains a review/attribute layer and is not "
            "automatically carved from the boundary.</p>"
            "<p>Official state FTW GeoParquet files such as <code>US_IN.parquet</code> "
            "are read directly; conversion to GeoPackage is not required.</p>"
            "<p>The selected folder and its subfolders are scanned automatically. "
            "Use recognizable file or layer names.</p>"
            "<p>Crop Sequence Boundaries provide required agricultural evidence. "
            "CLU polygons are retained intact when supported by CSB and the "
            "cultivated threshold. Lower-priority FTW is trimmed only where it "
            "overlaps accepted CLU coverage.</p>"
            "<p>Every recognized optional dataset is used automatically. Parcel "
            "lines remain available for HTML comparison but do not split fields, "
            "because ownership boundaries do not necessarily separate managed "
            "fields.</p>"
            "<p>County subsets are cached in <code>.field_boundary_cache</code> by "
            "default, making repeat runs much faster. The cache automatically changes "
            "when a source file changes.</p>"
            "<p>Each run also creates an interactive HTML swipe review. Either "
            "side can display hydrography-carved fields, fields without "
            "hydrography carving, the Cultivated Layer, CLU, FTW, Raw CSB, or "
            "Parcels, 2025 CDL, 2024 CDL, or irrigation. Independent checkboxes "
            "overlay NHD hydrography, TIGER roads, wind turbines, industrial solar, and turbine driveways. The "
            "basemap can switch between Esri Hybrid, Satellite, and Streets; "
            "unavailable optional layers are disabled. The "
            "boundary data stay in the run folder; internet access is required for "
            "Leaflet and the imagery basemap.</p>"
            f'<p><a href="{html.escape(requirements_uri)}">Open detailed data '
            "requirements and naming guidance</a></p>"
            "<p>A timestamped state/county folder containing both field GeoPackages, "
            "the input inventory, and run summary is created inside the selected data "
            "folder. Source data is never modified.</p>"
        )

    def initAlgorithm(self, config=None) -> None:
        labels = state_labels()
        try:
            default_state = state_index_for_usps("IN")
        except ValueError:
            default_state = 0
        self.addParameter(
            QgsProcessingParameterEnum(
                self.STATE,
                self.tr("State"),
                options=labels,
                defaultValue=default_state,
            )
        )
        county = QgsProcessingParameterString(
            self.COUNTY,
            self.tr("County"),
            defaultValue="18023",
        )
        county.setMetadata(
            {
                "widget_wrapper": {
                    "class": "field_boundary_tools.location_widgets.CountyWidgetWrapper"
                }
            }
        )
        self.addParameter(county)
        self.addParameter(
            QgsProcessingParameterFile(
                self.DATA_FOLDER,
                self.tr("Folder containing county source data"),
                behavior=QgsProcessingParameterFile.Folder,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_CULTIVATED_PERCENT,
                self.tr("Minimum cultivated coverage of a retained polygon (percent)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=50.0,
                minValue=0.0,
                maxValue=100.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.ROAD_BUFFER,
                self.tr("Road exclusion distance (feet)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=30.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.STREAM_BUFFER,
                self.tr("Flowline exclusion distance (feet)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=20.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.BUILDING_BUFFER,
                self.tr("Building exclusion distance (feet)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=50.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.TURBINE_DIAMETER,
                self.tr("Wind turbine base exclusion diameter (feet)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=60.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.TURBINE_DRIVEWAY_WIDTH,
                self.tr("Wind turbine driveway carve width (feet)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=24.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MINIMUM_AREA_ACRES,
                self.tr("Minimum retained field area (acres)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=2.0,
                minValue=0.0,
            )
        )
        self.addOutput(QgsProcessingOutputFolder(self.OUTPUT_FOLDER, self.tr("Run folder")))
        self.addOutput(
            QgsProcessingOutputVectorLayer(
                self.OUTPUT, self.tr("Field layer - hydrography carved")
            )
        )
        self.addOutput(
            QgsProcessingOutputVectorLayer(
                self.OUTPUT_NO_HYDRO,
                self.tr("Field layer - hydrography not carved"),
            )
        )
        self.addOutput(QgsProcessingOutputFile(self.INVENTORY, self.tr("Input inventory")))
        self.addOutput(QgsProcessingOutputFile(self.SUMMARY, self.tr("Run summary")))
        self.addOutput(
            QgsProcessingOutputFile(self.REVIEW, self.tr("Interactive HTML review"))
        )

    @staticmethod
    def _run(algorithm_id, parameters, context, feedback):
        if feedback.isCanceled():
            raise QgsProcessingException("Canceled by user")
        algorithm = QgsApplication.processingRegistry().algorithmById(algorithm_id)
        if algorithm is None:
            raise QgsProcessingException(
                f"Required Processing algorithm is unavailable: {algorithm_id}"
            )
        supported_names = [
            definition.name() for definition in algorithm.parameterDefinitions()
        ]
        compatible_parameters, omitted = filter_supported_parameters(
            parameters, supported_names
        )
        if omitted:
            feedback.pushInfo(
                f"{algorithm_id}: omitted parameters unsupported by this QGIS "
                f"version: {', '.join(omitted)}"
            )
        return processing.run(
            algorithm_id,
            compatible_parameters,
            context=context,
            feedback=feedback,
            is_child_algorithm=True,
        )["OUTPUT"]

    @staticmethod
    def _layer_from_record(record: Dict[str, Any]) -> QgsVectorLayer:
        layer = QgsVectorLayer(
            record["uri"], record["layer_name"], record.get("provider", "ogr")
        )
        if not layer.isValid():
            raise QgsProcessingException(
                f"Could not open {record['layer_name']}: {record['path']}"
            )
        # GeoParquet defaults to OGC:CRS84 coordinates when its optional CRS
        # member is omitted. Current state FTW files can also contain a stale
        # dataset-level bbox even though their feature coordinates are correct.
        if (
            record.get("role") == "ftw"
            and official_ftw_state(Path(record["path"])) is not None
            and not layer.crs().isValid()
        ):
            layer.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
        return layer

    @staticmethod
    def _raster_from_record(record: Dict[str, Any]) -> QgsRasterLayer:
        layer = QgsRasterLayer(record["path"], record["layer_name"], "gdal")
        if not layer.isValid():
            raise QgsProcessingException(
                f"Could not open {record['layer_name']}: {record['path']}"
            )
        # The locally-created CONUS irrigation composite has the EPSG:5070
        # parameters in its GeoTIFF keys, but some GDAL/QGIS builds expose them
        # as an unauthorised engineering CRS. Assigning the matching official
        # CRS on the layer prevents it from being drawn or sampled in Canada.
        if (
            record.get("role") == "irrigation"
            and Path(record["path"]).name.lower() == "conus irrigation data layer.tif"
            and layer.crs().authid() != "EPSG:5070"
        ):
            layer.setCrs(WORKING_CRS)
        return layer

    @staticmethod
    def _path_stats(path: Path) -> List[Tuple[str, int, int]]:
        if path.is_dir():
            files = sorted(
                item
                for item in path.rglob("*")
                if item.is_file() and not item.name.lower().endswith(".lock")
            )
        elif path.suffix.lower() == ".shp":
            files = sorted(
                item for item in path.parent.glob(f"{path.stem}.*") if item.is_file()
            )
        else:
            files = [path]
        stats: List[Tuple[str, int, int]] = []
        for item in files:
            try:
                stat = item.stat()
            except OSError:
                continue
            stats.append((str(item.resolve()), stat.st_size, stat.st_mtime_ns))
        return stats

    @staticmethod
    def _schema_role(layer: QgsVectorLayer) -> Optional[Tuple[str, int]]:
        """Recognize important sources whose downloaded filename is generic."""

        fields = {field.name().lower() for field in layer.fields()}
        # Microsoft state building-footprint downloads are commonly extracted as
        # ``Indiana.geojson`` (or another state name), with no "building" token.
        if {"release", "capture_dates_range"}.issubset(fields):
            return "buildings", 105
        if {"case_id", "t_state", "xlong", "ylat"}.issubset(fields):
            return "wind_turbines", 130
        if {"case_id", "p_state", "p_area", "p_name"}.issubset(fields):
            return "solar", 140
        return None

    def _discover_inputs(
        self,
        folder: Path,
        state: Dict[str, Any],
        county: Dict[str, str],
        feedback,
        use_cache: bool,
    ) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
        grouped: Dict[str, List[Dict[str, Any]]] = {
            role: [] for role in ROLE_LABELS
        }
        all_records: List[Dict[str, Any]] = []
        provider_registry = QgsProviderRegistry.instance()
        location_terms = normalized_label(
            state["name"], state["usps"], county["name"], county["fips"]
        ).split()
        paths = sorted(candidate_paths(folder), key=lambda item: str(item).lower())
        signature_payload = [
            {"path": str(path.resolve()), "files": self._path_stats(path)}
            for path in paths
        ]
        discovery_signature = hashlib.sha256(
            json.dumps(signature_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        discovery_cache_folder = folder / ".field_boundary_cache"
        discovery_cache_path = discovery_cache_folder / (
            f"discovery_{state['usps']}_{county['fips']}.json"
        )
        if use_cache and discovery_cache_path.is_file():
            try:
                cached_discovery = json.loads(
                    discovery_cache_path.read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                cached_discovery = {}
            if (
                cached_discovery.get("format") == DISCOVERY_CACHE_FORMAT
                and cached_discovery.get("signature") == discovery_signature
            ):
                cached_records = cached_discovery.get("records", [])
                if all(record.get("role") in grouped for record in cached_records):
                    all_records = cached_records
                    for record in all_records:
                        grouped[record["role"]].append(record)
                    feedback.pushInfo(
                        f"Input discovery cache hit: {discovery_cache_path}"
                    )
                    for role, records in grouped.items():
                        records.sort(
                            key=lambda item: (
                                -item["score"],
                                item["path"],
                                item["layer_name"],
                            )
                        )
                        if records:
                            selected = records if role == "roads" else records[:1]
                            for record in selected:
                                feedback.pushInfo(
                                    f"Detected {ROLE_LABELS[role]}: "
                                    f"{record['layer_name']} ({record['path']})"
                                )
                        else:
                            feedback.pushInfo(
                                f"No {ROLE_LABELS[role]} dataset detected"
                            )
                    return grouped, all_records

        for path in paths:
            if feedback.isCanceled():
                raise QgsProcessingException("Canceled by user")

            if path.suffix.lower() in SUPPORTED_RASTER_SUFFIXES:
                match = best_role(
                    normalized_label(path.name, path.stem, str(path.parent))
                )
                if match is None or match[0] not in RASTER_ROLES:
                    continue
                raster = QgsRasterLayer(str(path), path.stem, "gdal")
                if not raster.isValid() or raster.bandCount() < 1:
                    feedback.pushWarning(
                        f"Ignoring unreadable raster: {path}"
                    )
                    continue
                role, score = match
                record = {
                    "role": role,
                    "score": score,
                    "path": str(path.resolve()),
                    "layer_name": path.stem,
                    "uri": str(path.resolve()),
                    "provider": "gdal",
                    "feature_count": -1,
                    "geometry_type": "Raster",
                    "band_count": raster.bandCount(),
                    "width": raster.width(),
                    "height": raster.height(),
                    "crs": raster.crs().authid(),
                }
                grouped[role].append(record)
                all_records.append(record)
                continue

            ftw_state = official_ftw_state(path)
            if ftw_state is not None and ftw_state != state["usps"]:
                feedback.pushInfo(
                    f"Ignoring FTW GeoParquet for {ftw_state} while processing "
                    f"{state['usps']}: {path}"
                )
                continue
            multi_layer_source = path.suffix.lower() in {
                ".gdb",
                ".gpkg",
                ".kml",
                ".sqlite",
            }
            if multi_layer_source:
                try:
                    details = provider_registry.querySublayers(str(path))
                except (AttributeError, RuntimeError):
                    details = []
            else:
                details = []
            if details:
                candidates = [
                    (detail.uri(), detail.name(), detail.providerKey())
                    for detail in details
                ]
            else:
                candidates = [(str(path), path.stem, "ogr")]

            for uri, layer_name, provider in candidates:
                classification_label = normalized_label(path.name, layer_name)
                location_label = normalized_label(
                    path.name, layer_name, str(path.parent)
                )
                match = (
                    ("ftw", 125)
                    if ftw_state == state["usps"]
                    else best_role(classification_label)
                )
                if match is None and path.suffix.lower() not in {".geojson", ".json"}:
                    continue
                layer = QgsVectorLayer(uri, layer_name, provider or "ogr")
                if not layer.isValid():
                    if match and match[0] == "ftw" and path.suffix.lower() == ".parquet":
                        raise QgsProcessingException(
                            f"Could not open FTW GeoParquet file: {path}. Confirm the "
                            "download is complete and this QGIS installation includes "
                            "the GDAL Parquet driver. Otherwise convert the file to "
                            "GeoPackage."
                        )
                    continue
                if match is None and path.suffix.lower() in {".geojson", ".json"}:
                    match = self._schema_role(layer)
                if match is None:
                    continue
                role, score = match
                if role in {"buildings", "parcels"}:
                    named_states = [
                        record_state
                        for record_state in states()
                        if normalized_label(record_state["name"])
                        in classification_label
                    ]
                    if named_states and all(
                        record_state["usps"] != state["usps"]
                        for record_state in named_states
                    ):
                        feedback.pushInfo(
                            f"Ignoring state-specific {ROLE_LABELS[role]} for "
                            f"{', '.join(item['name'] for item in named_states)} "
                            f"while processing {state['name']}: {path}"
                        )
                        continue
                if layer.geometryType() == QgsWkbTypes.NullGeometry:
                    continue
                if role in POLYGON_ROLES and layer.geometryType() != QgsWkbTypes.PolygonGeometry:
                    continue
                if role == "padus":
                    # The Fee feature class is the intended ownership exclusion.
                    # Combined/designation/easement layers are broader and can remove
                    # privately farmed land, so never let alphabetical order select them.
                    if (
                        "padus4 1fee" in classification_label
                        or "padus fee" in classification_label
                    ):
                        score += 60
                    elif any(
                        term in classification_label
                        for term in (
                            "comb dod",
                            "combined",
                            "designation",
                            "easement",
                            "marine",
                            "proclamation",
                        )
                    ):
                        score -= 30
                score += sum(
                    2 for term in location_terms if term and term in location_label
                )
                try:
                    large_sequential_source = (
                        path.suffix.lower() in {".geojson", ".json"}
                        and path.stat().st_size >= 100 * 1024 * 1024
                    )
                except OSError:
                    large_sequential_source = False
                record = {
                    "role": role,
                    "score": score,
                    "path": str(path.resolve()),
                    "layer_name": layer_name,
                    "uri": uri,
                    "provider": provider or "ogr",
                    "feature_count": (
                        -1 if large_sequential_source else layer.featureCount()
                    ),
                    "geometry_type": QgsWkbTypes.displayString(layer.wkbType()),
                }
                grouped[role].append(record)
                all_records.append(record)

        for role, records in grouped.items():
            records.sort(
                key=lambda item: (-item["score"], item["path"], item["layer_name"])
            )
            if records:
                selected = records if role == "roads" else records[:1]
                for record in selected:
                    feedback.pushInfo(
                        f"Detected {ROLE_LABELS[role]}: {record['layer_name']} "
                        f"({record['path']})"
                    )
            else:
                feedback.pushInfo(f"No {ROLE_LABELS[role]} dataset detected")
        if use_cache:
            discovery_cache_folder.mkdir(parents=True, exist_ok=True)
            discovery_cache_path.write_text(
                json.dumps(
                    {
                        "format": DISCOVERY_CACHE_FORMAT,
                        "signature": discovery_signature,
                        "state": state["usps"],
                        "county_fips": county["fips"],
                        "records": all_records,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        return grouped, all_records

    def _prepare_aoi(
        self,
        record: Dict[str, Any],
        state: Dict[str, Any],
        county: Dict[str, str],
        context,
        feedback,
    ):
        source = self._layer_from_record(record)
        fields = {field.name().lower(): field.name() for field in source.fields()}
        county_fips = county["fips"]
        expression = None

        for candidate in ("geoid", "geoid20", "geoid10", "fips", "county_fips"):
            if candidate in fields:
                column = QgsExpression.quotedColumnRef(fields[candidate])
                expression = (
                    f"right('00000' || regexp_replace(to_string({column}), "
                    f"'[^0-9]', ''), 5) = '{county_fips}'"
                )
                break
        if expression is None and "statefp" in fields and "countyfp" in fields:
            state_column = QgsExpression.quotedColumnRef(fields["statefp"])
            county_column = QgsExpression.quotedColumnRef(fields["countyfp"])
            expression = (
                f"right('00' || to_string({state_column}), 2) || "
                f"right('000' || to_string({county_column}), 3) = '{county_fips}'"
            )
        if expression is None:
            for candidate in ("namelsad", "name", "county_name"):
                if candidate in fields:
                    column = QgsExpression.quotedColumnRef(fields[candidate])
                    name = county["name"].replace("'", "''").lower()
                    expression = f"lower(trim(to_string({column}))) = '{name}'"
                    break

        selected: Any = source
        if expression is not None:
            selected = self._run(
                "native:extractbyexpression",
                {
                    "INPUT": source,
                    "EXPRESSION": expression,
                    "FAIL_OUTPUT": QgsProcessing.TEMPORARY_OUTPUT,
                    "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT,
                },
                context,
                feedback,
            )
            selected_layer = (
                selected
                if hasattr(selected, "featureCount")
                else QgsProcessingUtils.mapLayerFromString(selected, context)
            )
            if selected_layer is None or selected_layer.featureCount() == 0:
                raise QgsProcessingException(
                    f"The detected county boundary layer contains no feature for "
                    f"{county['name']}, {state['name']} ({county_fips})."
                )
        elif source.featureCount() != 1:
            raise QgsProcessingException(
                "The detected county boundary layer has multiple features but no "
                "recognized FIPS or county-name field. See DATA_REQUIREMENTS.html."
            )
        else:
            feedback.pushInfo(
                "County boundary has one feature; using it as the selected county AOI"
            )

        fixed = self._run(
            "native:fixgeometries",
            {"INPUT": selected, "METHOD": 0, "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT},
            context,
            feedback,
        )
        return self._run(
            "native:reprojectlayer",
            {
                "INPUT": fixed,
                "TARGET_CRS": WORKING_CRS,
                "CONVERT_CURVED_GEOMETRIES": False,
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT,
            },
            context,
            feedback,
        )

    @staticmethod
    def _temporary_gpkg(label: str) -> str:
        return QgsProcessingUtils.generateTempFilename(f"{safe_name(label)}.gpkg")

    @staticmethod
    def _as_layer(source, context, label: str) -> QgsVectorLayer:
        if hasattr(source, "featureCount"):
            layer = source
        else:
            layer = QgsProcessingUtils.mapLayerFromString(str(source), context)
            if layer is None:
                layer = QgsVectorLayer(str(source), label, "ogr")
        if layer is None or not layer.isValid():
            raise QgsProcessingException(f"Could not inspect prepared layer: {label}")
        return layer

    @staticmethod
    def _record_fingerprint(record: Dict[str, Any]) -> Dict[str, Any]:
        """Return a cheap but reliable source fingerprint for county-cache keys."""

        path = Path(record["path"])
        return {
            "uri": record["uri"],
            "layer_name": record["layer_name"],
            "files": CreateCountyFieldLayerAlgorithm._path_stats(path),
        }

    def _arrow_ftw_subset(self, record, source_extent, feedback):
        """Quickly subset a GeoParquet with a stale dataset bbox.

        FTW publishes correct per-feature ``bbox`` struct values even when the
        top-level GeoParquet bbox is wrong. Arrow can filter those values without
        decoding every polygon, after which normal QGIS geometry repair,
        reprojection, clipping, and GeoPackage caching continue unchanged.
        """

        try:
            import pyarrow.compute as pc
            import pyarrow.parquet as pq
        except ImportError:
            feedback.pushWarning(
                "Python PyArrow is unavailable; falling back to a slower FTW "
                "feature-geometry scan."
            )
            return None
        try:
            table = pq.read_table(record["path"], columns=["geometry", "bbox"])
            bounds = table["bbox"].combine_chunks()
            mask = pc.and_kleene(
                pc.and_kleene(
                    pc.less_equal(
                        pc.struct_field(bounds, "xmin"), source_extent.xMaximum()
                    ),
                    pc.greater_equal(
                        pc.struct_field(bounds, "xmax"), source_extent.xMinimum()
                    ),
                ),
                pc.and_kleene(
                    pc.less_equal(
                        pc.struct_field(bounds, "ymin"), source_extent.yMaximum()
                    ),
                    pc.greater_equal(
                        pc.struct_field(bounds, "ymax"), source_extent.yMinimum()
                    ),
                ),
            )
            subset_table = table.filter(mask)
            metadata = table.schema.metadata or {}
            geo_metadata = json.loads(metadata[b"geo"])
            if subset_table.num_rows:
                subset_bounds = subset_table["bbox"].combine_chunks()
                geo_metadata["columns"]["geometry"]["bbox"] = [
                    pc.min(pc.struct_field(subset_bounds, "xmin")).as_py(),
                    pc.min(pc.struct_field(subset_bounds, "ymin")).as_py(),
                    pc.max(pc.struct_field(subset_bounds, "xmax")).as_py(),
                    pc.max(pc.struct_field(subset_bounds, "ymax")).as_py(),
                ]
            subset_table = subset_table.replace_schema_metadata(
                {b"geo": json.dumps(geo_metadata).encode("utf-8")}
            )
            output_path = Path(
                QgsProcessingUtils.generateTempFilename("ftw_bbox_subset.parquet")
            )
            pq.write_table(subset_table, output_path, compression="zstd")
            layer = QgsVectorLayer(str(output_path), "FTW county subset", "ogr")
            if not layer.isValid():
                raise RuntimeError("QGIS could not open the Arrow county subset")
            layer.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
            feedback.pushInfo(
                f"FTW Arrow bbox scan selected {subset_table.num_rows:,} of "
                f"{table.num_rows:,} state features"
            )
            return layer
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            feedback.pushWarning(
                f"Fast FTW bbox scan was unavailable ({error}); falling back to "
                "a slower feature-geometry scan."
            )
            return None

    def _normalize(
        self,
        record: Dict[str, Any],
        aoi,
        context,
        feedback,
        label: str,
        cache_folder: Optional[Path],
        aoi_fingerprint: Dict[str, Any],
        required: bool = False,
    ):
        """Subset to the county first, then repair/reproject/clip on disk.

        The previous workflow repaired and reprojected complete national/statewide
        layers before clipping. For the pilot inputs that created tens of millions
        of temporary features and left QGIS unresponsive during result cleanup.
        """

        cache_material = {
            "format": CACHE_FORMAT_VERSION,
            "working_crs": WORKING_CRS.authid(),
            "source": self._record_fingerprint(record),
            "aoi": aoi_fingerprint,
            # Isolate the FTW bbox workaround from otherwise reusable county
            # caches so only the former false-empty FTW entry is invalidated.
            "ftw_extent_strategy": (
                3
                if record.get("role") == "ftw"
                and official_ftw_state(Path(record["path"])) is not None
                else 1
            ),
        }
        cache_key = hashlib.sha256(
            json.dumps(cache_material, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        cache_stem = f"{safe_name(record['role'])}_{cache_key}"
        cached_path = cache_folder / f"{cache_stem}.gpkg" if cache_folder else None
        cache_metadata = (
            cache_folder / f"{cache_stem}.json" if cache_folder else None
        )
        if cache_metadata and cache_metadata.is_file():
            try:
                metadata = json.loads(cache_metadata.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                metadata = {}
            if metadata.get("status") == "empty":
                self._cache_hits += 1
                feedback.pushInfo(f"County cache hit (no overlap): {label}")
                if record.get("role") == "ftw":
                    feedback.pushWarning(
                        "The detected FTW file does not overlap the selected county. "
                        "FTW will be disabled in the HTML review and will not be "
                        "used to create final fields. Verify the state file and its "
                        "coordinate metadata."
                    )
                if required:
                    raise QgsProcessingException(
                        f"Required {label} contains no features in the selected county."
                    )
                return None
        if cached_path and cached_path.is_file():
            cached_layer = QgsVectorLayer(str(cached_path), cache_stem, "ogr")
            if cached_layer.isValid() and cached_layer.featureCount() > 0:
                self._cache_hits += 1
                feedback.pushInfo(
                    f"County cache hit: {label} ({cached_layer.featureCount():,} features)"
                )
                return str(cached_path)
            del cached_layer

        self._cache_misses += 1
        feedback.pushInfo(f"Preparing county subset: {label}")
        source = self._layer_from_record(record)
        official_ftw = (
            record.get("role") == "ftw"
            and official_ftw_state(Path(record["path"])) is not None
        )
        aoi_layer = self._as_layer(aoi, context, "county AOI")
        if not source.crs().isValid():
            raise QgsProcessingException(f"{label} has no valid coordinate system.")
        try:
            transform = QgsCoordinateTransform(
                aoi_layer.crs(), source.crs(), context.transformContext()
            )
            source_extent = transform.transformBoundingBox(aoi_layer.extent())
        except QgsCsException as error:
            raise QgsProcessingException(
                f"Could not transform the county extent for {label}: {error}"
            ) from error

        def mark_empty() -> None:
            if cache_metadata:
                cache_metadata.write_text(
                    json.dumps(
                        {**cache_material, "status": "empty", "label": label},
                        indent=2,
                    ),
                    encoding="utf-8",
                )

        if not official_ftw and not source.extent().intersects(source_extent):
            feedback.pushWarning(
                f"Skipping {label}: its extent does not overlap the selected county."
            )
            if record.get("role") == "ftw":
                feedback.pushWarning(
                    "FTW will be disabled in the HTML review and will not be used "
                    "to create final fields. Verify the state file and its coordinate "
                    "metadata."
                )
            mark_empty()
            if required:
                raise QgsProcessingException(
                    f"Required {label} does not overlap the selected county."
                )
            return None

        extent_value = (
            f"{source_extent.xMinimum()},{source_extent.xMaximum()},"
            f"{source_extent.yMinimum()},{source_extent.yMaximum()} "
            f"[{source.crs().authid()}]"
        )
        previous_geometry_check = context.invalidGeometryCheck()
        context.setInvalidGeometryCheck(QgsFeatureRequest.GeometryNoCheck)
        try:
            if official_ftw:
                feedback.pushWarning(
                    "Official FTW GeoParquet metadata has no CRS and may contain "
                    "a stale dataset extent. Treating coordinates as EPSG:4326 "
                    "and scanning feature geometry for the county subset."
                )
                subset = self._arrow_ftw_subset(record, source_extent, feedback)
                if subset is None:
                    subset_expression = (
                        f"x_min($geometry) <= {source_extent.xMaximum():.12f} AND "
                        f"x_max($geometry) >= {source_extent.xMinimum():.12f} AND "
                        f"y_min($geometry) <= {source_extent.yMaximum():.12f} AND "
                        f"y_max($geometry) >= {source_extent.yMinimum():.12f}"
                    )
                    subset = self._run(
                        "native:extractbyexpression",
                        {
                            "INPUT": source,
                            "EXPRESSION": subset_expression,
                            "OUTPUT": self._temporary_gpkg(f"{cache_stem}_subset"),
                        },
                        context,
                        feedback,
                    )
            else:
                subset = self._run(
                    "native:extractbyextent",
                    {
                        "INPUT": source,
                        "EXTENT": extent_value,
                        "CLIP": False,
                        "OUTPUT": self._temporary_gpkg(f"{cache_stem}_subset"),
                    },
                    context,
                    feedback,
                )
        finally:
            context.setInvalidGeometryCheck(previous_geometry_check)
        subset_layer = self._as_layer(subset, context, f"{label} county subset")
        subset_count = subset_layer.featureCount()
        if subset_count == 0:
            feedback.pushWarning(f"Skipping {label}: no features intersect the county extent.")
            mark_empty()
            if required:
                raise QgsProcessingException(
                    f"Required {label} contains no features in the selected county."
                )
            return None
        source_count = record.get("feature_count", -1)
        source_count_text = (
            f"{source_count:,}" if source_count is not None and source_count >= 0 else "the source"
        )
        feedback.pushInfo(
            f"County subset selected {subset_count:,} of "
            f"{source_count_text} {label} features"
        )
        fixed = self._run(
            "native:fixgeometries",
            {
                "INPUT": subset,
                "METHOD": 0,
                "OUTPUT": self._temporary_gpkg(f"{cache_stem}_fixed"),
            },
            context,
            feedback,
        )
        fixed_layer = self._as_layer(fixed, context, f"fixed {label}")
        if fixed_layer.crs() == WORKING_CRS:
            projected = fixed
        else:
            projected = self._run(
                "native:reprojectlayer",
                {
                    "INPUT": fixed,
                    "TARGET_CRS": WORKING_CRS,
                    "CONVERT_CURVED_GEOMETRIES": False,
                    "OUTPUT": self._temporary_gpkg(f"{cache_stem}_projected"),
                },
                context,
                feedback,
            )
        clipped = self._run(
            "native:clip",
            {
                "INPUT": projected,
                "OVERLAY": aoi,
                "OUTPUT": self._temporary_gpkg(f"{cache_stem}_clipped"),
            },
            context,
            feedback,
        )
        clipped_layer = self._as_layer(clipped, context, f"clipped {label}")
        if clipped_layer.featureCount() == 0:
            feedback.pushWarning(f"Skipping {label}: no features overlap the county boundary.")
            mark_empty()
            if required:
                raise QgsProcessingException(
                    f"Required {label} contains no features in the selected county."
                )
            return None
        columns = [field.name() for field in clipped_layer.fields()]
        final_path = str(cached_path) if cached_path else self._temporary_gpkg(cache_stem)
        if columns:
            normalized = self._run(
                "native:deletecolumn",
                {"INPUT": clipped, "COLUMN": columns, "OUTPUT": final_path},
                context,
                feedback,
            )
        else:
            normalized = self._run(
                "native:fixgeometries",
                {"INPUT": clipped, "METHOD": 0, "OUTPUT": final_path},
                context,
                feedback,
            )
        normalized_layer = self._as_layer(normalized, context, f"normalized {label}")
        if cache_metadata:
            cache_metadata.write_text(
                json.dumps(
                    {
                        **cache_material,
                        "status": "ready",
                        "label": label,
                        "feature_count": normalized_layer.featureCount(),
                        "path": str(cached_path),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        return normalized

    def _buffer(self, source, distance: float, context, feedback):
        return self._run(
            "native:buffer",
            {
                "INPUT": source,
                "DISTANCE": distance,
                "SEGMENTS": 5,
                "END_CAP_STYLE": 0,
                "JOIN_STYLE": 0,
                "MITER_LIMIT": 2.0,
                "DISSOLVE": False,
                "SEPARATE_DISJOINT": False,
                "OUTPUT": self._temporary_gpkg("buffered_exclusion"),
            },
            context,
            feedback,
        )

    @staticmethod
    def _nearest_geometry_distance(
        point: QgsGeometry,
        spatial_index: QgsSpatialIndex,
        geometries: Dict[int, QgsGeometry],
        neighbor_count: int = 8,
    ) -> float:
        """Return a measured distance to nearby indexed geometry."""

        candidates = spatial_index.nearestNeighbor(point.asPoint(), neighbor_count)
        return min(
            (point.distance(geometries[feature_id]) for feature_id in candidates),
            default=float("inf"),
        )

    def _turbine_driveway_candidates(
        self,
        aoi,
        turbines,
        roads,
        cache_folder: Optional[Path],
        county_fips: str,
        destination: Path,
        context,
        feedback,
    ) -> Tuple[Optional[Any], Dict[str, Any]]:
        """Trace conservative OSM turbine-to-TIGER access-road candidates.

        OpenStreetMap service/track nodes form a graph. A multi-source shortest
        path search starts at nodes touching the local TIGER network. For each
        USWTDB point, only a nearby graph path that reaches one of those public-
        road nodes is retained. This avoids carving unrelated isolated farm tracks.
        """

        stats: Dict[str, Any] = {
            "requested": True,
            "applied": False,
            "source": "OpenStreetMap Overpass service/track ways",
            "cache_path": None,
            "candidate_path": str(destination),
            "turbines": 0,
            "connected_turbines": 0,
            "candidate_segments": 0,
            "candidate_length_meters": 0.0,
            "maximum_turbine_snap_meters": 60.0,
            "maximum_route_meters": 2500.0,
            "tiger_connection_meters": 45.0,
        }
        turbine_layer = self._as_layer(turbines, context, "wind turbines")
        road_layer = self._as_layer(roads, context, "TIGER roads")
        stats["turbines"] = turbine_layer.featureCount()
        if turbine_layer.featureCount() == 0 or road_layer.featureCount() == 0:
            feedback.pushInfo(
                "Turbine driveway detection skipped: turbines or TIGER roads are empty"
            )
            return None, stats

        aoi_layer = self._as_layer(aoi, context, "county AOI")
        to_web = QgsCoordinateTransform(
            aoi_layer.crs(),
            QgsCoordinateReferenceSystem("EPSG:4326"),
            context.transformContext(),
        )
        web_extent = to_web.transformBoundingBox(aoi_layer.extent())
        bbox = (
            f"{web_extent.yMinimum():.7f},{web_extent.xMinimum():.7f},"
            f"{web_extent.yMaximum():.7f},{web_extent.xMaximum():.7f}"
        )
        cache_name = f"osm_turbine_access_{county_fips}.json"
        cache_path = cache_folder / cache_name if cache_folder is not None else None
        legacy_cache_path = (
            cache_folder.parent / cache_name
            if cache_folder is not None and cache_folder.name == county_fips
            else None
        )
        stats["cache_path"] = str(cache_path) if cache_path else None
        payload: Optional[Dict[str, Any]] = None
        stale_payload: Optional[Dict[str, Any]] = None
        cache_candidates = [
            path
            for path in (cache_path, legacy_cache_path)
            if path is not None and path.is_file()
        ]
        for candidate_cache in cache_candidates:
            try:
                cached_payload = json.loads(
                    candidate_cache.read_text(encoding="utf-8")
                )
                valid_cache = any(
                    element.get("nodes") and element.get("geometry")
                    for element in cached_payload.get("elements", [])
                )
                if valid_cache:
                    stale_payload = cached_payload
                    age_seconds = (
                        datetime.now().timestamp() - candidate_cache.stat().st_mtime
                    )
                    if age_seconds <= 30 * 24 * 60 * 60:
                        payload = cached_payload
                        stats["cache_hit"] = True
                        stats["cache_path_used"] = str(candidate_cache)
                        feedback.pushInfo(
                            f"Turbine driveway OSM cache hit: {candidate_cache}"
                        )
                        if cache_path is not None and candidate_cache != cache_path:
                            cache_path.parent.mkdir(parents=True, exist_ok=True)
                            cache_path.write_text(
                                json.dumps(cached_payload), encoding="utf-8"
                            )
                            stats["cache_migrated_to"] = str(cache_path)
                        break
            except (OSError, ValueError):
                continue

        if payload is None:
            if os.environ.get("FIELD_BOUNDARY_TOOLS_DISABLE_OSM_DOWNLOAD") == "1":
                stats["error"] = "OSM download disabled by environment"
                feedback.pushInfo(
                    "Turbine driveway OSM download disabled for this run"
                )
                return None, stats
            query = (
                "[out:json][timeout:180];"
                f'way["highway"~"^(service|track)$"]({bbox});'
                "out geom;"
            )
            endpoints = (
                "https://overpass-api.de/api/interpreter",
                "https://overpass.kumi.systems/api/interpreter",
                "https://overpass.private.coffee/api/interpreter",
            )
            last_error = "unknown network error"
            feedback.pushInfo(
                "Downloading county OpenStreetMap service/track ways for turbine "
                "driveway detection (cached for 30 days)"
            )
            for endpoint in endpoints:
                try:
                    request = urllib.request.Request(
                        endpoint,
                        data=query.encode("utf-8"),
                        headers={
                            "User-Agent": f"FieldBoundaryTools/{SCRIPT_VERSION} "
                            "(QGIS open-source field boundary generator)"
                        },
                    )
                    with urllib.request.urlopen(request, timeout=60) as response:
                        payload = json.load(response)
                    stats["download_url"] = endpoint
                    break
                except (OSError, ValueError, urllib.error.URLError) as error:
                    last_error = str(error)
            if payload is None:
                if stale_payload is not None:
                    payload = stale_payload
                    stats["cache_hit"] = True
                    stats["stale_cache_fallback"] = True
                    feedback.pushWarning(
                        "OpenStreetMap refresh failed; using the most recent valid "
                        "cached turbine-driveway response"
                    )
                else:
                    stats["error"] = last_error
                    feedback.pushWarning(
                        "Could not download OpenStreetMap turbine driveway candidates; "
                        f"continuing with turbine-base carving only. {last_error}"
                    )
                    return None, stats
            if cache_path is not None:
                try:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    cache_path.write_text(json.dumps(payload), encoding="utf-8")
                except OSError as error:
                    feedback.pushWarning(f"Could not save OSM driveway cache: {error}")

        to_working = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem("EPSG:4326"),
            WORKING_CRS,
            context.transformContext(),
        )
        node_points: Dict[int, QgsGeometry] = {}
        adjacency: Dict[int, List[Tuple[int, float, Tuple[int, int]]]] = {}
        edges: Dict[Tuple[int, int], Dict[str, Any]] = {}
        excluded_services = {"alley", "parking_aisle", "drive-through"}
        for element in payload.get("elements", []):
            if element.get("type") != "way":
                continue
            tags = element.get("tags") or {}
            if tags.get("service", "").lower() in excluded_services:
                continue
            node_ids = element.get("nodes") or []
            coordinates = element.get("geometry") or []
            if len(node_ids) != len(coordinates) or len(node_ids) < 2:
                continue
            transformed: List[Tuple[int, QgsGeometry]] = []
            for node_id, coordinate in zip(node_ids, coordinates):
                point = QgsGeometry.fromPointXY(
                    to_working.transform(
                        float(coordinate["lon"]), float(coordinate["lat"])
                    )
                )
                node_id = int(node_id)
                node_points[node_id] = point
                transformed.append((node_id, point))
            way_id = int(element.get("id", 0))
            for index in range(len(transformed) - 1):
                left_id, left_point = transformed[index]
                right_id, right_point = transformed[index + 1]
                geometry = QgsGeometry.fromPolylineXY(
                    [left_point.asPoint(), right_point.asPoint()]
                )
                length = geometry.length()
                if length <= 0:
                    continue
                edge_id = (way_id, index)
                edges[edge_id] = {
                    "geometry": geometry,
                    "length": length,
                    "highway": tags.get("highway", ""),
                    "service": tags.get("service", ""),
                    "name": tags.get("name", ""),
                }
                adjacency.setdefault(left_id, []).append((right_id, length, edge_id))
                adjacency.setdefault(right_id, []).append((left_id, length, edge_id))

        stats["osm_candidate_ways"] = len(
            {edge_id[0] for edge_id in edges}
        )
        stats["osm_graph_nodes"] = len(node_points)
        if not edges:
            feedback.pushInfo("No usable OSM service/track ways were found in the county")
            return None, stats

        road_features = list(road_layer.getFeatures())
        road_geometries = {feature.id(): feature.geometry() for feature in road_features}
        road_index = QgsSpatialIndex()
        road_index.addFeatures(road_features)
        target_nodes = []
        for node_id, point in node_points.items():
            if self._nearest_geometry_distance(
                point, road_index, road_geometries
            ) <= stats["tiger_connection_meters"]:
                target_nodes.append(node_id)
        stats["tiger_connection_nodes"] = len(target_nodes)
        if not target_nodes:
            feedback.pushInfo(
                "No OSM service/track graph nodes connect to the TIGER road network"
            )
            return None, stats

        distances: Dict[int, float] = {node_id: 0.0 for node_id in target_nodes}
        parent: Dict[int, Tuple[int, Tuple[int, int]]] = {}
        queue = [(0.0, node_id) for node_id in target_nodes]
        heapq.heapify(queue)
        while queue:
            distance, node_id = heapq.heappop(queue)
            if distance != distances.get(node_id):
                continue
            for neighbor, edge_length, edge_id in adjacency.get(node_id, []):
                new_distance = distance + edge_length
                if new_distance > stats["maximum_route_meters"]:
                    continue
                if new_distance < distances.get(neighbor, float("inf")):
                    distances[neighbor] = new_distance
                    parent[neighbor] = (node_id, edge_id)
                    heapq.heappush(queue, (new_distance, neighbor))

        node_layer = QgsVectorLayer("Point?crs=EPSG:5070", "OSM nodes", "memory")
        node_provider = node_layer.dataProvider()
        node_provider.addAttributes([QgsField("node_id", QVariant.LongLong)])
        node_layer.updateFields()
        node_features = []
        for node_id, geometry in node_points.items():
            feature = QgsFeature(node_layer.fields())
            feature.setGeometry(geometry)
            feature["node_id"] = node_id
            node_features.append(feature)
        node_provider.addFeatures(node_features)
        node_lookup = {
            feature.id(): int(feature["node_id"])
            for feature in node_layer.getFeatures()
        }
        node_index = QgsSpatialIndex(node_layer.getFeatures())

        selected_edges: Dict[Tuple[int, int], int] = {}
        for turbine in turbine_layer.getFeatures():
            geometry = turbine.geometry()
            if geometry is None or geometry.isEmpty():
                continue
            nearest_ids = node_index.nearestNeighbor(geometry.asPoint(), 4)
            nearest = min(
                (
                    (geometry.distance(node_points[node_lookup[feature_id]]),
                     node_lookup[feature_id])
                    for feature_id in nearest_ids
                ),
                default=(float("inf"), -1),
            )
            if nearest[0] > stats["maximum_turbine_snap_meters"]:
                continue
            node_id = nearest[1]
            if node_id not in distances:
                continue
            route_edges: List[Tuple[int, int]] = []
            visited = set()
            while node_id in parent and node_id not in visited:
                visited.add(node_id)
                next_node, edge_id = parent[node_id]
                route_edges.append(edge_id)
                node_id = next_node
            if not route_edges:
                continue
            stats["connected_turbines"] += 1
            for edge_id in route_edges:
                selected_edges[edge_id] = selected_edges.get(edge_id, 0) + 1

        if not selected_edges:
            feedback.pushInfo(
                "No high-confidence turbine-to-TIGER driveway routes were found"
            )
            return None, stats

        candidate_layer = QgsVectorLayer(
            "LineString?crs=EPSG:5070", "turbine_driveway_candidates", "memory"
        )
        provider = candidate_layer.dataProvider()
        provider.addAttributes(
            [
                QgsField("confidence", QVariant.String),
                QgsField("source", QVariant.String),
                QgsField("highway", QVariant.String),
                QgsField("service", QVariant.String),
                QgsField("name", QVariant.String),
                QgsField("turbines", QVariant.Int),
                QgsField("length_m", QVariant.Double),
            ]
        )
        candidate_layer.updateFields()
        features = []
        for edge_id in sorted(selected_edges):
            edge = edges[edge_id]
            feature = QgsFeature(candidate_layer.fields())
            feature.setGeometry(edge["geometry"])
            feature.setAttributes(
                [
                    "high",
                    "OpenStreetMap",
                    edge["highway"],
                    edge["service"],
                    edge["name"],
                    selected_edges[edge_id],
                    edge["length"],
                ]
            )
            features.append(feature)
        provider.addFeatures(features)
        candidate_layer.updateExtents()
        saved = self._run(
            "native:savefeatures",
            {"INPUT": candidate_layer, "OUTPUT": str(destination)},
            context,
            feedback,
        )
        saved_layer = self._as_layer(saved, context, "turbine driveway candidates")
        stats["applied"] = True
        stats["candidate_segments"] = saved_layer.featureCount()
        stats["candidate_length_meters"] = round(
            sum(edge["length"] for edge_id, edge in edges.items() if edge_id in selected_edges),
            1,
        )
        feedback.pushInfo(
            "Turbine driveway detection retained "
            f"{stats['candidate_segments']:,} high-confidence segments connecting "
            f"{stats['connected_turbines']:,} turbines to TIGER roads"
        )
        return saved, stats

    def _dissolve(self, source, context, feedback, label: str):
        return self._run(
            "native:dissolve",
            {
                "INPUT": source,
                "FIELD": [],
                "SEPARATE_DISJOINT": False,
                "OUTPUT": self._temporary_gpkg(label),
            },
            context,
            feedback,
        )

    def _with_ag_source(self, source, source_name: str, context, feedback):
        escaped = source_name.replace("'", "''")
        return self._run(
            "native:fieldcalculator",
            {
                "INPUT": source,
                "FIELD_NAME": "ag_source",
                "FIELD_TYPE": 2,
                "FIELD_LENGTH": 16,
                "FIELD_PRECISION": 0,
                "FORMULA": f"'{escaped}'",
                "OUTPUT": self._temporary_gpkg(f"ag_source_{source_name}"),
            },
            context,
            feedback,
        )

    def _filter_by_cultivated_share(
        self,
        source,
        cultivated_raster,
        minimum_percent: float,
        source_name: str,
        context,
        feedback,
    ):
        """Keep vector polygons whose covered Cultivated Layer cells are class 2.

        The raster is used only for eligibility and scoring. Geometry continues
        to come from CLU, FTW, or generalized CSB, so the 30-meter raster grid is
        never copied into the final field edge.
        """

        input_layer = self._as_layer(source, context, f"{source_name} before cultivation filter")
        input_count = input_layer.featureCount()
        cached_path: Optional[Path] = None
        cache_folder = getattr(self, "_cultivated_cache_folder", None)
        source_uri = source.source() if hasattr(source, "source") else str(source)
        source_path = Path(source_uri.split("|", 1)[0])
        raster_uri = (
            cultivated_raster.source()
            if hasattr(cultivated_raster, "source")
            else str(cultivated_raster)
        )
        raster_path = Path(raster_uri.split("|", 1)[0])
        if cache_folder and source_path.is_file() and raster_path.is_file():
            cache_material = {
                "format": 1,
                "source": self._path_stats(source_path),
                "cultivated_raster": self._path_stats(raster_path),
                "minimum_percent": minimum_percent,
                "source_name": source_name,
            }
            cache_key = hashlib.sha256(
                json.dumps(cache_material, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            cached_path = cache_folder / (
                f"cultivated_{safe_name(source_name)}_{cache_key}.gpkg"
            )
            if cached_path.is_file():
                cached_layer = QgsVectorLayer(str(cached_path), source_name, "ogr")
                if cached_layer.isValid():
                    retained_count = cached_layer.featureCount()
                    self._cache_hits += 1
                    feedback.pushInfo(
                        f"County cache hit: {source_name} Cultivated Layer filter "
                        f"({retained_count:,} polygons)"
                    )
                    self._cultivated_filter_stats.append(
                        {
                            "source": source_name,
                            "input_polygons": input_count,
                            "retained_polygons": retained_count,
                            "rejected_polygons": max(0, input_count - retained_count),
                            "minimum_percent": minimum_percent,
                            "cache_hit": True,
                        }
                    )
                    return str(cached_path)
            self._cache_misses += 1
        original_fields = set(input_layer.fields().names())
        histogram = self._run(
            "native:zonalhistogram",
            {
                "INPUT_RASTER": cultivated_raster,
                "RASTER_BAND": 1,
                "INPUT_VECTOR": source,
                "COLUMN_PREFIX": "cl_",
                "OUTPUT": self._temporary_gpkg(f"{source_name}_cultivated_histogram"),
            },
            context,
            feedback,
        )
        histogram_layer = self._as_layer(
            histogram, context, f"{source_name} cultivated histogram"
        )
        histogram_fields = [
            name for name in histogram_layer.fields().names() if name not in original_fields
        ]

        def raster_value(field_name: str) -> Optional[int]:
            match = re.search(r"(-?\d+(?:\.0+)?)$", field_name.strip())
            return int(float(match.group(1))) if match else None

        count_fields = [
            name for name in histogram_fields if raster_value(name) in {1, 2}
        ]
        cultivated_fields = [
            name for name in histogram_fields if raster_value(name) == 2
        ]
        cultivated_expression = " + ".join(
            f"coalesce({QgsExpression.quotedColumnRef(name)}, 0)"
            for name in cultivated_fields
        ) or "0"
        total_expression = " + ".join(
            f"coalesce({QgsExpression.quotedColumnRef(name)}, 0)"
            for name in count_fields
        ) or "0"
        scored = self._run(
            "native:fieldcalculator",
            {
                "INPUT": histogram,
                "FIELD_NAME": "cult_pct",
                "FIELD_TYPE": 0,
                "FIELD_LENGTH": 10,
                "FIELD_PRECISION": 1,
                "FORMULA": (
                    f"if(({total_expression}) > 0, "
                    f"100.0 * ({cultivated_expression}) / ({total_expression}), 0)"
                ),
                "OUTPUT": self._temporary_gpkg(f"{source_name}_cultivated_scored"),
            },
            context,
            feedback,
        )
        cleaned = self._run(
            "native:deletecolumn",
            {
                "INPUT": scored,
                "COLUMN": histogram_fields,
                "OUTPUT": self._temporary_gpkg(f"{source_name}_cultivated_clean"),
            },
            context,
            feedback,
        )
        retained = self._run(
            "native:extractbyexpression",
            {
                "INPUT": cleaned,
                "EXPRESSION": f'"cult_pct" >= {minimum_percent:.6f}',
                "OUTPUT": (
                    str(cached_path)
                    if cached_path is not None
                    else self._temporary_gpkg(f"{source_name}_cultivated_retained")
                ),
            },
            context,
            feedback,
        )
        retained_layer = self._as_layer(
            retained, context, f"{source_name} after cultivation filter"
        )
        retained_count = retained_layer.featureCount()
        rejected_count = max(0, input_count - retained_count)
        feedback.pushInfo(
            f"{source_name}: Cultivated Layer retained {retained_count:,} of "
            f"{input_count:,} polygons at >= {minimum_percent:g}% cultivated "
            f"({rejected_count:,} rejected)"
        )
        self._cultivated_filter_stats.append(
            {
                "source": source_name,
                "input_polygons": input_count,
                "retained_polygons": retained_count,
                "rejected_polygons": rejected_count,
                "minimum_percent": minimum_percent,
            }
        )
        return retained

    def _remove_output_overlaps(self, source, context, feedback):
        """Return a priority-ordered polygon layer with no positive-area overlaps.

        Some CLU and FTW source polygons overlap other polygons from the same
        dataset. Simplification can also expand a lower-priority edge slightly.
        Larger polygons win within a source; source priority is CLU, FTW, CSB.
        A candidate covered by at least half is treated as a duplicate instead
        of retaining a narrow ring or crescent around the winning polygon.
        """

        layer = self._as_layer(source, context, "fields before overlap cleanup")
        source_field = "ag_source" if "ag_source" in layer.fields().names() else None
        priorities = {"CLU": 0, "FTW": 1, "CSB": 2}
        features = list(layer.getFeatures())
        features.sort(
            key=lambda feature: (
                priorities.get(str(feature[source_field]), 9)
                if source_field
                else 9,
                -feature.geometry().area(),
                feature.id(),
            )
        )
        memory = QgsVectorLayer(
            f"MultiPolygon?crs={layer.crs().authid()}",
            "non_overlapping_fields",
            "memory",
        )
        provider = memory.dataProvider()
        provider.addAttributes(layer.fields())
        memory.updateFields()
        index = QgsSpatialIndex()
        accepted_geometries: Dict[int, QgsGeometry] = {}
        accepted = 0
        discarded_duplicates = 0
        clipped = 0
        for position, feature in enumerate(features, start=1):
            if feedback.isCanceled():
                raise QgsProcessingException("Canceled by user")
            geometry = feature.geometry()
            if geometry is None or geometry.isEmpty():
                continue
            candidate_area = geometry.area()
            intersecting = []
            for accepted_id in index.intersects(geometry.boundingBox()):
                accepted_geometry = accepted_geometries[accepted_id]
                if geometry.intersects(accepted_geometry):
                    intersecting.append(accepted_geometry)
            if intersecting:
                coverage = QgsGeometry.unaryUnion(intersecting)
                overlap = geometry.intersection(coverage)
                overlap_area = 0.0 if overlap.isEmpty() else overlap.area()
                if candidate_area > 0 and overlap_area / candidate_area >= 0.5:
                    discarded_duplicates += 1
                    continue
                if overlap_area > 0.01:
                    geometry = geometry.difference(coverage)
                    clipped += 1
            if geometry.isEmpty() or QgsWkbTypes.geometryType(
                geometry.wkbType()
            ) != QgsWkbTypes.PolygonGeometry:
                continue
            geometry.convertToMultiType()
            output_feature = QgsFeature(memory.fields())
            output_feature.setAttributes(feature.attributes())
            output_feature.setGeometry(geometry)
            if not provider.addFeature(output_feature):
                raise QgsProcessingException(
                    "Could not write a polygon during overlap cleanup"
                )
            index.addFeature(output_feature)
            accepted_geometries[output_feature.id()] = QgsGeometry(geometry)
            accepted += 1
            if position % 1000 == 0:
                feedback.setProgress(min(99, int(100 * position / len(features))))
        memory.updateExtents()
        feedback.pushInfo(
            "Overlap cleanup: retained "
            f"{accepted:,} priority polygons, discarded {discarded_duplicates:,} "
            f"mostly covered duplicates, and clipped {clipped:,} partial overlaps"
        )
        self._overlap_cleanup_stats = {
            "input_polygons": len(features),
            "retained_priority_polygons": accepted,
            "discarded_mostly_covered_duplicates": discarded_duplicates,
            "clipped_partial_overlaps": clipped,
            "duplicate_overlap_fraction": 0.5,
            "priority": ["CLU", "FTW", "CSB"],
        }
        return memory

    def _clean_field_geometry(
        self,
        fields,
        minimum_acres: float,
        context,
        feedback,
    ):
        """Apply topology cleanup, overlap removal, and minimum area."""
        fields = self._run(
            "native:multiparttosingleparts",
            {"INPUT": fields, "OUTPUT": self._temporary_gpkg("singlepart_fields")},
            context,
            feedback,
        )
        fields = self._run(
            "native:fixgeometries",
            {
                "INPUT": fields,
                "METHOD": 0,
                "OUTPUT": self._temporary_gpkg("fixed_fields"),
            },
            context,
            feedback,
        )
        fields = self._run(
            "native:extractbyexpression",
            {
                "INPUT": fields,
                "EXPRESSION": f"$area >= {minimum_acres * SQUARE_METERS_PER_ACRE:.6f}",
                "OUTPUT": self._temporary_gpkg("minimum_area_before_overlap_cleanup"),
            },
            context,
            feedback,
        )
        fields = self._remove_output_overlaps(fields, context, feedback)
        fields = self._run(
            "native:multiparttosingleparts",
            {
                "INPUT": fields,
                "OUTPUT": self._temporary_gpkg(
                    "singlepart_fields_after_overlap_cleanup"
                ),
            },
            context,
            feedback,
        )
        fields = self._run(
            "native:fixgeometries",
            {
                "INPUT": fields,
                "METHOD": 0,
                "OUTPUT": self._temporary_gpkg(
                    "fixed_fields_after_overlap_cleanup"
                ),
            },
            context,
            feedback,
        )
        return self._run(
            "native:extractbyexpression",
            {
                "INPUT": fields,
                "EXPRESSION": f"$area >= {minimum_acres * SQUARE_METERS_PER_ACRE:.6f}",
                "OUTPUT": self._temporary_gpkg("minimum_area_fields"),
            },
            context,
            feedback,
        )

    def _write_field_output(
        self,
        fields,
        county_fips: str,
        output_path: Path,
        context,
        feedback,
        label: str,
        attribution_rasters: Optional[Dict[str, QgsRasterLayer]] = None,
        solar=None,
    ):
        """Add stable attributes and write one final field-boundary variant."""

        for field_name, length, formula in (
            (
                "field_id",
                32,
                f"'{county_fips}-' || substr(md5(geom_to_wkt($geometry)), 1, 16)",
            ),
            ("county_fips", 5, f"'{county_fips}'"),
        ):
            fields = self._run(
                "native:fieldcalculator",
                {
                    "INPUT": fields,
                    "FIELD_NAME": field_name,
                    "FIELD_TYPE": 2,
                    "FIELD_LENGTH": length,
                    "FIELD_PRECISION": 0,
                    "FORMULA": formula,
                    "OUTPUT": self._temporary_gpkg(
                        f"{label}_fields_with_{field_name}"
                    ),
                },
                context,
                feedback,
            )
        fields = self._run(
            "native:fieldcalculator",
            {
                "INPUT": fields,
                "FIELD_NAME": "acres",
                "FIELD_TYPE": 0,
                "FIELD_LENGTH": 20,
                "FIELD_PRECISION": 3,
                "FORMULA": f"$area / {SQUARE_METERS_PER_ACRE}",
                "OUTPUT": self._temporary_gpkg(f"{label}_fields_with_acres"),
            },
            context,
            feedback,
        )
        fields = self._attribute_final_fields(
            fields,
            attribution_rasters or {},
            label,
            context,
            feedback,
        )
        if solar is not None:
            fields = self._add_solar_attribute(
                fields, solar, label, context, feedback
            )
        return self._run(
            "native:fixgeometries",
            {"INPUT": fields, "METHOD": 0, "OUTPUT": str(output_path)},
            context,
            feedback,
        )

    @staticmethod
    def _cdl_class_names(raster: QgsRasterLayer) -> Dict[int, str]:
        """Read raster class names, falling back to official USDA CDL codes."""

        class_names = dict(CDL_CLASS_NAMES)
        dataset = gdal.Open(raster.source(), gdal.GA_ReadOnly)
        if dataset is None:
            return class_names
        table = dataset.GetRasterBand(1).GetDefaultRAT()
        if table is None:
            return class_names
        name_column = next(
            (
                index
                for index in range(table.GetColumnCount())
                if table.GetNameOfCol(index).lower() in {"class_names", "class name"}
            ),
            None,
        )
        if name_column is None:
            return class_names
        class_names.update(
            {
                row: table.GetValueAsString(row, name_column).strip()
                for row in range(table.GetRowCount())
                if table.GetValueAsString(row, name_column).strip()
            }
        )
        return class_names

    @staticmethod
    def _histogram_columns(layer: QgsVectorLayer, prefix: str) -> Dict[int, str]:
        columns: Dict[int, str] = {}
        for name in layer.fields().names():
            if not name.startswith(prefix):
                continue
            match = re.search(r"(-?\d+(?:\.\d+)?)$", name)
            if match:
                columns[int(round(float(match.group(1))))] = name
        return columns

    def _add_cdl_attributes(
        self, fields, raster: QgsRasterLayer, year: int, label: str, context, feedback
    ):
        prefix = f"zh{str(year)[-2:]}_"
        feedback.pushInfo(f"Calculating {year} CDL top-three crop percentages")
        histogram = self._run(
            "native:zonalhistogram",
            {
                "INPUT_RASTER": raster,
                "RASTER_BAND": 1,
                "INPUT_VECTOR": fields,
                "COLUMN_PREFIX": prefix,
                "OUTPUT": self._temporary_gpkg(f"{label}_{year}_cdl_histogram"),
            },
            context,
            feedback,
        )
        layer = self._as_layer(histogram, context, f"{year} CDL histogram")
        histogram_columns = self._histogram_columns(layer, prefix)
        class_names = self._cdl_class_names(raster)
        output_fields: List[QgsField] = []
        for rank in range(1, 4):
            output_fields.extend(
                (
                    QgsField(f"cdl{str(year)[-2:]}_crop{rank}", QVariant.String, len=48),
                    QgsField(f"cdl{str(year)[-2:]}_code{rank}", QVariant.Int),
                    QgsField(
                        f"cdl{str(year)[-2:]}_pct{rank}",
                        QVariant.Double,
                        len=10,
                        prec=2,
                    ),
                )
            )
        provider = layer.dataProvider()
        if not provider.addAttributes(output_fields):
            raise QgsProcessingException(f"Could not add {year} CDL result fields")
        layer.updateFields()
        field_indexes = {
            field.name(): layer.fields().indexFromName(field.name())
            for field in output_fields
        }
        changes: Dict[int, Dict[int, Any]] = {}
        for feature in layer.getFeatures():
            counts: Dict[int, float] = {}
            for code, field_name in histogram_columns.items():
                try:
                    count = float(feature[field_name] or 0)
                except (TypeError, ValueError):
                    count = 0.0
                if count > 0:
                    counts[code] = count
            classified_total = sum(
                count for code, count in counts.items() if code != 0
            )
            crops = sorted(
                (
                    (count, code, class_names.get(code, f"CDL class {code}"))
                    for code, count in counts.items()
                    if code not in NON_CROP_CDL_CODES and class_names.get(code, "")
                ),
                reverse=True,
            )[:3]
            row_changes: Dict[int, Any] = {}
            for rank, (count, code, crop_name) in enumerate(crops, start=1):
                stem = f"cdl{str(year)[-2:]}_"
                row_changes[field_indexes[f"{stem}crop{rank}"]] = crop_name
                row_changes[field_indexes[f"{stem}code{rank}"]] = code
                row_changes[field_indexes[f"{stem}pct{rank}"]] = (
                    round(100.0 * count / classified_total, 2)
                    if classified_total > 0
                    else None
                )
            if row_changes:
                changes[feature.id()] = row_changes
        if changes and not provider.changeAttributeValues(changes):
            raise QgsProcessingException(f"Could not write {year} CDL percentages")
        return self._run(
            "native:deletecolumn",
            {
                "INPUT": layer,
                "COLUMN": list(histogram_columns.values()),
                "OUTPUT": self._temporary_gpkg(f"{label}_{year}_cdl_attributed"),
            },
            context,
            feedback,
        )

    def _add_irrigation_attribute(
        self, fields, raster: QgsRasterLayer, label: str, context, feedback
    ):
        prefix = "zhirr_"
        source_label = f"{raster.name()} {raster.source()}".lower()
        is_lgrip_l3 = "lgrip30" in source_label and "l3" in source_label
        if is_lgrip_l3:
            irrigated_codes = {2}
            valid_codes = {0, 1, 2, 3}
            self._irrigation_method = (
                "LGRIP30 L3 V002: 100 * class 2 irrigated cells / all valid "
                "class 0-3 cells in the field"
            )
            feedback.pushInfo(
                "Calculating percent irrigated from LGRIP30 L3 class 2"
            )
        else:
            irrigated_codes = {1}
            valid_codes = {0, 1}
            self._irrigation_method = (
                "Legacy binary raster: 100 * class 1 cells / all valid class "
                "0-1 cells in the field"
            )
            feedback.pushInfo("Calculating percent irrigated from binary 0/1 cells")
        histogram = self._run(
            "native:zonalhistogram",
            {
                "INPUT_RASTER": raster,
                "RASTER_BAND": 1,
                "INPUT_VECTOR": fields,
                "COLUMN_PREFIX": prefix,
                "OUTPUT": self._temporary_gpkg(f"{label}_irrigation_histogram"),
            },
            context,
            feedback,
        )
        layer = self._as_layer(histogram, context, "irrigation histogram")
        histogram_columns = self._histogram_columns(layer, prefix)
        provider = layer.dataProvider()
        if not provider.addAttributes(
            [QgsField("irr_pct", QVariant.Double, len=10, prec=2)]
        ):
            raise QgsProcessingException("Could not add irrigation result field")
        layer.updateFields()
        output_index = layer.fields().indexFromName("irr_pct")
        changes: Dict[int, Dict[int, Any]] = {}
        for feature in layer.getFeatures():
            counts: Dict[int, float] = {}
            for code, field_name in histogram_columns.items():
                try:
                    counts[code] = float(feature[field_name] or 0)
                except (TypeError, ValueError):
                    counts[code] = 0.0
            total = sum(counts.get(code, 0.0) for code in valid_codes)
            irrigated = sum(counts.get(code, 0.0) for code in irrigated_codes)
            changes[feature.id()] = {
                output_index: round(100.0 * irrigated / total, 2) if total else None
            }
        if changes and not provider.changeAttributeValues(changes):
            raise QgsProcessingException("Could not write irrigation percentages")
        return self._run(
            "native:deletecolumn",
            {
                "INPUT": layer,
                "COLUMN": list(histogram_columns.values()),
                "OUTPUT": self._temporary_gpkg(f"{label}_irrigation_attributed"),
            },
            context,
            feedback,
        )

    def _attribute_final_fields(
        self, fields, rasters: Dict[str, QgsRasterLayer], label: str, context, feedback
    ):
        for role, year in (("cdl_2025", 2025), ("cdl_2024", 2024)):
            raster = rasters.get(role)
            if raster is not None:
                fields = self._add_cdl_attributes(
                    fields, raster, year, label, context, feedback
                )
        irrigation = rasters.get("irrigation")
        if irrigation is not None:
            fields = self._add_irrigation_attribute(
                fields, irrigation, label, context, feedback
            )
        return fields

    def _add_solar_attribute(
        self, fields, solar, label: str, context, feedback
    ):
        """Add percent of each final polygon covered by USPVDB array footprints."""

        feedback.pushInfo(
            "Calculating percent industrial solar coverage from USPVDB polygons"
        )
        copied = self._run(
            "native:savefeatures",
            {
                "INPUT": fields,
                "OUTPUT": self._temporary_gpkg(f"{label}_solar_attributed"),
            },
            context,
            feedback,
        )
        layer = self._as_layer(copied, context, "fields for solar attribution")
        solar_layer = self._as_layer(solar, context, "USPVDB solar facilities")
        provider = layer.dataProvider()
        if not provider.addAttributes(
            [QgsField("solar_pct", QVariant.Double, len=10, prec=2)]
        ):
            raise QgsProcessingException("Could not add industrial solar result field")
        layer.updateFields()
        output_index = layer.fields().indexFromName("solar_pct")
        solar_features = list(solar_layer.getFeatures())
        solar_geometries = {
            feature.id(): feature.geometry() for feature in solar_features
        }
        solar_index = QgsSpatialIndex()
        solar_index.addFeatures(solar_features)
        changes: Dict[int, Dict[int, Any]] = {}
        covered_count = 0
        for feature in layer.getFeatures():
            geometry = feature.geometry()
            intersections: List[QgsGeometry] = []
            for solar_id in solar_index.intersects(geometry.boundingBox()):
                intersection = geometry.intersection(solar_geometries[solar_id])
                if not intersection.isEmpty() and intersection.area() > 0:
                    intersections.append(intersection)
            covered_area = (
                QgsGeometry.unaryUnion(intersections).area() if intersections else 0.0
            )
            percentage = (
                min(100.0, 100.0 * covered_area / geometry.area())
                if geometry.area() > 0
                else 0.0
            )
            if percentage > 0:
                covered_count += 1
            changes[feature.id()] = {output_index: round(percentage, 2)}
        if changes and not provider.changeAttributeValues(changes):
            raise QgsProcessingException("Could not write industrial solar percentages")
        feedback.pushInfo(
            f"Industrial solar overlaps {covered_count:,} final polygons"
        )
        return layer

    def _carve_hydrography(
        self,
        fields,
        hydrography_exclusion,
        minimum_acres: float,
        context,
        feedback,
    ):
        """Carve hydrography from already non-overlapping field geometry."""

        if hydrography_exclusion is None:
            return fields
        carved = self._run(
            "native:difference",
            {
                "INPUT": fields,
                "OVERLAY": hydrography_exclusion,
                "OUTPUT": self._temporary_gpkg("fields_with_hydrography_carved"),
            },
            context,
            feedback,
        )
        carved = self._run(
            "native:multiparttosingleparts",
            {
                "INPUT": carved,
                "OUTPUT": self._temporary_gpkg(
                    "singlepart_fields_with_hydrography_carved"
                ),
            },
            context,
            feedback,
        )
        carved = self._run(
            "native:fixgeometries",
            {
                "INPUT": carved,
                "METHOD": 0,
                "OUTPUT": self._temporary_gpkg(
                    "fixed_fields_with_hydrography_carved"
                ),
            },
            context,
            feedback,
        )
        return self._run(
            "native:extractbyexpression",
            {
                "INPUT": carved,
                "EXPRESSION": f"$area >= {minimum_acres * SQUARE_METERS_PER_ACRE:.6f}",
                "OUTPUT": self._temporary_gpkg(
                    "minimum_area_fields_with_hydrography_carved"
                ),
            },
            context,
            feedback,
        )

    def _build_agricultural_units(
        self,
        csb,
        refiners: Sequence[Tuple[Any, str]],
        cultivated_csb,
        minimum_area_acres: float,
        context,
        feedback,
    ):
        """Select CLU/FTW fields using CSB as agricultural evidence.

        Polygon intersection transferred CSB's raster stair-steps onto otherwise
        clean CLU boundaries and produced fragile, very slow overlay geometries.
        Instead, a refiner polygon is accepted when its guaranteed-inside point
        falls on CSB land. The complete source polygon is retained. Refiners are
        applied in priority order (CLU, then FTW), and lower-priority interior
        points already covered by an accepted polygon are removed.
        """

        self._boundary_sources_used = []

        segments: List[Any] = []
        accepted_coverage: Optional[Any] = None
        for refiner, source_name in refiners:
            indexed_refiner = self._run(
                "native:fieldcalculator",
                {
                    "INPUT": refiner,
                    "FIELD_NAME": "_ref_id",
                    "FIELD_TYPE": 1,
                    "FIELD_LENGTH": 10,
                    "FIELD_PRECISION": 0,
                    "FORMULA": "$id",
                    "OUTPUT": self._temporary_gpkg(
                        f"{source_name}_indexed_refiner"
                    ),
                },
                context,
                feedback,
            )
            interior_points = self._run(
                "native:pointonsurface",
                {
                    "INPUT": indexed_refiner,
                    "ALL_PARTS": False,
                    "OUTPUT": self._temporary_gpkg(
                        f"{source_name}_interior_points"
                    ),
                },
                context,
                feedback,
            )
            supported_points = self._run(
                "native:extractbylocation",
                {
                    "INPUT": interior_points,
                    "PREDICATE": [0],
                    "INTERSECT": csb,
                    "OUTPUT": self._temporary_gpkg(
                        f"{source_name}_csb_supported_points"
                    ),
                },
                context,
                feedback,
            )
            if accepted_coverage is not None:
                supported_points = self._run(
                    "native:difference",
                    {
                        "INPUT": supported_points,
                        "OVERLAY": accepted_coverage,
                        "OUTPUT": self._temporary_gpkg(
                            f"{source_name}_remaining_points"
                        ),
                    },
                    context,
                    feedback,
                )
            points_layer = self._as_layer(
                supported_points, context, f"{source_name} CSB-supported points"
            )
            if points_layer.featureCount() == 0:
                feedback.pushInfo(
                    f"{source_name} has no remaining polygons supported by CSB evidence"
                )
                continue
            selected_ids = sorted(
                {
                    int(feature["_ref_id"])
                    for feature in points_layer.getFeatures()
                }
            )
            id_expression = '"_ref_id" IN (' + ",".join(
                str(value) for value in selected_ids
            ) + ")"
            selected = self._run(
                "native:extractbyexpression",
                {
                    "INPUT": indexed_refiner,
                    "EXPRESSION": id_expression,
                    "OUTPUT": self._temporary_gpkg(
                        f"{source_name}_supported_fields"
                    ),
                },
                context,
                feedback,
            )
            selected = self._run(
                "native:deletecolumn",
                {
                    "INPUT": selected,
                    "COLUMN": ["_ref_id"],
                    "OUTPUT": self._temporary_gpkg(
                        f"{source_name}_supported_fields_clean"
                    ),
                },
                context,
                feedback,
            )
            if accepted_coverage is not None:
                selected = self._run(
                    "native:difference",
                    {
                        "INPUT": selected,
                        "OVERLAY": accepted_coverage,
                        "OUTPUT": self._temporary_gpkg(
                            f"{source_name}_outside_higher_priority"
                        ),
                    },
                    context,
                    feedback,
                )
                selected = self._run(
                    "native:multiparttosingleparts",
                    {
                        "INPUT": selected,
                        "OUTPUT": self._temporary_gpkg(
                            f"{source_name}_outside_higher_priority_singlepart"
                        ),
                    },
                    context,
                    feedback,
                )
                selected = self._run(
                    "native:fixgeometries",
                    {
                        "INPUT": selected,
                        "METHOD": 0,
                        "OUTPUT": self._temporary_gpkg(
                            f"{source_name}_outside_higher_priority_fixed"
                        ),
                    },
                    context,
                    feedback,
                )
                selected = self._run(
                    "native:extractbyexpression",
                    {
                        "INPUT": selected,
                        "EXPRESSION": (
                            f"$area >= {minimum_area_acres * SQUARE_METERS_PER_ACRE:.6f}"
                        ),
                        "OUTPUT": self._temporary_gpkg(
                            f"{source_name}_outside_higher_priority_polygonal"
                        ),
                    },
                    context,
                    feedback,
                )
            if source_name == "FTW":
                # FTW is derived from imagery/model pixels and can contain long
                # staircase edges even when the polygon is much larger than the
                # minimum-area threshold. Generalize only accepted FTW geometry;
                # CLU and parcel geometry remains untouched and the HTML review
                # still exposes the unmodified FTW source for comparison.
                selected = self._run(
                    "native:simplifygeometries",
                    {
                        "INPUT": selected,
                        "METHOD": 0,
                        "TOLERANCE": 10.0,
                        "OUTPUT": self._temporary_gpkg(
                            "FTW_supported_fields_generalized"
                        ),
                    },
                    context,
                    feedback,
                )
                selected = self._run(
                    "native:fixgeometries",
                    {
                        "INPUT": selected,
                        "METHOD": 0,
                        "OUTPUT": self._temporary_gpkg(
                            "FTW_supported_fields_generalized_fixed"
                        ),
                    },
                    context,
                    feedback,
                )
                feedback.pushInfo(
                    "FTW: generalized accepted boundaries with a 10-meter "
                    "tolerance to reduce pixel stair-steps"
                )
            selected_layer = self._as_layer(
                selected, context, f"{source_name} supported fields"
            )
            feedback.pushInfo(
                f"{source_name}: retained {selected_layer.featureCount():,} "
                "polygons/pieces whose source interior point is supported by CSB"
            )
            attributed = self._with_ag_source(
                selected, source_name, context, feedback
            )
            segments.append(attributed)
            self._boundary_sources_used.append(source_name)
            if len(segments) == 1:
                accepted_coverage = attributed
            else:
                accepted_coverage = self._run(
                    "native:mergevectorlayers",
                    {
                        "LAYERS": segments,
                        "CRS": WORKING_CRS,
                        "OUTPUT": self._temporary_gpkg("accepted_refiner_coverage"),
                    },
                    context,
                    feedback,
                )

        if cultivated_csb is not None:
            csb_gaps = cultivated_csb
            if accepted_coverage is not None:
                csb_gaps = self._run(
                    "native:difference",
                    {
                        "INPUT": cultivated_csb,
                        "OVERLAY": accepted_coverage,
                        "OUTPUT": self._temporary_gpkg("remaining_csb_gaps"),
                    },
                    context,
                    feedback,
                )
            csb_gaps = self._run(
                "native:multiparttosingleparts",
                {
                    "INPUT": csb_gaps,
                    "OUTPUT": self._temporary_gpkg("singlepart_csb_gaps"),
                },
                context,
                feedback,
            )
            # A modest one-third-cell simplification reduces the stair-step effect
            # while retaining CSB as the boundary source for genuinely missing fields.
            csb_gaps = self._run(
                "native:simplifygeometries",
                {
                    "INPUT": csb_gaps,
                    "METHOD": 0,
                    "TOLERANCE": 10.0,
                    "OUTPUT": self._temporary_gpkg("generalized_csb_gaps"),
                },
                context,
                feedback,
            )
            csb_gaps = self._run(
                "native:fixgeometries",
                {
                    "INPUT": csb_gaps,
                    "METHOD": 0,
                    "OUTPUT": self._temporary_gpkg("fixed_csb_gaps"),
                },
                context,
                feedback,
            )
            csb_gap_layer = self._as_layer(csb_gaps, context, "cultivated CSB gaps")
            if csb_gap_layer.featureCount() > 0:
                segments.append(
                    self._with_ag_source(csb_gaps, "CSB", context, feedback)
                )
                self._boundary_sources_used.append("CSB")

        if not segments:
            if cultivated_csb is not None:
                raise QgsProcessingException(
                    "No field polygons met the Cultivated Layer threshold. "
                    "Confirm the detected raster is the USDA Cultivated Layer "
                    "(1 = Non-Cultivated, 2 = Cultivated), or lower the minimum "
                    "cultivated percentage."
                )
            feedback.pushWarning(
                "No enabled refiner polygons were supported by CSB. Falling back "
                "to raw CSB geometry."
            )
            self._boundary_sources_used = ["CSB"]
            return self._with_ag_source(csb, "CSB", context, feedback)
        if len(segments) == 1:
            fields = segments[0]
        else:
            fields = self._run(
                "native:mergevectorlayers",
                {
                    "LAYERS": segments,
                    "CRS": WORKING_CRS,
                    "OUTPUT": self._temporary_gpkg("agricultural_units"),
                },
                context,
                feedback,
            )
        # Repair once after selection, without clipping the clean refiner edges
        # back to the raster-derived CSB outline.
        fixed_fields = self._run(
            "native:fixgeometries",
            {
                "INPUT": fields,
                "METHOD": 0,
                "OUTPUT": self._temporary_gpkg("agricultural_units_fixed"),
            },
            context,
            feedback,
        )
        return self._run(
            "native:extractbyexpression",
            {
                "INPUT": fixed_fields,
                "EXPRESSION": "$area > 0",
                "OUTPUT": self._temporary_gpkg("polygonal_agricultural_units"),
            },
            context,
            feedback,
        )

    def _export_review_javascript(
        self,
        source,
        destination: Path,
        variable_name: str,
        property_names: Sequence[str],
        simplification_tolerance: float,
        context,
        feedback,
    ) -> int:
        """Write simplified EPSG:4326 GeoJSON as JavaScript for file:// use."""

        simplified = source
        if simplification_tolerance > 0:
            simplified = self._run(
                "native:simplifygeometries",
                {
                    "INPUT": source,
                    "METHOD": 0,
                    "TOLERANCE": simplification_tolerance,
                    "OUTPUT": self._temporary_gpkg(
                        f"review_{variable_name}_simplified"
                    ),
                },
                context,
                feedback,
            )
        web_source = self._run(
            "native:reprojectlayer",
            {
                "INPUT": simplified,
                "TARGET_CRS": QgsCoordinateReferenceSystem("EPSG:4326"),
                "OUTPUT": self._temporary_gpkg(f"review_{variable_name}_4326"),
            },
            context,
            feedback,
        )
        layer = self._as_layer(
            web_source, context, f"{variable_name} HTML review data"
        )
        available_fields = set(layer.fields().names())
        exported = 0
        with destination.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(
                "window.FIELD_BOUNDARY_REVIEW = "
                "window.FIELD_BOUNDARY_REVIEW || {};\n"
            )
            stream.write(
                f"window.FIELD_BOUNDARY_REVIEW.{variable_name} = "
                '{"type":"FeatureCollection","features":[\n'
            )
            first = True
            for feature in layer.getFeatures():
                geometry = feature.geometry()
                if geometry is None or geometry.isEmpty():
                    continue
                properties: Dict[str, Any] = {}
                for field_name in property_names:
                    if field_name not in available_fields:
                        continue
                    value = feature[field_name]
                    if value is None or value == NULL:
                        properties[field_name] = None
                    elif field_name == "acres" or field_name in {"irr_pct", "solar_pct"} or field_name.endswith("_pct1") or field_name.endswith("_pct2") or field_name.endswith("_pct3"):
                        try:
                            properties[field_name] = round(
                                float(value), 3 if field_name == "acres" else 2
                            )
                        except (TypeError, ValueError):
                            properties[field_name] = None
                    else:
                        properties[field_name] = str(value)
                feature_json = (
                    '{"type":"Feature","properties":'
                    + json.dumps(properties, ensure_ascii=False, separators=(",", ":"))
                    + ',"geometry":'
                    + geometry.asJson(6)
                    + "}"
                )
                if not first:
                    stream.write(",\n")
                stream.write(feature_json)
                first = False
                exported += 1
            stream.write("\n]};\n")
        return exported

    def _export_review_raster(
        self,
        source: QgsRasterLayer,
        destination: Path,
        final_fields,
        raster_kind: str,
        context,
        feedback,
    ) -> Optional[Dict[str, Any]]:
        """Create a styled, transparent county PNG for the local HTML review."""

        try:
            final_layer = self._as_layer(
                final_fields, context, "fields for cultivated review extent"
            )
            transform = QgsCoordinateTransform(
                final_layer.crs(),
                QgsCoordinateReferenceSystem("EPSG:4326"),
                context.transformContext(),
            )
            source_extent = final_layer.extent()
            extent = transform.transformBoundingBox(source_extent)
            if extent.isEmpty():
                return None
            nominal_cell = 10.0 if raster_kind.startswith("cdl") else 30.0
            # Cap browser review images while keeping nearest-neighbor class edges.
            width = min(4096, max(1, math.ceil(source_extent.width() / nominal_cell)))
            height = min(4096, max(1, math.ceil(source_extent.height() / nominal_cell)))
            temporary_tif = QgsProcessingUtils.generateTempFilename(
                f"{raster_kind}_review_4326.tif"
            )
            warped = gdal.Warp(
                temporary_tif,
                source.source().split("|", 1)[0],
                format="GTiff",
                srcSRS=source.crs().toWkt(),
                dstSRS="EPSG:4326",
                outputBounds=(
                    extent.xMinimum(),
                    extent.yMinimum(),
                    extent.xMaximum(),
                    extent.yMaximum(),
                ),
                width=width,
                height=height,
                resampleAlg="near",
                dstNodata=0,
                multithread=True,
                creationOptions=["TILED=YES", "COMPRESS=DEFLATE"],
            )
            if warped is None:
                raise RuntimeError("GDAL could not create the county raster subset")
            band = warped.GetRasterBand(1)
            colors = gdal.ColorTable()
            if raster_kind == "cultivated":
                colors.SetColorEntry(0, (0, 0, 0, 0))
                colors.SetColorEntry(1, (0, 0, 0, 0))
                colors.SetColorEntry(2, (38, 190, 85, 150))
            elif raster_kind.startswith("cdl"):
                dataset = gdal.Open(source.source().split("|", 1)[0], gdal.GA_ReadOnly)
                source_colors = (
                    dataset.GetRasterBand(1).GetRasterColorTable()
                    if dataset is not None
                    else None
                )
                if source_colors is not None:
                    for index in range(source_colors.GetCount()):
                        red, green, blue, alpha = source_colors.GetColorEntry(index)
                        colors.SetColorEntry(
                            index,
                            (red, green, blue, 0 if index == 0 else min(alpha, 165)),
                        )
                else:
                    colors.SetColorEntry(0, (0, 0, 0, 0))
                    colors.SetColorEntry(1, (255, 212, 0, 165))
                    colors.SetColorEntry(5, (38, 115, 0, 165))
                dataset = None
            else:
                source_label = f"{source.name()} {source.source()}".lower()
                if "lgrip30" in source_label and "l3" in source_label:
                    colors.SetColorEntry(0, (42, 125, 190, 100))
                    colors.SetColorEntry(1, (0, 0, 0, 0))
                    colors.SetColorEntry(2, (0, 138, 255, 185))
                    colors.SetColorEntry(3, (250, 196, 35, 135))
                else:
                    colors.SetColorEntry(0, (0, 0, 0, 0))
                    colors.SetColorEntry(1, (0, 138, 255, 185))
                    colors.SetColorEntry(255, (0, 0, 0, 0))
            band.SetRasterColorTable(colors)
            band.SetRasterColorInterpretation(gdal.GCI_PaletteIndex)
            band.SetNoDataValue(0)
            band.FlushCache()
            translated = gdal.Translate(str(destination), warped, format="PNG")
            translated = None
            warped = None
            if not destination.is_file() or destination.stat().st_size == 0:
                raise RuntimeError("GDAL did not write the cultivated review PNG")
            return {
                "url": f"field_boundary_review_data/{destination.name}",
                "bounds": [
                    [extent.yMinimum(), extent.xMinimum()],
                    [extent.yMaximum(), extent.xMaximum()],
                ],
            }
        except Exception as error:
            feedback.pushWarning(
                f"Could not add {raster_kind} to the HTML review: "
                f"{error}"
            )
            return None

    def _create_review_html(
        self,
        review_sources: Dict[str, Any],
        final_fields,
        final_fields_no_hydro,
        output_folder: Path,
        state: Dict[str, Any],
        county: Dict[str, Any],
        context,
        feedback,
    ) -> Tuple[Path, Path, Dict[str, int]]:
        """Create the Gemini-specified local-data Leaflet swipe review."""

        review_path = output_folder / "field_boundary_review.html"
        data_folder = output_folder / "field_boundary_review_data"
        data_folder.mkdir()
        feedback.pushInfo("Creating interactive HTML boundary review")
        final_properties = (
            "field_id", "ag_source", "cult_pct", "acres", "irr_pct", "solar_pct",
            "cdl25_crop1", "cdl25_pct1", "cdl25_crop2", "cdl25_pct2",
            "cdl25_crop3", "cdl25_pct3", "cdl24_crop1", "cdl24_pct1",
            "cdl24_crop2", "cdl24_pct2", "cdl24_crop3", "cdl24_pct3",
        )
        review_definitions = (
            ("csb", "csb.js", "csb", (), 1.0, review_sources.get("csb")),
            ("clu", "clu.js", "clu", (), 1.0, review_sources.get("clu")),
            ("ftw", "ftw.js", "ftw", (), 1.0, review_sources.get("ftw")),
            (
                "hydrography",
                "hydrography.js",
                "hydrography",
                (),
                1.0,
                review_sources.get("hydrography"),
            ),
            (
                "roads",
                "roads.js",
                "roads",
                (),
                1.0,
                review_sources.get("roads"),
            ),
            (
                "wind_turbines",
                "wind_turbines.js",
                "windTurbines",
                (),
                0.0,
                review_sources.get("wind_turbines"),
            ),
            (
                "solar",
                "solar.js",
                "solar",
                (),
                0.5,
                review_sources.get("solar"),
            ),
            (
                "turbine_driveways",
                "turbine_driveways.js",
                "turbineDriveways",
                ("confidence", "source", "highway", "service", "name", "turbines", "length_m"),
                0.0,
                review_sources.get("turbine_driveways"),
            ),
            (
                "parcels",
                "parcels.js",
                "parcels",
                (),
                1.0,
                review_sources.get("parcels"),
            ),
            (
                "final_fields_hydro_carved",
                "final_fields_hydro_carved.js",
                "finalFieldsHydroCarved",
                final_properties,
                0.0,
                final_fields,
            ),
            (
                "final_fields_no_hydro",
                "final_fields_no_hydro.js",
                "finalFieldsNoHydro",
                final_properties,
                0.0,
                final_fields_no_hydro,
            ),
        )
        review_counts: Dict[str, int] = {}
        for (
            count_key,
            filename,
            variable_name,
            properties,
            simplification_tolerance,
            source,
        ) in review_definitions:
            destination = data_folder / filename
            if source is None:
                destination.write_text(
                    "window.FIELD_BOUNDARY_REVIEW = "
                    "window.FIELD_BOUNDARY_REVIEW || {};\n"
                    f"window.FIELD_BOUNDARY_REVIEW.{variable_name} = "
                    '{"type":"FeatureCollection","features":[]};\n',
                    encoding="utf-8",
                )
                review_counts[count_key] = 0
                continue
            review_counts[count_key] = self._export_review_javascript(
                source,
                destination,
                variable_name,
                properties,
                simplification_tolerance,
                context,
                feedback,
            )
        cultivated_review = None
        cultivated_source = review_sources.get("cultivated")
        if cultivated_source is not None:
            cultivated_review = self._export_review_raster(
                cultivated_source,
                data_folder / "cultivated.png",
                final_fields,
                "cultivated",
                context,
                feedback,
            )
        review_counts["cultivated_layer"] = 1 if cultivated_review else 0
        raster_reviews: Dict[str, Optional[Dict[str, Any]]] = {}
        for review_key, filename, raster_kind in (
            ("cdl_2025", "cdl_2025.png", "cdl_2025"),
            ("cdl_2024", "cdl_2024.png", "cdl_2024"),
            ("irrigation", "irrigation.png", "irrigation"),
        ):
            raster_source = review_sources.get(review_key)
            raster_reviews[review_key] = (
                self._export_review_raster(
                    raster_source,
                    data_folder / filename,
                    final_fields,
                    raster_kind,
                    context,
                    feedback,
                )
                if raster_source is not None
                else None
            )
            review_counts[f"{review_key}_raster"] = (
                1 if raster_reviews[review_key] else 0
            )
        csb_count = review_counts["csb"]
        clu_count = review_counts["clu"]
        ftw_count = review_counts["ftw"]
        parcel_count = review_counts["parcels"]
        hydrography_count = review_counts["hydrography"]
        road_count = review_counts["roads"]
        wind_turbine_count = review_counts["wind_turbines"]
        solar_count = review_counts["solar"]
        turbine_driveway_count = review_counts["turbine_driveways"]
        final_count = review_counts["final_fields_hydro_carved"]
        final_no_hydro_count = review_counts["final_fields_no_hydro"]
        final_layer = self._as_layer(
            final_fields, context, "completed fields for HTML review summary"
        )
        total_acres = 0.0
        if "acres" in final_layer.fields().names():
            for feature in final_layer.getFeatures():
                try:
                    total_acres += float(feature["acres"] or 0.0)
                except (TypeError, ValueError):
                    continue

        title = html.escape(
            f"{county['name']}, {state['name']} field boundary review"
        )
        location = html.escape(f"{county['name']}, {state['name']}")
        source_text = html.escape(", ".join(self._boundary_sources_used))
        created_text = html.escape(
            datetime.now().astimezone().isoformat(timespec="seconds")
        )
        cultivated_review_json = json.dumps(cultivated_review, separators=(",", ":"))
        cdl_2025_review_json = json.dumps(
            raster_reviews["cdl_2025"], separators=(",", ":")
        )
        cdl_2024_review_json = json.dumps(
            raster_reviews["cdl_2024"], separators=(",", ":")
        )
        irrigation_review_json = json.dumps(
            raster_reviews["irrigation"], separators=(",", ":")
        )
        template = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>__TITLE__</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body, #review { height: 100%; margin: 0; }
    body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #172117; }
    #review { position: relative; overflow: hidden; background: #c7cec5; }
    .map { position: absolute; inset: 0; }
    #raw-map { z-index: 1; }
    #final-clip { position: absolute; inset: 0 auto 0 0; width: 50%; overflow: hidden;
      z-index: 2; border-right: 3px solid #fff; box-shadow: 2px 0 8px rgba(0,0,0,.4); }
    #final-map { width: 100vw; height: 100%; }
    #swipe { position: absolute; z-index: 1001; left: 0; top: calc(50% - 24px);
      width: 100%; height: 48px; margin: 0; opacity: .01; cursor: ew-resize; }
    #handle { position: absolute; z-index: 1000; left: 50%; top: 50%;
      width: 44px; height: 44px; transform: translate(-50%, -50%); border-radius: 50%;
      background: #fff; color: #263226; border: 2px solid #263226; display: grid;
      place-items: center; font-size: 24px; font-weight: 700; pointer-events: none;
      box-shadow: 0 2px 10px rgba(0,0,0,.45); }
    .panel { position: absolute; z-index: 1100; right: 14px; top: 14px; width: min(340px, calc(100% - 72px));
      padding: 14px 16px; border-radius: 9px; background: rgba(255,255,255,.94);
      box-shadow: 0 2px 14px rgba(0,0,0,.32); }
    .panel-header { display: flex; align-items: flex-start; gap: 8px; }
    .panel h1 { flex: 1; margin: 0 0 5px; font-size: 18px; }
    .panel p { margin: 5px 0; font-size: 13px; line-height: 1.35; }
    .panel.collapsed { width: auto; max-width: calc(100% - 72px); }
    .panel.collapsed .panel-content { display: none; }
    #panel-toggle { flex: 0 0 auto; min-width: 34px; padding: 3px 7px;
      font-size: 17px; line-height: 1.1; }
    .stats { display: grid; grid-template-columns: 1fr 1fr; gap: 7px; margin: 10px 0; }
    .stat { padding: 7px 9px; border-radius: 6px; background: #edf1eb; font-size: 12px; }
    .stat strong { display: block; font-size: 17px; }
    .layer-control { position: absolute; z-index: 1100; bottom: 28px; padding: 7px 9px;
      border-radius: 7px; background: rgba(20,25,20,.86); color: #fff; font-size: 11px;
      font-weight: 700; box-shadow: 0 2px 8px rgba(0,0,0,.3); }
    .layer-control label { display: block; margin-bottom: 3px; letter-spacing: .08em; }
    .layer-control select { min-width: 130px; border: 2px solid var(--layer-color, #fff);
      border-radius: 5px; padding: 5px 7px; background: #fff; color: #172117;
      font: 600 12px system-ui, -apple-system, "Segoe UI", sans-serif; cursor: pointer; }
    .layer-control option:disabled { color: #8a918a; }
    #left-control { left: 12px; } #right-control { right: 12px; }
    .reference-control { position: absolute; z-index: 1100; left: 14px; top: 82px;
      padding: 9px 11px; border-radius: 7px; background: rgba(20,25,20,.86);
      color: #fff; font-size: 11px; font-weight: 700; box-shadow: 0 2px 8px rgba(0,0,0,.3); }
    .reference-control legend { padding: 0 3px; letter-spacing: .06em; }
    .reference-control label { display: block; margin: 4px 0; cursor: pointer; }
    .reference-control input { vertical-align: -1px; }
    .reference-control select { display: block; width: 100%; margin: 4px 0 8px;
      border: 0; border-radius: 4px; padding: 5px; font: 600 11px system-ui, sans-serif; }
    .control-heading { margin: 7px 0 3px; padding-top: 6px; border-top: 1px solid #879087;
      letter-spacing: .06em; }
    #notice { position: absolute; z-index: 1200; left: 50%; top: 14px; transform: translateX(-50%);
      padding: 9px 12px; border-radius: 6px; background: #fff4cf; box-shadow: 0 2px 10px rgba(0,0,0,.25);
      font-size: 13px; display: none; }
    button { border: 1px solid #657365; border-radius: 5px; padding: 6px 9px; background: #fff;
      color: #263226; cursor: pointer; font-weight: 600; }
    .leaflet-container { background: #c7cec5; }
    .cultivated-grid { image-rendering: pixelated; image-rendering: crisp-edges; }
    @media (max-width: 640px) { .panel { top: 8px; right: 8px; padding: 10px 12px; }
      .panel .detail { display: none; } }
  </style>
</head>
<body>
  <div id="review">
    <div id="raw-map" class="map" aria-label="Raw Crop Sequence Boundaries map"></div>
    <div id="final-clip"><div id="final-map" class="map" aria-label="Final field boundaries map"></div></div>
    <input id="swipe" type="range" min="0" max="100" value="50" aria-label="Move boundary comparison divider">
    <div id="handle" aria-hidden="true">&#8596;</div>
    <div id="left-control" class="layer-control">
      <label for="left-layer">LEFT LAYER</label>
      <select id="left-layer">
        <option value="finalFieldsHydroCarved" selected>Final - Hydro Carved</option>
        <option value="finalFieldsNoHydro">Final - No Hydro Carving</option>
        <option value="cultivated">Cultivated Layer</option>
        <option value="cdl2025">2025 CDL</option>
        <option value="cdl2024">2024 CDL</option>
        <option value="irrigation">Irrigation</option>
        <option value="clu">CLU</option>
        <option value="ftw">FTW</option>
        <option value="csb">Raw CSB</option>
        <option value="parcels">Parcels</option>
      </select>
    </div>
    <div id="right-control" class="layer-control">
      <label for="right-layer">RIGHT LAYER</label>
      <select id="right-layer">
        <option value="finalFieldsHydroCarved">Final - Hydro Carved</option>
        <option value="finalFieldsNoHydro" selected>Final - No Hydro Carving</option>
        <option value="cultivated">Cultivated Layer</option>
        <option value="cdl2025">2025 CDL</option>
        <option value="cdl2024">2024 CDL</option>
        <option value="irrigation">Irrigation</option>
        <option value="clu">CLU</option>
        <option value="ftw">FTW</option>
        <option value="csb">Raw CSB</option>
        <option value="parcels">Parcels</option>
      </select>
    </div>
    <fieldset id="reference-control" class="reference-control">
      <legend>MAP OPTIONS</legend>
      <label for="basemap-select">BASEMAP</label>
      <select id="basemap-select">
        <option value="hybrid" selected>Hybrid</option>
        <option value="satellite">Satellite</option>
        <option value="streets">Streets</option>
      </select>
      <div class="control-heading">REFERENCE OVERLAYS</div>
      <label><input type="checkbox" name="reference-overlay" value="hydrography"> Hydrography</label>
      <label><input type="checkbox" name="reference-overlay" value="roads"> TIGER Roads</label>
      <label><input type="checkbox" name="reference-overlay" value="wind_turbines"> Wind Turbines</label>
      <label><input type="checkbox" name="reference-overlay" value="solar"> Industrial Solar</label>
      <label><input type="checkbox" name="reference-overlay" value="turbine_driveways"> Turbine Driveways</label>
    </fieldset>
    <div id="notice">The imagery or map library could not load. Connect to the internet and reopen this file.</div>
    <section id="info-panel" class="panel">
      <div class="panel-header">
        <h1>Boundary QA: __LOCATION__</h1>
        <button id="panel-toggle" type="button" aria-expanded="true" aria-controls="panel-content" title="Collapse information">&#8722;</button>
      </div>
      <div id="panel-content" class="panel-content">
      <p>Choose a layer in either corner, then drag the center handle to compare them.</p>
      <div class="stats">
        <div class="stat"><strong>__FINAL_COUNT__</strong>hydro-carved fields</div>
        <div class="stat"><strong>__TOTAL_ACRES__</strong>total acres</div>
      </div>
      <p>Without hydro carving: __FINAL_NO_HYDRO_COUNT__ fields. Reference overlays: __HYDRO_COUNT__ hydrography features, __ROAD_COUNT__ TIGER roads, __WIND_TURBINE_COUNT__ wind turbines, __SOLAR_COUNT__ industrial solar facilities, and __TURBINE_DRIVEWAY_COUNT__ turbine-drive segments.</p>
      <p>Available: __CULTIVATED_COUNT__ Cultivated Layer, __CDL_2025_COUNT__ 2025 CDL, __CDL_2024_COUNT__ 2024 CDL, __IRRIGATION_COUNT__ irrigation, __CSB_COUNT__ CSB, __CLU_COUNT__ CLU, __FTW_COUNT__ FTW, __PARCEL_COUNT__ parcels. Final sources: __SOURCES__.</p>
      <p class="detail">Boundary vectors are local. Raw sources are lightly simplified; Final Fields use exact output geometry. Leaflet and Esri Hybrid imagery require internet access. Click a final field for acreage, 2025/2024 top crops, percent irrigated, and percent industrial solar.</p>
      <p class="detail">Generated __CREATED__. Review against current imagery and local knowledge; this is not a legal survey.</p>
      <button id="reset" type="button">Reset extent</button>
      </div>
    </section>
  </div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script src="field_boundary_review_data/csb.js"></script>
  <script src="field_boundary_review_data/clu.js"></script>
  <script src="field_boundary_review_data/ftw.js"></script>
  <script src="field_boundary_review_data/hydrography.js"></script>
  <script src="field_boundary_review_data/roads.js"></script>
  <script src="field_boundary_review_data/wind_turbines.js"></script>
  <script src="field_boundary_review_data/solar.js"></script>
  <script src="field_boundary_review_data/turbine_driveways.js"></script>
  <script src="field_boundary_review_data/parcels.js"></script>
  <script src="field_boundary_review_data/final_fields_hydro_carved.js"></script>
  <script src="field_boundary_review_data/final_fields_no_hydro.js"></script>
  <script>
  (function () {
    var notice = document.getElementById('notice');
    if (!window.L || !window.FIELD_BOUNDARY_REVIEW) { notice.style.display = 'block'; return; }
    var data = window.FIELD_BOUNDARY_REVIEW;
    var rawMap = L.map('raw-map', { zoomControl: false, attributionControl: false, preferCanvas: true });
    var finalMap = L.map('final-map', { zoomControl: true, preferCanvas: true });
    var imageryUrl = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
    var referenceUrl = 'https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}';
    var streetsUrl = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}';
    var attribution = '&copy; <a href="https://www.esri.com/">Esri</a> and contributors';
    var finalBasemapLayers = [];
    var rawBasemapLayers = [];
    function setBasemap(map, layers, key) {
      layers.forEach(function (layer) { map.removeLayer(layer); });
      layers.length = 0;
      if (key === 'streets') {
        layers.push(L.tileLayer(streetsUrl, { maxZoom: 19, attribution: attribution }).addTo(map));
      } else {
        layers.push(L.tileLayer(imageryUrl, { maxZoom: 19, attribution: attribution }).addTo(map));
        if (key === 'hybrid') {
          layers.push(L.tileLayer(referenceUrl, { maxZoom: 19, attribution: attribution, opacity: .85 }).addTo(map));
        }
      }
    }
    setBasemap(rawMap, rawBasemapLayers, 'hybrid');
    setBasemap(finalMap, finalBasemapLayers, 'hybrid');
    document.getElementById('basemap-select').addEventListener('change', function (event) {
      setBasemap(rawMap, rawBasemapLayers, event.target.value);
      setBasemap(finalMap, finalBasemapLayers, event.target.value);
    });
    var rawCanvas = L.canvas({ padding: .35 });
    var finalCanvas = L.canvas({ padding: .35 });
    var cultivatedReview = __CULTIVATED_REVIEW__;
    var cdl2025Review = __CDL_2025_REVIEW__;
    var cdl2024Review = __CDL_2024_REVIEW__;
    var irrigationReview = __IRRIGATION_REVIEW__;
    var layerConfigs = {
      finalFieldsHydroCarved: { label: 'Final - Hydro Carved', color: '#e31a1c', data: data.finalFieldsHydroCarved,
        style: { color: '#e31a1c', weight: 1.7, opacity: 1, fillColor: '#f03b20', fillOpacity: .16 }, popup: true },
      finalFieldsNoHydro: { label: 'Final - No Hydro Carving', color: '#ff7f00', data: data.finalFieldsNoHydro,
        style: { color: '#ff7f00', weight: 1.7, opacity: 1, fillColor: '#ff7f00', fillOpacity: .12 }, popup: true },
      cultivated: { label: 'Cultivated Layer', color: '#26be55', type: 'raster', data: cultivatedReview },
      cdl2025: { label: '2025 CDL', color: '#ffd400', type: 'raster', data: cdl2025Review, opacity: .68 },
      cdl2024: { label: '2024 CDL', color: '#76b947', type: 'raster', data: cdl2024Review, opacity: .68 },
      irrigation: { label: 'Irrigation', color: '#008aff', type: 'raster', data: irrigationReview, opacity: .72 },
      clu: { label: 'CLU', color: '#ffd92f', data: data.clu,
        style: { color: '#ffd92f', weight: 1.7, opacity: 1, fillColor: '#ffd92f', fillOpacity: .08 } },
      ftw: { label: 'FTW', color: '#33a02c', data: data.ftw,
        style: { color: '#33a02c', weight: 1.6, opacity: 1, fillColor: '#33a02c', fillOpacity: .09 } },
      csb: { label: 'Raw CSB', color: '#2474b5', data: data.csb,
        style: { color: '#2474b5', weight: 1.4, opacity: .95, fillColor: '#2474b5', fillOpacity: .10 } },
      parcels: { label: 'Parcels', color: '#bf5bce', data: data.parcels,
        style: { color: '#bf5bce', weight: 1.2, opacity: .95, fillColor: '#bf5bce', fillOpacity: .03 } }
    };
    function createReviewLayer(map, renderer, key) {
      var config = layerConfigs[key];
      if (config.type === 'raster') {
        return L.imageOverlay(config.data.url, config.data.bounds, {
          opacity: config.opacity || .62, className: 'cultivated-grid', interactive: false
        }).addTo(map);
      }
      function cropLine(properties, year) {
        var values = [];
        for (var rank = 1; rank <= 3; rank += 1) {
          var crop = properties['cdl' + year + '_crop' + rank];
          var pct = properties['cdl' + year + '_pct' + rank];
          if (crop) values.push(crop + ' ' + (pct == null ? '?' : pct + '%'));
        }
        return values.length ? values.join(', ') : 'not available';
      }
      return L.geoJSON(config.data, {
        renderer: renderer,
        style: config.style,
        onEachFeature: config.popup ? function (feature, layer) {
        var p = feature.properties || {};
        layer.bindPopup('<strong>' + (p.field_id || 'Field') + '</strong><br>Source: ' +
          (p.ag_source || 'unknown') + '<br>Acres: ' + (p.acres == null ? 'unknown' : p.acres) +
          '<br>2025 CDL: ' + cropLine(p, '25') + '<br>2024 CDL: ' + cropLine(p, '24') +
          '<br>Irrigated: ' + (p.irr_pct == null ? 'not available' : p.irr_pct + '%') +
          '<br>Industrial solar: ' + (p.solar_pct == null ? 'not available' : p.solar_pct + '%'));
        } : null
      }).addTo(map);
    }
    var referenceConfigs = {
      hydrography: { data: data.hydrography,
        style: { color: '#00d5ff', weight: 2.2, opacity: .95 } },
      roads: { data: data.roads,
        style: { color: '#000000', weight: 2.1, opacity: .95 } },
      wind_turbines: { data: data.windTurbines, point: true,
        style: { radius: 5, color: '#ff00d4', weight: 2, opacity: 1,
          fillColor: '#fff', fillOpacity: .9 } },
      solar: { data: data.solar,
        style: { color: '#6a00a8', weight: 2.2, opacity: 1,
          fillColor: '#f2d600', fillOpacity: .5 } },
      turbine_driveways: { data: data.turbineDriveways,
        style: { color: '#ffff00', weight: 3.0, opacity: 1, dashArray: '7 4' } }
    };
    var leftReferenceLayers = [];
    var rightReferenceLayers = [];
    function referenceAvailable(key) {
      var source = referenceConfigs[key].data;
      return !!(source && source.features && source.features.length);
    }
    function clearReferenceLayers(map, layers) {
      layers.forEach(function (layer) { map.removeLayer(layer); });
      layers.length = 0;
    }
    function addReferenceLayer(map, renderer, layers, key) {
      if (!referenceAvailable(key)) return;
      var config = referenceConfigs[key];
      layers.push(L.geoJSON(config.data, {
        renderer: renderer, style: config.style,
        pointToLayer: config.point ? function (feature, latlng) {
          return L.circleMarker(latlng, config.style);
        } : undefined,
        interactive: false
      }).addTo(map));
    }
    function refreshReferenceOverlays() {
      clearReferenceLayers(finalMap, leftReferenceLayers);
      clearReferenceLayers(rawMap, rightReferenceLayers);
      var keys = [];
      Array.prototype.forEach.call(
        document.querySelectorAll('input[name="reference-overlay"]'),
        function (checkbox) { if (checkbox.checked) keys.push(checkbox.value); }
      );
      keys.forEach(function (key) {
        addReferenceLayer(finalMap, finalCanvas, leftReferenceLayers, key);
        addReferenceLayer(rawMap, rawCanvas, rightReferenceLayers, key);
      });
    }
    Array.prototype.forEach.call(
      document.querySelectorAll('input[name="reference-overlay"]'),
      function (checkbox) {
        checkbox.disabled = !referenceAvailable(checkbox.value);
        checkbox.addEventListener('change', refreshReferenceOverlays);
      }
    );
    var leftSelect = document.getElementById('left-layer');
    var rightSelect = document.getElementById('right-layer');
    [leftSelect, rightSelect].forEach(function (select) {
      Array.prototype.forEach.call(select.options, function (option) {
        var config = layerConfigs[option.value];
        var source = config.data;
        option.disabled = config.type === 'raster'
          ? !source || !source.url || !source.bounds
          : !source || !source.features || source.features.length === 0;
        if (option.disabled) option.textContent += ' (not available)';
      });
    });
    var leftLayer = createReviewLayer(finalMap, finalCanvas, leftSelect.value);
    var rightLayer = createReviewLayer(rawMap, rawCanvas, rightSelect.value);
    function replaceReviewLayer(side, key) {
      var isLeft = side === 'left';
      var map = isLeft ? finalMap : rawMap;
      var renderer = isLeft ? finalCanvas : rawCanvas;
      var current = isLeft ? leftLayer : rightLayer;
      if (current) map.removeLayer(current);
      var replacement = createReviewLayer(map, renderer, key);
      if (isLeft) leftLayer = replacement; else rightLayer = replacement;
      (isLeft ? leftReferenceLayers : rightReferenceLayers).forEach(
        function (layer) { if (layer.bringToFront) layer.bringToFront(); }
      );
      document.getElementById(side + '-control').style.setProperty('--layer-color', layerConfigs[key].color);
      map.getContainer().setAttribute('aria-label', layerConfigs[key].label + ' map');
    }
    document.getElementById('left-control').style.setProperty('--layer-color', layerConfigs[leftSelect.value].color);
    document.getElementById('right-control').style.setProperty('--layer-color', layerConfigs[rightSelect.value].color);
    leftSelect.addEventListener('change', function () { replaceReviewLayer('left', leftSelect.value); });
    rightSelect.addEventListener('change', function () { replaceReviewLayer('right', rightSelect.value); });
    refreshReferenceOverlays();
    var syncing = false;
    function mirror(from, to) {
      if (syncing) return;
      syncing = true;
      to.setView(from.getCenter(), from.getZoom(), { animate: false });
      syncing = false;
    }
    rawMap.on('move zoom', function () { mirror(rawMap, finalMap); });
    finalMap.on('move zoom', function () { mirror(finalMap, rawMap); });
    var reviewBounds = leftLayer.getBounds().isValid() ? leftLayer.getBounds() : rightLayer.getBounds();
    function resetExtent() {
      if (reviewBounds.isValid()) finalMap.fitBounds(reviewBounds, { padding: [24, 24], animate: false });
      else finalMap.setView([39.8, -86.1], 7);
      mirror(finalMap, rawMap);
    }
    resetExtent();
    var slider = document.getElementById('swipe');
    var clip = document.getElementById('final-clip');
    var handle = document.getElementById('handle');
    slider.addEventListener('input', function () {
      clip.style.width = slider.value + '%';
      handle.style.left = slider.value + '%';
    });
    document.getElementById('reset').addEventListener('click', resetExtent);
    document.getElementById('panel-toggle').addEventListener('click', function () {
      var panel = document.getElementById('info-panel');
      var collapsed = panel.classList.toggle('collapsed');
      this.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      this.setAttribute('title', collapsed ? 'Expand information' : 'Collapse information');
      this.innerHTML = collapsed ? '&#43;' : '&#8722;';
    });
    window.addEventListener('resize', function () { rawMap.invalidateSize(false); finalMap.invalidateSize(false); });
  }());
  </script>
</body>
</html>
"""
        replacements = {
            "__TITLE__": title,
            "__LOCATION__": location,
            "__FINAL_COUNT__": f"{final_count:,}",
            "__FINAL_NO_HYDRO_COUNT__": f"{final_no_hydro_count:,}",
            "__TOTAL_ACRES__": f"{total_acres:,.1f}",
            "__SOURCES__": source_text,
            "__CSB_COUNT__": f"{csb_count:,}",
            "__CULTIVATED_COUNT__": "yes" if cultivated_review else "no",
            "__CDL_2025_COUNT__": "yes" if raster_reviews["cdl_2025"] else "no",
            "__CDL_2024_COUNT__": "yes" if raster_reviews["cdl_2024"] else "no",
            "__IRRIGATION_COUNT__": "yes" if raster_reviews["irrigation"] else "no",
            "__CLU_COUNT__": f"{clu_count:,}" if clu_count else "no",
            "__FTW_COUNT__": f"{ftw_count:,}" if ftw_count else "no",
            "__PARCEL_COUNT__": f"{parcel_count:,}" if parcel_count else "no",
            "__HYDRO_COUNT__": (
                f"{hydrography_count:,}" if hydrography_count else "no"
            ),
            "__ROAD_COUNT__": f"{road_count:,}" if road_count else "no",
            "__WIND_TURBINE_COUNT__": (
                f"{wind_turbine_count:,}" if wind_turbine_count else "no"
            ),
            "__SOLAR_COUNT__": f"{solar_count:,}" if solar_count else "no",
            "__TURBINE_DRIVEWAY_COUNT__": (
                f"{turbine_driveway_count:,}" if turbine_driveway_count else "no"
            ),
            "__CREATED__": created_text,
            "__CULTIVATED_REVIEW__": cultivated_review_json,
            "__CDL_2025_REVIEW__": cdl_2025_review_json,
            "__CDL_2024_REVIEW__": cdl_2024_review_json,
            "__IRRIGATION_REVIEW__": irrigation_review_json,
        }
        for marker, value in replacements.items():
            template = template.replace(marker, value)
        review_path.write_text(template, encoding="utf-8")
        feedback.pushInfo(f"Interactive HTML review: {review_path}")
        return review_path, data_folder, review_counts

    @staticmethod
    def _new_output_folder(folder: Path, state_name: str, county_name: str) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"{safe_name(state_name)}_{safe_name(county_name)}_{timestamp}"
        candidate = folder / base_name
        suffix = 2
        while candidate.exists():
            candidate = folder / f"{base_name}_{suffix}"
            suffix += 1
        candidate.mkdir(parents=False)
        return candidate

    def processAlgorithm(self, parameters, context, feedback):
        if Qgis.QGIS_VERSION_INT < MINIMUM_QGIS_VERSION_INT:
            raise QgsProcessingException(
                f"QGIS {MINIMUM_QGIS_VERSION} or newer is required. "
                f"Detected QGIS {Qgis.QGIS_VERSION}."
            )
        registry = QgsApplication.processingRegistry()
        missing_algorithms = [
            algorithm_id
            for algorithm_id in REQUIRED_ALGORITHMS
            if registry.algorithmById(algorithm_id) is None
        ]
        if missing_algorithms:
            raise QgsProcessingException(
                "Required native Processing algorithms are unavailable: "
                + ", ".join(missing_algorithms)
            )

        state_index = self.parameterAsEnum(parameters, self.STATE, context)
        state = state_for_index(state_index)
        county_fips = self.parameterAsString(parameters, self.COUNTY, context).zfill(5)
        county = county_for_fips(state, county_fips)
        if county is None:
            raise QgsProcessingException(
                f"County FIPS {county_fips} does not belong to {state['name']}. "
                "Select the county again after choosing the state."
            )
        folder_value = self.parameterAsFile(parameters, self.DATA_FOLDER, context)
        source_folder = Path(folder_value).expanduser().resolve()
        if not source_folder.is_dir():
            raise QgsProcessingException(
                f"The selected source-data folder does not exist: {source_folder}"
            )

        feedback.pushInfo(
            f"Running field-layer generator v{SCRIPT_VERSION} for {county['name']}, "
            f"{state['name']} ({county['fips']}) on QGIS {Qgis.QGIS_VERSION}"
        )
        reuse_cache = True
        grouped, inventory_records = self._discover_inputs(
            source_folder, state, county, feedback, reuse_cache
        )
        for required_role in ("aoi", "crop_sequence_boundaries"):
            if not grouped[required_role]:
                raise QgsProcessingException(
                    f"Required {ROLE_LABELS[required_role]} data was not detected in "
                    f"{source_folder}. See DATA_REQUIREMENTS.html for naming guidance."
                )

        output_folder = self._new_output_folder(
            source_folder, state["name"], county["name"]
        )
        output_path = output_folder / "field_boundaries.gpkg"
        output_no_hydro_path = (
            output_folder / "field_boundaries_without_hydrography.gpkg"
        )
        turbine_driveway_path = output_folder / "turbine_driveway_candidates.gpkg"
        inventory_path = output_folder / "input_inventory.json"
        summary_path = output_folder / "run_summary.txt"

        selected_roles = {
            role: (records if role == "roads" else records[:1])
            for role, records in grouped.items()
            if records
        }
        inventory_payload = {
            "tool_version": SCRIPT_VERSION,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "state": state,
            "county": county,
            "source_folder": str(source_folder),
            "output_folder": str(output_folder),
            "selected_roles": selected_roles,
            "all_recognized_layers": inventory_records,
        }
        self._cache_hits = 0
        self._cache_misses = 0
        cache_folder: Optional[Path] = None
        if reuse_cache:
            cache_folder = source_folder / ".field_boundary_cache" / county_fips
            cache_folder.mkdir(parents=True, exist_ok=True)
            feedback.pushInfo(f"County input cache: {cache_folder}")
        aoi = self._prepare_aoi(
            grouped["aoi"][0], state, county, context, feedback
        )
        aoi_fingerprint = self._record_fingerprint(grouped["aoi"][0])
        attribution_rasters: Dict[str, QgsRasterLayer] = {}
        aoi_layer = self._as_layer(aoi, context, "county AOI")
        for raster_role in ("cdl_2025", "cdl_2024", "irrigation"):
            if not grouped[raster_role]:
                continue
            candidate = None
            records = grouped[raster_role]
            if raster_role == "irrigation":
                # A state can require multiple 10-degree LGRIP L3 tiles.
                # Use all highest-priority matching tiles and expose them to
                # Processing as one temporary VRT. This also prevents mixing
                # the preferred LGRIP product with an older local composite.
                best_score = records[0]["score"]
                preferred = [r for r in records if r["score"] == best_score]
                overlapping: List[QgsRasterLayer] = []
                seen_raster_footprints = set()
                for record in preferred:
                    layer = self._raster_from_record(record)
                    if not layer.crs().isValid():
                        continue
                    try:
                        record_transform = QgsCoordinateTransform(
                            aoi_layer.crs(),
                            layer.crs(),
                            context.transformContext(),
                        )
                        record_extent = record_transform.transformBoundingBox(
                            aoi_layer.extent()
                        )
                    except QgsCsException:
                        continue
                    if layer.extent().intersects(record_extent):
                        extent = layer.extent()
                        footprint_key = (
                            layer.crs().authid(),
                            round(extent.xMinimum(), 7),
                            round(extent.yMinimum(), 7),
                            round(extent.xMaximum(), 7),
                            round(extent.yMaximum(), 7),
                            layer.width(),
                            layer.height(),
                        )
                        if footprint_key in seen_raster_footprints:
                            feedback.pushInfo(
                                f"Skipping duplicate irrigation tile: {record['path']}"
                            )
                            continue
                        seen_raster_footprints.add(footprint_key)
                        overlapping.append(layer)
                if not overlapping:
                    continue
                if len(overlapping) == 1:
                    candidate = overlapping[0]
                else:
                    vrt_path = QgsProcessingUtils.generateTempFilename(
                        "county_irrigation_tiles.vrt"
                    )
                    vrt = gdal.BuildVRT(
                        vrt_path,
                        [layer.source().split("|", 1)[0] for layer in overlapping],
                    )
                    if vrt is None:
                        raise QgsProcessingException(
                            "Could not create a county mosaic from the LGRIP tiles"
                        )
                    vrt = None
                    candidate = QgsRasterLayer(
                        vrt_path, "LGRIP30 L3 county tile mosaic", "gdal"
                    )
                    if not candidate.isValid():
                        raise QgsProcessingException(
                            "Could not open the LGRIP county tile mosaic"
                        )
                    feedback.pushInfo(
                        f"Mosaicked {len(overlapping)} LGRIP irrigation tiles"
                    )
            else:
                candidate = self._raster_from_record(records[0])
            if not candidate.crs().isValid():
                feedback.pushWarning(
                    f"{ROLE_LABELS[raster_role]} has no usable CRS; field "
                    "attribution will skip it."
                )
                continue
            try:
                transform = QgsCoordinateTransform(
                    aoi_layer.crs(), candidate.crs(), context.transformContext()
                )
                candidate_aoi = transform.transformBoundingBox(aoi_layer.extent())
            except QgsCsException as error:
                feedback.pushWarning(
                    f"Could not compare {ROLE_LABELS[raster_role]} to the county: "
                    f"{error}"
                )
                continue
            if not candidate.extent().intersects(candidate_aoi):
                feedback.pushWarning(
                    f"{ROLE_LABELS[raster_role]} does not overlap the selected "
                    "county; field attribution will skip it."
                )
                continue
            attribution_rasters[raster_role] = candidate
            feedback.pushInfo(
                f"Enabled final-field attribution from {ROLE_LABELS[raster_role]}"
            )
        self._cultivated_cache_folder = cache_folder
        use_cultivated_filter = True
        minimum_cultivated_percent = self.parameterAsDouble(
            parameters, self.MIN_CULTIVATED_PERCENT, context
        )
        cultivated_raster = None
        review_cultivated_raster = None
        if grouped["cultivated_layer"]:
            candidate_raster = self._raster_from_record(
                grouped["cultivated_layer"][0]
            )
            aoi_layer = self._as_layer(aoi, context, "county AOI")
            if not candidate_raster.crs().isValid():
                feedback.pushWarning(
                    "The detected Cultivated Layer has no valid coordinate system; "
                    "cultivated filtering is disabled."
                )
            else:
                try:
                    transform = QgsCoordinateTransform(
                        aoi_layer.crs(),
                        candidate_raster.crs(),
                        context.transformContext(),
                    )
                    raster_aoi_extent = transform.transformBoundingBox(
                        aoi_layer.extent()
                    )
                except QgsCsException as error:
                    feedback.pushWarning(
                        "Could not compare the Cultivated Layer with the county "
                        f"extent; cultivated filtering is disabled: {error}"
                    )
                else:
                    if candidate_raster.extent().intersects(raster_aoi_extent):
                        review_cultivated_raster = candidate_raster
                        cultivated_raster = candidate_raster
                        feedback.pushInfo(
                            "USDA Cultivated Layer enabled automatically: class 2 "
                            f"will retain polygons at >= {minimum_cultivated_percent:g}% "
                            "cultivated coverage"
                        )
                    else:
                        feedback.pushWarning(
                            "The detected Cultivated Layer does not overlap the "
                            "selected county; filtering and review display are disabled."
                        )
        elif use_cultivated_filter:
            feedback.pushWarning(
                "USDA Cultivated Layer was not detected. Continuing with CSB-only "
                "agricultural evidence; non-cropland rejection and CSB gap recovery "
                "are unavailable."
            )
        csb = self._normalize(
            grouped["crop_sequence_boundaries"][0],
            aoi,
            context,
            feedback,
            "Crop Sequence Boundaries",
            cache_folder,
            aoi_fingerprint,
            required=True,
        )
        self._cultivated_filter_stats = []
        cultivated_csb = None
        if cultivated_raster is not None:
            cultivated_csb = self._filter_by_cultivated_share(
                csb,
                cultivated_raster,
                minimum_cultivated_percent,
                "CSB",
                context,
                feedback,
            )
        review_sources: Dict[str, Any] = {
            "csb": csb,
            "cultivated": review_cultivated_raster,
            "cdl_2025": attribution_rasters.get("cdl_2025"),
            "cdl_2024": attribution_rasters.get("cdl_2024"),
            "irrigation": attribution_rasters.get("irrigation"),
        }
        normalized_solar = None
        if grouped["solar"]:
            normalized_solar = self._normalize(
                grouped["solar"][0],
                aoi,
                context,
                feedback,
                "USPVDB industrial solar facilities",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_solar is not None:
                review_sources["solar"] = normalized_solar
        else:
            feedback.pushInfo(
                "USPVDB industrial solar facilities are unavailable; continuing "
                "without solar attribution"
            )
        refiners: List[Tuple[Any, str]] = []
        use_clu = True
        normalized_clu = None
        if grouped["clu"]:
            normalized_clu = self._normalize(
                grouped["clu"][0],
                aoi,
                context,
                feedback,
                "Common Land Units",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_clu is not None:
                review_sources["clu"] = normalized_clu
                usable_clu = normalized_clu
                if cultivated_raster is not None:
                    usable_clu = self._filter_by_cultivated_share(
                        normalized_clu,
                        cultivated_raster,
                        minimum_cultivated_percent,
                        "CLU",
                        context,
                        feedback,
                    )
                refiners.append((usable_clu, "CLU"))
        elif use_clu:
            feedback.pushInfo(
                "Common Land Units are unavailable; continuing without refinement"
            )
        use_ftw = True
        normalized_ftw = None
        if grouped["ftw"]:
            normalized_ftw = self._normalize(
                grouped["ftw"][0],
                aoi,
                context,
                feedback,
                "Fields of the World",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_ftw is not None:
                review_sources["ftw"] = normalized_ftw
                usable_ftw = normalized_ftw
                if cultivated_raster is not None:
                    usable_ftw = self._filter_by_cultivated_share(
                        normalized_ftw,
                        cultivated_raster,
                        minimum_cultivated_percent,
                        "FTW",
                        context,
                        feedback,
                    )
                refiners.append((usable_ftw, "FTW"))
        elif use_ftw:
            feedback.pushInfo("Fields of the World is unavailable; continuing without it")
        minimum_acres = self.parameterAsDouble(
            parameters, self.MINIMUM_AREA_ACRES, context
        )
        footprint = self._build_agricultural_units(
            csb,
            refiners,
            cultivated_csb,
            minimum_acres,
            context,
            feedback,
        )

        common_exclusions: List[Any] = []
        hydrography_exclusion = None
        merged_roads = None
        if grouped["roads"]:
            normalized_roads = []
            for record in grouped["roads"]:
                normalized_road = self._normalize(
                    record,
                    aoi,
                    context,
                    feedback,
                    record["layer_name"],
                    cache_folder,
                    aoi_fingerprint,
                )
                if normalized_road is not None:
                    normalized_roads.append(normalized_road)
            if normalized_roads:
                merged_roads = self._run(
                    "native:mergevectorlayers",
                    {
                        "LAYERS": normalized_roads,
                        "CRS": WORKING_CRS,
                        "OUTPUT": self._temporary_gpkg("merged_roads"),
                    },
                    context,
                    feedback,
                )
                review_sources["roads"] = merged_roads
                common_exclusions.append(
                    self._buffer(
                        merged_roads,
                        self.parameterAsDouble(parameters, self.ROAD_BUFFER, context)
                        * METERS_PER_FOOT,
                        context,
                        feedback,
                    )
                )

        use_hydrography = True
        if grouped["hydrography"]:
            normalized_hydrography = self._normalize(
                grouped["hydrography"][0],
                aoi,
                context,
                feedback,
                "hydrography",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_hydrography is not None:
                review_sources["hydrography"] = normalized_hydrography
                hydrography_exclusion = self._buffer(
                    normalized_hydrography,
                    self.parameterAsDouble(
                        parameters, self.STREAM_BUFFER, context
                    )
                    * METERS_PER_FOOT,
                    context,
                    feedback,
                )
        elif use_hydrography:
            feedback.pushInfo("hydrography is unavailable; continuing without it")

        use_wind_turbines = True
        turbine_driveway_stats: Dict[str, Any] = {
            "requested": False,
            "applied": False,
            "candidate_path": str(turbine_driveway_path),
        }
        if grouped["wind_turbines"]:
            normalized_turbines = self._normalize(
                grouped["wind_turbines"][0],
                aoi,
                context,
                feedback,
                "wind turbines",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_turbines is not None:
                review_sources["wind_turbines"] = normalized_turbines
                # The requested value is a diameter; QGIS buffer distance is a
                # radius measured outward from each turbine point.
                turbine_radius_meters = (
                    self.parameterAsDouble(
                        parameters, self.TURBINE_DIAMETER, context
                    )
                    * METERS_PER_FOOT
                    / 2.0
                )
                if turbine_radius_meters > 0:
                    common_exclusions.append(
                        self._buffer(
                            normalized_turbines,
                            turbine_radius_meters,
                            context,
                            feedback,
                        )
                    )
                if merged_roads is not None:
                    driveway_candidates, turbine_driveway_stats = (
                        self._turbine_driveway_candidates(
                            aoi,
                            normalized_turbines,
                            merged_roads,
                            cache_folder,
                            county_fips,
                            turbine_driveway_path,
                            context,
                            feedback,
                        )
                    )
                    if driveway_candidates is not None:
                        review_sources["turbine_driveways"] = driveway_candidates
                        driveway_width_meters = (
                            self.parameterAsDouble(
                                parameters, self.TURBINE_DRIVEWAY_WIDTH, context
                            )
                            * METERS_PER_FOOT
                        )
                        if driveway_width_meters > 0:
                            driveway_buffer = self._buffer(
                                driveway_candidates,
                                driveway_width_meters / 2.0,
                                context,
                                feedback,
                            )
                            common_exclusions.append(
                                self._dissolve(
                                    driveway_buffer,
                                    context,
                                    feedback,
                                    "dissolved_turbine_driveway_exclusion",
                                )
                            )
        elif use_wind_turbines:
            feedback.pushInfo(
                "USWTDB wind turbines are unavailable; continuing without them"
            )

        optional_exclusions: Sequence[Tuple[str, str, float]] = (
            (
                "buildings",
                "building footprints",
                self.parameterAsDouble(parameters, self.BUILDING_BUFFER, context)
                * METERS_PER_FOOT,
            ),
            ("padus", "PAD-US lands", 0.0),
        )
        for role, label, distance in optional_exclusions:
            if not grouped[role]:
                feedback.pushInfo(f"{label} is unavailable; continuing without it")
                continue
            normalized = self._normalize(
                grouped[role][0],
                aoi,
                context,
                feedback,
                label,
                cache_folder,
                aoi_fingerprint,
            )
            if normalized is None:
                continue
            common_exclusions.append(
                self._buffer(normalized, distance, context, feedback)
                if distance > 0
                else normalized
            )

        fields_without_hydro: Any = footprint
        if common_exclusions:
            merged_exclusions = self._run(
                "native:mergevectorlayers",
                {
                    "LAYERS": common_exclusions,
                    "CRS": WORKING_CRS,
                    "OUTPUT": self._temporary_gpkg("merged_exclusions"),
                },
                context,
                feedback,
            )
            fields_without_hydro = self._run(
                "native:difference",
                {
                    "INPUT": footprint,
                    "OVERLAY": merged_exclusions,
                    "OUTPUT": self._temporary_gpkg("agriculture_after_exclusions"),
                },
                context,
                feedback,
            )
            fields_without_hydro = self._run(
                "native:extractbyexpression",
                {
                    "INPUT": fields_without_hydro,
                    "EXPRESSION": "$area > 0",
                    "OUTPUT": self._temporary_gpkg(
                        "polygonal_agriculture_after_common_exclusions"
                    ),
                },
                context,
                feedback,
            )

        normalized_parcels = None
        if grouped["parcels"]:
            normalized_parcels = self._normalize(
                grouped["parcels"][0],
                aoi,
                context,
                feedback,
                "parcels",
                cache_folder,
                aoi_fingerprint,
            )
            if normalized_parcels is not None:
                review_sources["parcels"] = normalized_parcels
        clean_without_hydro = self._clean_field_geometry(
            fields_without_hydro,
            minimum_acres,
            context,
            feedback,
        )
        overlap_cleanup_stats = dict(
            getattr(self, "_overlap_cleanup_stats", {})
        )
        output_no_hydro = self._write_field_output(
            clean_without_hydro,
            county_fips,
            output_no_hydro_path,
            context,
            feedback,
            "without_hydrography",
            attribution_rasters,
            normalized_solar,
        )
        output_no_hydro_layer = self._as_layer(
            output_no_hydro,
            context,
            "completed field boundaries without hydrography carving",
        )
        hydro_carved_geometry = self._carve_hydrography(
            clean_without_hydro,
            hydrography_exclusion,
            minimum_acres,
            context,
            feedback,
        )
        output = self._write_field_output(
            hydro_carved_geometry,
            county_fips,
            output_path,
            context,
            feedback,
            "hydrography_carved",
            attribution_rasters,
            normalized_solar,
        )
        output_layer = self._as_layer(output, context, "completed field boundaries")
        output_count = output_layer.featureCount()
        output_no_hydro_count = output_no_hydro_layer.featureCount()
        review_path, review_data_folder, review_counts = (
            self._create_review_html(
                review_sources,
                output_layer,
                output_no_hydro_layer,
                output_folder,
                state,
                county,
                context,
                feedback,
            )
        )

        inventory_payload["processing"] = {
            "agricultural_evidence": (
                "Refiner polygon interior point intersects USDA Crop Sequence Boundaries; "
                "when available, USDA Cultivated Layer class 2 supplies a polygon-level "
                "cultivated coverage test"
            ),
            "cultivated_filter": {
                "requested": use_cultivated_filter,
                "applied": cultivated_raster is not None,
                "raster_path": (
                    cultivated_raster.source()
                    if cultivated_raster is not None
                    else None
                ),
                "cultivated_class": 2,
                "non_cultivated_class": 1,
                "minimum_percent": minimum_cultivated_percent,
                "geometry_policy": (
                    "Raster values score whole vector polygons; raster pixel edges "
                    "are not used as final field geometry"
                ),
                "source_statistics": self._cultivated_filter_stats,
                "csb_gap_recovery": cultivated_raster is not None,
            },
            "boundary_refiner_priority": [name for _, name in refiners],
            "boundary_sources_used": self._boundary_sources_used,
            "ftw_boundary_cleanup": {
                "applied": "FTW" in self._boundary_sources_used,
                "method": "Douglas-Peucker simplification on accepted FTW only",
                "tolerance_meters": 10.0,
                "raw_ftw_preserved_in_html_review": normalized_ftw is not None,
            },
            "turbine_driveways": turbine_driveway_stats,
            "overlap_cleanup": overlap_cleanup_stats,
            "hydrography_variants": {
                "carving_requested": use_hydrography,
                "carving_applied": hydrography_exclusion is not None,
                "hydrography_carved": {
                    "path": str(output_path),
                    "feature_count": output_count,
                },
                "hydrography_not_carved": {
                    "path": str(output_no_hydro_path),
                    "feature_count": output_no_hydro_count,
                },
            },
            "field_raster_attribution": {
                "cdl_percent_denominator": (
                    "all non-background CDL cells in the field; top three named "
                    "crop classes exclude non-crop and fallow/idle classes"
                ),
                "irrigation_percent_definition": (
                    getattr(
                        self,
                        "_irrigation_method",
                        "not applied",
                    )
                ),
                "applied_roles": sorted(attribution_rasters),
                "raster_paths": {
                    role: raster.source()
                    for role, raster in attribution_rasters.items()
                },
                "output_fields": [
                    "cdl25_crop1", "cdl25_code1", "cdl25_pct1",
                    "cdl25_crop2", "cdl25_code2", "cdl25_pct2",
                    "cdl25_crop3", "cdl25_code3", "cdl25_pct3",
                    "cdl24_crop1", "cdl24_code1", "cdl24_pct1",
                    "cdl24_crop2", "cdl24_code2", "cdl24_pct2",
                    "cdl24_crop3", "cdl24_code3", "cdl24_pct3",
                    "irr_pct",
                    "solar_pct",
                ],
            },
            "industrial_solar": {
                "applied": normalized_solar is not None,
                "source": "USPVDB array-boundary polygons",
                "source_path": (
                    grouped["solar"][0]["path"] if grouped["solar"] else None
                ),
                "percent_definition": (
                    "100 * unioned USPVDB array-footprint intersection area / "
                    "final polygon area"
                ),
                "output_field": "solar_pct",
                "carved_from_fields": False,
            },
            "exclusion_distances": {
                "road_feet": self.parameterAsDouble(
                    parameters, self.ROAD_BUFFER, context
                ),
                "flowline_feet": self.parameterAsDouble(
                    parameters, self.STREAM_BUFFER, context
                ),
                "building_feet": self.parameterAsDouble(
                    parameters, self.BUILDING_BUFFER, context
                ),
                "wind_turbine_diameter_feet": self.parameterAsDouble(
                    parameters, self.TURBINE_DIAMETER, context
                ),
                "wind_turbine_driveway_width_feet": self.parameterAsDouble(
                    parameters, self.TURBINE_DRIVEWAY_WIDTH, context
                ),
            },
            "parcel_splitting": False,
            "parcel_usage": (
                "HTML reference and comparison only; parcel boundaries do not "
                "split field geometry"
            ),
            "cache_enabled": reuse_cache,
            "cache_folder": str(cache_folder) if cache_folder else None,
            "cache_hits": self._cache_hits,
            "cache_misses": self._cache_misses,
            "output_feature_count": output_count,
            "output_no_hydro_feature_count": output_no_hydro_count,
            "html_review": {
                "path": str(review_path),
                "data_folder": str(review_data_folder),
                "layer_feature_counts": review_counts,
                "simplification_tolerance_meters": {
                    "raw_source_layers": 1.0,
                    "final_fields": 0.0,
                },
                "imagery_requires_internet": True,
            },
            "auto_load_output": False,
        }
        inventory_path.write_text(
            json.dumps(inventory_payload, indent=2), encoding="utf-8"
        )

        selected_summary = [
            f"- {ROLE_LABELS[role]}: "
            + ", ".join(record["layer_name"] for record in records)
            for role, records in selected_roles.items()
        ]
        summary_path.write_text(
            "\n".join(
                [
                    f"Field Boundary Tools v{SCRIPT_VERSION}",
                    f"Created: {datetime.now().astimezone().isoformat(timespec='seconds')}",
                    f"Location: {county['name']}, {state['name']} ({county_fips})",
                    f"Source folder: {source_folder}",
                    f"Hydrography-carved output: {output_path}",
                    f"Output without hydrography carving: {output_no_hydro_path}",
                    f"Interactive review: {review_path}",
                    (
                        f"Turbine driveway candidates: {turbine_driveway_path}"
                        if turbine_driveway_stats.get("applied")
                        else "Turbine driveway candidates: none created"
                    ),
                    f"Hydrography-carved polygons: {output_count:,}",
                    f"Polygons without hydrography carving: {output_no_hydro_count:,}",
                    "Agricultural evidence: USDA Crop Sequence Boundaries (required)",
                    (
                        "Cultivated Layer filter: class 2 at >= "
                        f"{minimum_cultivated_percent:g}% cultivated coverage"
                        if cultivated_raster is not None
                        else "Cultivated Layer filter: not applied"
                    ),
                    "Boundary sources used: "
                    + ", ".join(self._boundary_sources_used),
                    "Field raster attribution: "
                    + (
                        ", ".join(ROLE_LABELS[role] for role in sorted(attribution_rasters))
                        if attribution_rasters
                        else "not applied"
                    ),
                    (
                        "CDL percentages rank the top three crop classes against "
                        "all non-background classified cells in each field."
                    ),
                    (
                    "Irrigation percent: "
                    + getattr(self, "_irrigation_method", "not applied")
                ),
                    (
                        "Industrial solar percent: USPVDB array-footprint overlap / "
                        "final polygon area"
                        if normalized_solar is not None
                        else "Industrial solar percent: not applied"
                    ),
                    f"County cache: {self._cache_hits} hit(s), "
                    f"{self._cache_misses} miss(es)",
                    "",
                    "Detected inputs:",
                    *selected_summary,
                    "",
                    "CLU polygons are retained intact when supported by CSB and the "
                    "Cultivated Layer threshold. Lower-priority FTW is trimmed where "
                    "it overlaps accepted CLU; raster pixels are not traced as field "
                    "edges. Cultivated CSB gaps recover remaining crop fields.",
                    "Review boundaries against imagery before production use.",
                    "This output is not a legal property survey.",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        feedback.pushInfo(
            "Automatic layer loading is disabled. Open the OUTPUT link when ready."
        )

        feedback.pushInfo(f"Field layer complete: {output_path}")
        feedback.pushInfo(
            f"Field layer without hydrography carving: {output_no_hydro_path}"
        )
        feedback.pushInfo(f"HTML review: {review_path}")
        feedback.pushInfo(f"Input inventory: {inventory_path}")
        feedback.pushInfo(f"Run summary: {summary_path}")
        return {
            self.OUTPUT_FOLDER: str(output_folder),
            self.OUTPUT: output,
            self.OUTPUT_NO_HYDRO: output_no_hydro,
            self.INVENTORY: str(inventory_path),
            self.SUMMARY: str(summary_path),
            self.REVIEW: str(review_path),
        }

