# Field Boundary Tools

Field Boundary Tools is an open-source QGIS workflow for creating agronomic
field polygons from public and local vector data discovered in a user-selected
county data folder.

The primary supported distribution is the Processing-provider plugin in
[`field_boundary_tools`](field_boundary_tools). It adds
**Field Boundaries > Create county field layer** to the Processing Toolbox.

## Project status

- Generator: v1.0.0 public release
- Supported QGIS range: 3.28 through 4.x
- Primary test targets: QGIS 3.44 LTR and QGIS 4.2
- Compatibility targets: QGIS 3.28, 3.34, and 3.40
- Downloader: intentionally not included in the public plugin release

The generator does not require a manifest. The user selects a
state, county, and folder. The tool finds the county boundary/AOI and Crop
Sequence Boundaries, detects optional datasets by file and layer names, and
creates a timestamped output folder. The browser-friendly guide is
[`DATA_REQUIREMENTS.html`](field_boundary_tools/DATA_REQUIREMENTS.html).

Version 1.0.0 uses USDA Crop Sequence Boundaries as agricultural evidence and
CLU as the recommended boundary source when available. A complete CLU polygon
is retained when its interior point intersects CSB and its USDA Cultivated
Layer score passes the selected threshold; it is not clipped to the raster
grid or raster-derived CSB edge. Cultivated CSB gaps recover crop fields where
CLU/FTW coverage is missing. FTW can supply lower-priority boundaries in areas not
already represented by CLU. Parcel splitting remains optional because property
lines do not necessarily represent separate managed fields. County source
subsets and discovery results are persisted under `.field_boundary_cache`.
Every run also creates `field_boundary_review.html` plus a local
`field_boundary_review_data` folder. Independent corner selectors can display
the hydrography-carved final fields, final fields without hydrography carving,
the Cultivated Layer, CLU, FTW, Raw CSB, or Parcels on either side of the swipe over Esri
Hybrid imagery. Open it from the clickable Processing result;
the local vectors work from the run folder, while Leaflet and imagery require
internet access.

The Cultivated Layer review uses its nominal 30-meter grid with nearest-neighbor,
pixelated browser rendering. Final fields are made non-overlapping in CLU, FTW,
then CSB priority; mostly covered duplicates are discarded instead of leaving
narrow rings or crossed outlines.
Each run writes `field_boundaries.gpkg` with hydrography carving and
`field_boundaries_without_hydrography.gpkg` without it. Independent HTML
checkboxes toggle NHD hydrography and TIGER roads over either selected field
version. Both comparison selectors also include 2025 CDL, 2024 CDL, and
irrigation rasters when available.

## Data download checklist

The two required inputs are the Census county polygon and USDA Crop Sequence
Boundaries. Everything else improves the result but is optional. Extract ZIP
files before selecting the source-data folder; the tool searches its
subfolders.

| Role | Exact download or layer needed | File to place in the selected folder |
|---|---|---|
| **County boundary (required)** | [2025 TIGER/Line County and Equivalent nationwide ZIP](https://www2.census.gov/geo/tiger/TIGER2025/COUNTY/tl_2025_us_county.zip) | Extract the ZIP and keep `tl_2025_us_county.shp` with its `.dbf`, `.shx`, and `.prj` companion files. The tool selects the chosen county using `GEOID`. |
| **Crop Sequence Boundaries (required)** | [USDA NASS Crop Sequence Boundaries 2018â€“2025 rev23](https://www.nass.usda.gov/Research_and_Science/Crop-Sequence-Boundaries/datasets/NationalCSB_2018-2025_rev23.zip) | Extract the ZIP and place the complete `NationalCSB_2018-2025_rev23.gdb` directory in the folder. This is a large CONUS download. |
| **USDA Cultivated Layer (recommended)** | [2025 National Cultivated Layer ZIP](https://data.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2025_cultivated_layer.zip) from the [USDA NASS release page](https://data.nass.usda.gov/Research_and_Science/Cropland/Release/) | Extract the ZIP and keep `2025_cultivated_layer.tif`. Class 2 is Cultivated and class 1 is Non-Cultivated. The default 50% threshold removes predominantly non-cultivated vector polygons and recovers cultivated CSB gaps without tracing 30-meter raster cells as field edges. |
| **2025 and 2024 CDL attributes** | Download the official [`2025_10m_cdls.zip`](https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2025_10m_cdls.zip) and [`2024_10m_cdls.zip`](https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2024_10m_cdls.zip). USDA also offers smaller 30-meter resampled downloads on the [national release page](https://www.nass.usda.gov/Research_and_Science/Cropland/Release/). | Extract and keep `2025_10m_cdls.tif` and `2024_10m_cdls.tif` in the selected folder or subfolders. Each final field receives its top three named crop classes and percentages for both years. The plugin includes the official class-code table, so attribution still works if the external `.aux` sidecar was not copied. |
| **Irrigation percent** | Use the official [LGRIP30 L3 V002 catalog](https://www.earthdata.nasa.gov/data/catalog/lpcloud-lgrip30-l3-002). The plugin's [HTML data guide](field_boundary_tools/DATA_REQUIREMENTS.html) has a state selector that produces the exact authenticated LP DAAC GeoTIFF links after a free Earthdata login. | Download every tile listed for the state and keep the unchanged `LGRIP30_L3_...tif` files together. The tool mosaics tiles overlapping the county. `irr_pct` is L3 class 2 irrigated cells divided by all valid class 0-3 field cells. The older binary `CONUS Irrigation Data Layer.tif` remains a fallback. |
| **TIGER roads** | Use the state/county selector in the plugin's [HTML data guide](field_boundary_tools/DATA_REQUIREMENTS.html), or browse the [2025 TIGER/Line county-based All Roads archive](https://www2.census.gov/geo/tiger/TIGER2025/ROADS/) | The selector downloads the exact `tl_2025_<five-digit-county-FIPS>_roads.zip`; extract it afterward. For Clinton County, Indiana (`18023`), the file is [`tl_2025_18023_roads.zip`](https://www2.census.gov/geo/tiger/TIGER2025/ROADS/tl_2025_18023_roads.zip). Use **All Roads**, not statewide `prisecroads`, to include local roads. |
| **Fields of the World** | Open the plugin's [HTML data guide](field_boundary_tools/DATA_REQUIREMENTS.html), select a state, and click **Download state FTW GeoParquet**. For Indiana, [`US_IN.parquet`](https://data.source.coop/ftw/global-data/predictions/vectors/alpha/results-by-admin/admin:country_code=US/US_IN.parquet) is the direct download. | Keep the downloaded `US_<state-abbreviation>.parquet` file unchanged in the selected source-data folder. QGIS reads it directly; extraction or conversion is unnecessary. FTW state files are available for the 50 states but not D.C. or Puerto Rico. |
| **Hydrography** | Open the plugin's [HTML data guide](field_boundary_tools/DATA_REQUIREMENTS.html), select a state, and click **Download state NHD GeoPackage ZIP**. For Indiana, [`NHD_H_Indiana_State_GPKG.zip`](https://prd-tnm.s3.amazonaws.com/StagedProducts/Hydrography/NHD/State/GPKG/NHD_H_Indiana_State_GPKG.zip) is the direct USGS download. | Extract the ZIP and keep `NHD_H_<State>_State_GPKG.gpkg` in the selected source-data folder. The tool finds the `NHDFlowline` layer inside it. State archives are large; Indiana is approximately 1.75 GB. |
| **Building footprints** | [Microsoft US Building Footprints state downloads](https://github.com/microsoft/USBuildingFootprints#download-links) | Download the selected state ZIP. For Indiana use [`Indiana.geojson.zip`](https://minedbuildings.z5.web.core.windows.net/legacy/usbuildings-v2/Indiana.geojson.zip) and extract it. The tool recognizes either the original state filename or `building_footprints.geojson`. |
| **Wind turbine bases and access drives** | Download the nationwide [USWTDB GeoJSON ZIP](https://energy.usgs.gov/uswtdb/assets/data/uswtdbGeoJSON.zip) or [USWTDB Shapefile ZIP](https://energy.usgs.gov/uswtdb/assets/data/uswtdbSHP.zip) from the [official USGS data page](https://energy.usgs.gov/uswtdb/data/). | Extract the nationwide file into the selected folder. The tool clips it to the county and removes a 60-foot-diameter circle around each base. When county TIGER roads are also present, it queries and caches OpenStreetMap service/track ways, writes high-confidence turbine-to-TIGER routes to `turbine_driveway_candidates.gpkg`, and carves them at a default 24-foot total width. A failed/offline query falls back to base-only carving. |
| **Industrial solar** | Download the nationwide [USPVDB Shapefile ZIP](https://energy.usgs.gov/uspvdb/assets/data/uspvdbSHP.zip) from the [official USPVDB data page](https://energy.usgs.gov/uspvdb/data/). | Extract and keep the complete Shapefile set. The tool clips the array-boundary polygons to the county, adds an Industrial Solar HTML checkbox, and writes `solar_pct` to each final field. Solar is measured but not carved automatically. |
| **PAD-US lands** | Use the state selector in the plugin's [HTML data guide](field_boundary_tools/DATA_REQUIREMENTS.html), or open the [USGS PAD-US 4.1 state downloads](https://www.usgs.gov/programs/gap-analysis-project/science/pad-us-data-download) page | The selector resolves the chosen state to the exact `PADUS4_1_State_<USPS>_GDB_KMZ.zip` in USGS ScienceBase. Extract it and use `PADUS4_1Fee`; exporting that feature class as `padus_fee_managers.gpkg` gives the most predictable result. |
| **Parcels** | County or state government GIS/open-data portal | Use the current parcel polygon layer and name it `tax_parcels.gpkg` or include `parcel`/`cadastral` in its file or layer name. Parcels are included for HTML comparison only and never split field geometry, because ownership lines may fragment managed fields. There is no single national public parcel download. |
| **Common Land Units** | Authorized USDA/FSA source only | Use an authorized CLU polygon file named `common_land_units.gpkg`. [USDA explains that public CLU distribution is restricted](https://datagateway.nrcs.usda.gov/GDGAux_FAQbody.html). |

> **Indiana FTW metadata note (July 20, 2026):** the current upstream
> `US_IN.parquet` contains Indiana feature coordinates but omits its CRS and
> advertises a stale Calgary-area dataset extent. Field Boundary Tools v0.5.4
> assigns EPSG:4326 to official FTW files and scans actual feature geometry for
> the selected county instead of trusting the bad header.

TIGER road downloads use the five-digit state-plus-county FIPS code. The
[Census national county-code list](https://www2.census.gov/geo/docs/reference/codes2020/national_county2020.txt)
can be used to find it. The optional roads file is specifically the
county-based **All Roads** product; the statewide **Primary and Secondary
Roads** product omits local roads and is therefore not the recommended input.

## Install the plugin from GitHub

1. Open the [latest GitHub release](https://github.com/noahdfreeman/field_boundaries/releases/latest).
2. Download `field_boundary_tools-1.0.0.zip`. Do not extract it.
3. In QGIS, open **Plugins > Manage and Install Plugins**.
4. Select **Install from ZIP**, choose the ZIP, and select **Install Plugin**.
5. Review the third-party plugin warning if QGIS displays it.
6. Confirm **Field Boundary Tools** is enabled on the **Installed** tab.
7. Open **Processing > Toolbox** and expand **Field Boundaries**.

Until this plugin enters the official QGIS repository, update it by installing
the ZIP from a newer GitHub release over the existing version.

## Create a county field layer

1. Download the required and desired optional inputs from the
   [interactive data guide](field_boundary_tools/DATA_REQUIREMENTS.html).
2. Extract archives into one data folder; subfolders are supported.
3. Open **Field Boundaries > Create county field layer** in Processing Toolbox.
4. Select the state, county, and data folder.
5. Review the distances, cultivated threshold, and minimum field area.
6. Select **Run** and review the log for detected, skipped, and applied data.
7. Open the returned **REVIEW** link and compare the available layers.
8. Use `field_boundaries.gpkg` for hydrography-carved fields or
   `field_boundaries_without_hydrography.gpkg` for uncarved fields.
9. Check `input_inventory.json` and `run_summary.txt` to verify the run.

![Processing form](docs/images/processing-form.png)

## Try sample results without QGIS

County-cropped reviews for Benton IN, Adams NE, and Branch MI are listed in
[`docs/SAMPLE_COUNTIES.md`](docs/SAMPLE_COUNTIES.md). Extract the complete ZIP
and open `START_HERE.html`. Public samples omit restricted CLU and parcel data.

## Build a development ZIP

Create the installable ZIP:

```powershell
python tools\package_qgis_plugin.py
```

In QGIS, open **Plugins > Manage and Install Plugins > Install from ZIP**, select
the package under `dist`, and enable **Field Boundary Tools**. The algorithm will
then appear in the Processing Toolbox.

See [`CREATE_FIELD_LAYER.md`](CREATE_FIELD_LAYER.md) for usage,
[`QGIS_COMPATIBILITY.md`](QGIS_COMPATIBILITY.md) for the support policy,
and [`COMPATIBILITY_RESULTS.md`](COMPATIBILITY_RESULTS.md) for verified runtimes.

## License

The project is licensed under the GNU General Public License v3.0 or
later. See [`LICENSE`](LICENSE).
