# Field Boundary Tools: source data requirements

Select one folder containing the vector datasets for the county. Subfolders are
searched automatically. File and layer names should use the recognizable terms
listed below so the tool can assign each dataset to the correct role.

## Run the plugin

1. Put the inputs in one folder or its subfolders.
2. Open **Processing > Toolbox** in QGIS.
3. Open **Field Boundaries > Create county field layer**.
4. Select the state, county, and data folder.
5. Review the distances, cultivated threshold, and minimum retained field area.
6. Select **Run** and inspect the log for detected, skipped, and applied inputs.
7. Open the returned HTML review and compare source and final layers.
8. Open the desired final GeoPackage in QGIS.
9. Use `input_inventory.json` and `run_summary.txt` to verify the run.

## Required data

1. **County boundary or AOI polygon**
   - Suggested names: `county_boundary`, `counties`, or `aoi_buffer`.
   - If the layer contains multiple counties, include a full county FIPS field
     such as `GEOID`, `FIPS`, or `COUNTY_FIPS`; or include `STATEFP` and
     `COUNTYFP` fields. A `NAME` or `NAMELSAD` field is used as a fallback.
2. **USDA Crop Sequence Boundaries polygon layer**
   - Suggested names: `crop_sequence_boundaries` or `csb`.
   - This supplies agricultural evidence. Refiner polygons are retained intact
     when their interior point intersects CSB; they are not clipped to its
     raster-derived edge. USDA describes CSB as crop-grown field boundaries:
     https://data.nass.usda.gov/Research_and_Science/Crop-Sequence-Boundaries/

## Optional data

- **2025 and 2024 USDA Cropland Data Layers** add crop-history attributes to
  every final field polygon. Download the official
  [`2025_10m_cdls.zip`](https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2025_10m_cdls.zip)
  and [`2024_10m_cdls.zip`](https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2024_10m_cdls.zip),
  extract them, and keep `2025_10m_cdls.tif` and `2024_10m_cdls.tif` in the
  selected folder or subfolders. They are discovered automatically.
  The official 30-meter resampled versions are
  also recognized. For each year the output stores the top three named crop
  classes and their percentages of all non-background classified cells in the
  field. Non-crop and fallow/idle classes are excluded from the crop ranking.

- **LGRIP30 L3 V002 irrigation (recommended)** is NASA LP DAAC's
  [Landsat-derived Global Rainfed and Irrigated-Cropland Product L3 2020 30 m
  V002](https://www.earthdata.nasa.gov/data/catalog/lpcloud-lgrip30-l3-002).
  It is distributed as 17 ten-degree CONUS GeoTIFF tiles and requires a free
  [NASA Earthdata Login](https://urs.earthdata.nasa.gov/users/new). Open
  `DATA_REQUIREMENTS.html`, select a state, sign into Earthdata, and download
  every exact tile link shown. Keep the unchanged `LGRIP30_L3_...tif` files in
  the selected folder; the tool automatically discovers and mosaics the tile or
  tiles overlapping the county. Classes are 0 water, 1 non-cropland, 2 irrigated
  cropland, and 3 rainfed cropland. `irr_pct` is class-2 cells divided by all
  valid class 0-3 field cells. The older binary
  `CONUS Irrigation Data Layer.tif` remains supported as a fallback.

- **USDA 2025 Cultivated Layer (strongly recommended)** is the 30-meter
  national raster based on the 2021-2025 Cropland Data Layers. Download
  [`2025_cultivated_layer.zip`](https://data.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2025_cultivated_layer.zip),
  extract it, and keep `2025_cultivated_layer.tif` in the selected folder or a
  subfolder. Class 2 is Cultivated, class 1 is Non-Cultivated, and class 0 is
  background. The tool defaults to retaining polygons with at least 50% class
  2 coverage. It scores whole vector polygons and does not trace 30-meter pixel
  edges into final boundaries. Cultivated CSB polygons also fill gaps left by
  missing CLU or FTW coverage. See the
  [official release page](https://data.nass.usda.gov/Research_and_Science/Cropland/Release/)
  and [2025 metadata](https://www.nass.usda.gov/Research_and_Science/Cropland/metadata/metadata_Cultivated-Layer-2025_FGDC-STD-001-1998.htm).

- **Fields of the World** (`fields_of_the_world`, `ftw`) can provide intact
  lower-priority field boundaries.
  The official state GeoParquet filename, such as `US_IN.parquet`, is recognized
  automatically from the selected state and can be used without conversion. It
  is selected automatically using CSB-supported interior points when present.
  The current upstream `US_IN.parquet` contains Indiana feature coordinates but
  omits its CRS and advertises a stale Calgary-area dataset extent. Version
  0.5.4 treats official FTW coordinates as EPSG:4326 and scans the actual
  feature geometry instead of trusting that header. The corrected county subset
  is cached as a GeoPackage after the first run. FTW is trimmed wherever it
  overlaps accepted higher-priority CLU coverage, preventing duplicate acreage.
- **USDA Common Land Units** (`common_land_units`, `clu`) provide the recommended
  field geometry. CLU is enabled by default and whole polygons are retained when
  their interior points are supported by CSB.
- **Parcels** (`tax_parcels`, `parcels`, `cadastral`) are used only as an HTML
  comparison layer and do
  not split final field geometry because ownership lines may fragment a single
  managed field.
- **Roads** (`primary_roads`, `secondary_roads`, `local_roads`, `tiger_roads`)
  are buffered and removed. Multiple road layers are combined. Use
  `DATA_REQUIREMENTS.html` to select a state and county and directly download
  the exact 2025 Census TIGER/Line All Roads ZIP for that five-digit FIPS code.
- **Hydrography** (`nhd_flowline`, `flowline`, `hydrography`) is buffered and
  removed. The exclusion distance is entered in feet and converted to meters
  internally. Use `DATA_REQUIREMENTS.html` to select a state and directly download
  the official USGS NHD GeoPackage ZIP, then extract it into the source folder.
- **Building footprints** (`building_footprints`, `buildings`) are buffered and
  removed. The exclusion distance is entered in feet and converted to meters
  internally. Unrenamed Microsoft state GeoJSON files are also recognized from
  their `release` and `capture_dates_range` attributes.
- **USWTDB wind turbines** are available as one small nationwide download from
  the official [USWTDB data page](https://energy.usgs.gov/uswtdb/data/). Download
  and extract either the [GeoJSON ZIP](https://energy.usgs.gov/uswtdb/assets/data/uswtdbGeoJSON.zip)
  or [Shapefile ZIP](https://energy.usgs.gov/uswtdb/assets/data/uswtdbSHP.zip).
  Files or layers containing `uswtdb` or `wind turbine` are discovered and
  clipped to the county. The default exclusion is a 60-foot diameter, which is
  applied as a 30-foot-radius buffer around each turbine point. USWTDB does not
  contain access-drive geometry. If the county TIGER All Roads layer is also
  available, v0.8.0 downloads and caches county OpenStreetMap service/track ways,
  keeps only shortest graph paths that start within 60 meters of a turbine and
  connect within 45 meters of the TIGER network, and carves those routes at a
  default 24-foot total width. The separate
  `turbine_driveway_candidates.gpkg` and yellow dashed HTML overlay support
  imagery review. The cached Overpass response expires after 30 days; an
  offline/failed query does not stop field generation.
- **USPVDB industrial solar facilities** are available from the official
  [USPVDB data page](https://energy.usgs.gov/uspvdb/data/). Download and extract
  the nationwide [Shapefile ZIP](https://energy.usgs.gov/uspvdb/assets/data/uspvdbSHP.zip)
  or [GeoJSON ZIP](https://energy.usgs.gov/uspvdb/assets/data/uspvdbGeoJSON.zip).
  Keep the full extracted Shapefile set. Files containing `uspvdb` are detected
  automatically. Each final polygon receives `solar_pct`, calculated as its
  unioned overlap with the mapped solar-array boundaries divided by polygon
  area. Industrial solar is a checkbox in the HTML reviewer and is not carved
  automatically.
- **PAD-US** (`padus`, `pad_us`, `protected_areas`) is removed. Use
  `DATA_REQUIREMENTS.html` to select a state and open its exact official
  `PADUS4_1_State_<USPS>_GDB_KMZ.zip` archive. Extract the file geodatabase and
  keep the `PADUS4_1Fee` polygon feature class.

Missing optional datasets do not stop the run. The Processing log identifies every
dataset found, the role assigned to it, and every optional role that was skipped.

## Cache and repeat testing

County caching is always enabled. The tool stores source fingerprints, a discovery index, and prepared county
GeoPackages under `.field_boundary_cache`. A source path, size, or modification
change automatically causes the affected cache to be rebuilt. Generated
timestamped result folders and the hidden cache are excluded from source-data
discovery.

Results are not loaded automatically. Open the returned `OUTPUT` path when you
want to add the final layer to QGIS.

## Supported containers

GeoPackage (`.gpkg`), GeoParquet (`.parquet`), Shapefile (`.shp`), GeoJSON
(`.geojson` or `.json`), FlatGeobuf (`.fgb`), SQLite (`.sqlite`), KML (`.kml`),
and Esri File Geodatabase folders (`.gdb`). GeoPackages and geodatabases may
contain multiple layers; layer names are included in discovery.

The Cultivated Layer, 2024/2025 CDL, and irrigation inputs are recognized as
GeoTIFF (`.tif` or `.tiff`) rasters from their filenames or parent folders.

GeoParquet requires a QGIS/GDAL build with the Parquet driver. If the driver is
missing or a state file is incomplete, the tool stops with a conversion fallback
message instead of silently skipping FTW.

## Output

The tool creates a new folder inside the selected source folder, named like:

`Indiana_Clinton_County_20260720_131500`

The folder contains hydrography-carved `field_boundaries.gpkg`,
`field_boundaries_without_hydrography.gpkg`, an `input_inventory.json`
recording the discovered inputs, a `run_summary.txt` file, and an interactive
`field_boundary_review.html` swipe map with a companion
`field_boundary_review_data` folder. Keep the HTML and companion folder together.
The two corner selectors independently display both final hydrography variants,
the Cultivated Layer, 2025 CDL, 2024 CDL, irrigation, CLU, FTW, Raw CSB, or
Parcels; missing optional layers are disabled. Separate checkboxes independently
toggle hydrography, TIGER roads, USWTDB wind turbines, USPVDB industrial solar, and detected turbine
driveways. The information panel
is collapsible and the basemap selector offers Hybrid, Satellite, and Streets.
The boundary vectors open locally; Leaflet and Esri basemaps require an
internet connection. Existing source data is not modified or copied.

Review generated boundaries against current imagery and local knowledge. The output
is an agronomic planning layer, not a legal survey or property-boundary product.

