# Primary field-layer generator

The canonical generator is packaged in
[`field_boundary_tools`](field_boundary_tools) as a QGIS
Processing provider. [`scripts/create_field_layer.py`](scripts/create_field_layer.py)
is a source-tree compatibility launcher. The bulk downloader remains paused.
The generator makes one optional network request: when USWTDB turbines and
county TIGER roads are present, it queries OpenStreetMap for candidate turbine
access drives and caches the response for 30 days.

The algorithm appears as **Field Boundaries > Create county field layer -
v1.0.0**. Select the state, then select a county from the filtered list, and
choose the folder containing the county's source datasets. No downloader
manifest is required.

## Current workflow

1. Searches the selected folder and subfolders for required and optional vector
   datasets plus the recommended USDA Cultivated Layer GeoTIFF using documented
   file and layer naming patterns.
2. Selects the requested county from a multi-county boundary layer using FIPS
   or county-name attributes, then reprojects it to `EPSG:5070`.
3. Uses indexed source extents to extract the county before repairing geometry
   or reprojecting large state/national inputs. Prepared county layers are
   disk-backed instead of being retained as large in-memory layers.
4. Uses USDA Crop Sequence Boundaries (CSB) as agricultural evidence. When CLU
   is available and enabled, the tool retains a complete CLU polygon when its
   guaranteed-inside point intersects CSB. It does not clip the clean CLU edge
   to the jagged raster-derived CSB boundary.
5. By default, scores CSB, CLU, and FTW polygons against class 2 of the USDA
   Cultivated Layer and retains polygons with at least 50% cultivated coverage.
   This rejects predominantly forest/non-cropland polygons without tracing the
   30-meter raster cells as field edges. The threshold is adjustable.
6. Optionally uses FTW polygons whose interior points are CSB-supported and not
   already covered by higher-priority CLU polygons. Any overlapping FTW geometry
   is trimmed at the accepted CLU edge to prevent duplicate acreage. Cultivated
   CSB gaps recover crop fields where neither source supplies an accepted polygon.
   Accepted FTW edges are generalized by 10 meters to reduce the source's
   model-pixel stair-steps; CLU and parcel edges are not generalized.
7. Carves out roads and, when available, NHD flowlines, building footprints,
   USWTDB turbine bases, and PAD-US lands. With turbines plus TIGER roads, it
   traces high-confidence OpenStreetMap service/track routes from turbine nodes
   to the TIGER network, saves `turbine_driveway_candidates.gpkg`, and carves a
   configurable 24-foot total width. Network failure falls back to base-only
   carving without stopping the run.
8. Keeps parcels for HTML comparison only; property lines do not split fields.
9. Converts multipart results to individual polygons, repairs geometries, and
   removes overlaps in CLU, FTW, then CSB priority. Within a source, larger
   polygons win; polygons already at least 50% covered are treated as duplicate
   boundaries instead of retaining narrow rings. It then removes polygons below
   the chosen acreage threshold.
10. Adds `ag_source`, `cult_pct`, `field_id`, `county_fips`, and `acres` attributes.
11. Creates a timestamped state/county folder containing a hydrography-carved
    `field_boundaries.gpkg`, an otherwise identical
    `field_boundaries_without_hydrography.gpkg`, the input inventory, run summary,
    an interactive HTML swipe review, and any turbine driveway candidate layer.

Every recognized optional dataset is used automatically. Parcels remain a
comparison layer and automatic result loading is off. CSB-only geometry is intended as a fallback,
not the preferred finished boundary source, because its raster derivation can
produce stair-step edges.

Default exclusion distances are 30 ft for roads, 20 ft for flowlines, and
50 ft for buildings. Values are converted to meters internally.
The default minimum retained polygon is 2 acres. All are exposed as
parameters and should be calibrated through visual QA before production use.

## Install and run

1. Run `python tools\package_qgis_plugin.py` from the repository root.
2. In QGIS, open **Plugins > Manage and Install Plugins > Install from ZIP**.
3. Select the generated ZIP under `dist` and enable **Field Boundary Tools**.
4. Run **Field Boundaries > Create county field layer - v1.0.0** from Processing.
5. Select the state and county.
6. Select the folder containing the source datasets.
7. Review the short data summary in the Processing help sidebar, or follow its
   link to the browser-friendly `DATA_REQUIREMENTS.html` guide.
8. Run the tool. Open the newly created timestamped folder to find the result
   and discovery reports.

## HTML boundary review

Each successful run returns a clickable **Interactive HTML review** result and
writes `field_boundary_review.html` beside the GeoPackage. Keep its
`field_boundary_review_data` folder beside it. The left and right corner
selectors independently switch between the two final field variants, the
Cultivated Layer, CLU, FTW, Raw CSB, and Parcels. They default to hydrography
carved on the left and no hydrography carving on the right. Independent
checkboxes overlay Hydrography, TIGER Roads, Wind Turbines, and detected
Turbine Driveways on both maps. The
cultivated class is exported as a transparent,
county-sized local PNG at the nominal 30-meter grid size. Nearest-neighbor
resampling and pixelated browser rendering keep individual cells crisp.
Drag the center handle to compare them. Unavailable optional layers and
reference overlays are disabled. Raw source
review layers are simplified by 1 meter for browser performance; Final Fields
use the exact output geometry and include field ID, boundary source, and acreage
in click popups.

The vector data are local JavaScript files, so the review can be opened directly
from the timestamped run folder without a local web server. An internet
connection is still required to load Leaflet and Esri Hybrid imagery. The HTML
is a visual QA aid; the two GeoPackages remain the authoritative outputs.

## Repeated-county performance

Keep **Reuse cached county input layers** enabled. The first run creates a
hidden `.field_boundary_cache/<county FIPS>` folder inside the selected data
folder and a discovery index in `.field_boundary_cache`. Later runs validate
source paths, sizes, and modification times and reuse the county GeoPackages and
Cultivated Layer scores when the source data and threshold are unchanged. Adding
or replacing a source file changes the fingerprint and causes only the affected
cache entry to be rebuilt.

On the local QGIS 3.44.6 Clinton County pilot, v0.4.3 completed the cached CLU
workflow plus the four available HTML review layers in 15.6 seconds with six cache hits
and no misses. The first parcel-review run took 21.7 seconds while creating the
parcel cache. The failed v0.4.0
polygon-clipping method took 57 minutes before a GEOS error. Actual times depend
on storage speed and enabled optional operations.

Automatic result loading is disabled by default. Use the clickable `OUTPUT`
path in the Processing results to add the GeoPackage after processing. This
avoids forcing a large layer-load/temporary-cleanup operation onto the QGIS UI
at completion.

The county boundary/AOI and Crop Sequence Boundaries are required. Missing
optional inputs are reported and skipped.

The supported range is QGIS 3.28 through 4.x. See
[`QGIS_COMPATIBILITY.md`](QGIS_COMPATIBILITY.md) for the test matrix and release
policy.

## Deliberately deferred

- NAIP vegetation-mask creation and trimming
- CDL raster frequency/confidence masks beyond the CSB agricultural baseline
- DEM-derived steep-slope exclusions
- SSURGO non-arable exclusions
- reviewed cross-version pilot-county output tolerances

These should be added after the vector consensus-and-carve baseline has been run
and visually checked on the pilot county.


