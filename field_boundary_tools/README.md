# Field Boundary Tools QGIS plugin

This directory is the installable QGIS Processing-provider package. When the
plugin is enabled, **Field Boundaries > Create county field layer** appears in
the Processing Toolbox. Select a state, county, and source-data folder; the
plugin discovers recognizable vector inputs and the USDA Cultivated Layer
GeoTIFF. The only in-run network lookup is a cached OpenStreetMap query for
turbine access drives when both USWTDB turbines and TIGER roads are available.

Each run creates a timestamped folder inside the selected source-data folder.
It contains hydrography-carved `field_boundaries.gpkg`, uncarved
`field_boundaries_without_hydrography.gpkg`, `field_boundary_review.html`, the review's
local `field_boundary_review_data` folder, `input_inventory.json`, and
`run_summary.txt`, and, when detected, `turbine_driveway_candidates.gpkg`. See `DATA_REQUIREMENTS.html` for required inputs, exact
download links, supported formats, and naming guidance. The Processing help
sidebar opens that browser-friendly page.

The default v1.0.0 workflow uses CSB as agricultural evidence, then uses USDA
Cultivated Layer class 2 coverage to reject predominantly non-cultivated CLU,
FTW, and CSB polygons. It retains clean vector geometry instead of tracing the
30-meter raster grid. Cultivated CSB gaps recover crop fields where no accepted
CLU or FTW polygon exists. Every recognized optional dataset is used
automatically. FTW is a lower-priority source; parcels are retained only for
HTML comparison and never split field geometry. Available road, hydrography,
building, USWTDB wind-turbine-base, and PAD-US Fee exclusions are still applied.
The turbine exclusion defaults to a 60-foot diameter (30-foot radius). OSM
service/track ways that form a high-confidence turbine-to-TIGER route are
preserved as candidates and carved at a default 24-foot total width. The county
Overpass response is cached for 30 days, and a network failure falls back to
turbine-base carving only. Reusable county subsets
and the discovery index are always stored in `.field_boundary_cache`. Results
are not loaded automatically; open the returned `OUTPUT` link when ready.
The returned `REVIEW` link opens a swipe comparison with independent selectors
for both final hydrography variants, the Cultivated Layer, 2025 CDL, 2024 CDL,
irrigation, CLU, FTW, Raw CSB, and Parcels on both sides. Independent checkboxes
toggle Hydrography, TIGER Roads, Wind Turbines, Industrial Solar, and Turbine Driveways. The upper-right summary is
collapsible and the basemap switches between Esri Hybrid, Satellite, and Streets.
Its boundary vectors are local, but Leaflet and Esri basemaps require an
internet connection.

When `2025_10m_cdls.tif`, `2024_10m_cdls.tif`, and/or recognized irrigation
GeoTIFFs are found in the selected folder, both final GeoPackages are
attributed automatically. CDL fields store the top three named crop classes,
official class codes, and percent of all classified field cells for each year.
The plugin includes the official class-code lookup as a fallback because some
USDA downloads keep those names in a separate `.aux` file.
For LGRIP30 L3, `irr_pct` stores class-2 irrigated cells as a percentage of valid
class 0-3 field cells; the older binary raster remains supported. The HTML popup
displays these values. Missing attribution rasters do not stop a run.

The Cultivated Layer overlay preserves a nominal 30-meter nearest-neighbor grid
and uses pixelated browser rendering. Final fields are made non-overlapping in
CLU, FTW, then CSB priority; mostly covered duplicates are discarded rather
than leaving crossed outlines or narrow rings.

Road, flowline, and building exclusion distances are entered in feet and converted to
meters internally because the working CRS is EPSG:5070. Official state FTW
GeoParquet files are treated as EPSG:4326 when their optional CRS metadata is
missing; the county extractor scans feature geometry rather than trusting the
known stale dataset-level bounding box.

## Supported versions

- Minimum supported version: QGIS 3.28
- Primary release targets: QGIS 3.44 LTR and QGIS 4.2
- Compatibility targets: QGIS 3.28, 3.34, and 3.40

The package remains marked experimental until the integration matrix has run
against a complete pilot-county fixture on each target release.

## Install from a GitHub release

Download the versioned ZIP from GitHub Releases without extracting it. In QGIS,
open **Plugins > Manage and Install Plugins > Install from ZIP**, choose the
ZIP, install it, and confirm **Field Boundary Tools** is enabled. The algorithm
appears under **Field Boundaries** in the Processing Toolbox.

## Development installation

Copy the entire `field_boundary_tools` directory into the active QGIS profile's
`python/plugins` directory, restart QGIS, and enable **Field Boundary Tools** in
Plugin Manager. Do not copy only the algorithm file when testing the plugin.

For source-tree development, use a directory junction or symlink from the QGIS
profile plugin directory to this directory so edits remain visible without
maintaining a second copy.


