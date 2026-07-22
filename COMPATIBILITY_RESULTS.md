# Compatibility results

## 2026-07-20 — v0.5.4 hydrography comparison outputs

QGIS 3.44.6 Solothurn passed the installed-plugin fixture and a complete cached
Clinton County run in 43.3 seconds. The run created two valid EPSG:5070
GeoPackages: 11,661 fields and 205,364.1 acres with the 20-foot NHD flowline
buffer carved, and 7,214 fields and 218,145.9 acres without hydrography carving.
Both contained zero invalid geometry. The uncarved geometry was overlap-cleaned
once; hydrography was then carved from that clean baseline so every other
processing choice remained identical.

The HTML review exported both exact final layers, 24,140 county NHD flowlines,
and 1,452 TIGER road features. Its left/right selectors default to the carved
and uncarved variants, and a radio group provides None, Hydrography, TIGER Roads,
and Both reference-overlay choices. The installed-QGIS smoke test and a direct
JavaScript syntax check passed. The in-app browser does not permit local
`file://` navigation, so visual interaction remains a user-side browser check.

## 2026-07-20 — v0.5.3 crisp cultivation grid and overlap cleanup

QGIS 3.44.6 Solothurn passed the installed-plugin fixture and a complete cached
Clinton County run. The review raster was exported at 1,357 by 1,049 pixels,
matching the output extent at a nominal 30-meter cell size, with nearest-neighbor
warping and pixelated CSS rendering.

The earlier v0.5.2 output contained 1,277 positive-area overlap pairs across
and within CLU, FTW, and CSB sources. Version 0.5.3 processed 11,933 eligible
polygons, discarded 220 polygons that were at least 50% covered duplicates, and
clipped 873 partial overlaps in CLU, FTW, CSB priority. After multipart splitting
and the 1-acre filter, the final GeoPackage contained 11,661 polygons. A QGIS
spatial-index check found zero positive-area overlap pairs. The full run, now
including the newly detected NHD state layer, completed in 101.1 seconds.

## 2026-07-20 — v0.5.2 cultivated review and FTW cleanup

QGIS 3.44.6 Solothurn passed the installed-plugin smoke test with the new
30-foot road, 20-foot flowline, 50-foot building, and 1-acre defaults. The test
created the transparent Cultivated Layer PNG and exposed it in both HTML review
selectors.

A cached Clinton County run with CLU, FTW, cultivated filtering, roads,
buildings, and PAD-US completed in 27.7 seconds. Accepted FTW geometry was
generalized by 10 meters after CLU overlap trimming, reducing pixel stair-steps
without changing raw FTW review data or CLU geometry. The final EPSG:5070
MultiPolygon GeoPackage contained 7,523 valid features: 5,806 CLU, 570 FTW,
and 1,147 CSB gap polygons. No final geometry was invalid. The HTML review
exported a 1,600 by 975 county Cultivated Layer overlay plus all five vector
review sources.

## 2026-07-20 — v0.5.1 FTW metadata repair and feet display

The current `US_IN.parquet` has 540,445 Indiana geometries, but its GeoParquet
header omits CRS and advertises a Calgary-area bbox. A direct geometry scan
verified the true coordinate range is approximately -88.10 to -84.78 longitude
and 37.78 to 41.78 latitude. QGIS 3.44.6 validated the v0.5.1 workaround:
EPSG:4326 was assigned, Arrow selected 8,248 state features by their correct
per-feature bbox, and the normal county clip cached 5,202 FTW polygons. The
Cultivated Layer retained 4,843 before CSB and CLU-priority selection.

The optimized cached Clinton run with FTW enabled completed in 31.376 seconds.
The final 10,237-feature MultiPolygon GeoPackage contained 6,192 CLU fields
(215,395.0 acres), 1,090 FTW fields (3,287.2 acres), and 2,955 CSB gap fields
(3,354.6 acres). All final geometries were valid and non-empty. A spatial
self-check found zero positive-area overlaps between CLU and FTW. The HTML
review exported all 5,202 county FTW polygons. Flowline and building parameters
displayed 16.4 ft and 32.8 ft defaults respectively and recorded those foot
values in the inventory while converting them to meters internally.

## 2026-07-20 — v0.5.0 USDA Cultivated Layer validation

QGIS 3.44.6 Solothurn detected the actual national
`2025_cultivated_layer.tif` in the selected OneDrive data tree and applied a
50% class-2 threshold. It retained 4,408 of 4,450 CSB polygons and 7,036 of
10,678 CLU polygons before CSB support selection; 3,642 predominantly
non-cultivated CLU polygons were rejected. The full Clinton County result
contained 9,469 fields: 6,192 post-exclusion CLU features and 3,277 cultivated
CSB gap features. The final GeoPackage reports a MultiPolygon layer in
EPSG:5070.

The first county-scale v0.5.0 run completed in 70.028 seconds while calculating
and saving Cultivated Layer scores. The immediate repeat used nine cache hits,
no cache misses, and completed in 23.771 seconds. The installed-QGIS fixture
also passed with GeoTIFF discovery, class-2 scoring, GeoParquet input, valid
geometry, the expected 489.268 acres, and HTML review generation.

## 2026-07-20 — v0.4.4 FTW review selector and source validation

FTW is now a fifth option in both HTML review selectors. The installed-QGIS
fixture supplied a valid overlapping FTW GeoParquet, used it as the field source,
and verified two FTW review polygons. The full Clinton run completed in 12.205
seconds and correctly disabled FTW because the detected `US_IN.parquet` had no
county overlap; its review metadata recorded `ftw: 0` while retaining 4,450 CSB,
10,678 CLU, 26,180 parcels, and 6,746 final fields.

The local 114,374,237-byte `US_IN.parquet` matches the current upstream download
size but reports an extent of approximately -113.46 to -109.95 longitude and
48.87 to 49.12 latitude, outside Indiana. It identifies its subdivision as `IN`,
so the tool treats this as bad source geometry/coordinate metadata rather than
silently using it. A focused warning now explains that FTW is disabled in both
the review and final-field creation when this occurs.

## 2026-07-20 — v0.4.3 selectable review layers

The HTML review now has independent left/right selectors for Final Fields, CLU,
Raw CSB, and Parcels. The full Clinton County validation exported 6,746 final
fields, 10,678 CLU polygons, 4,450 CSB polygons, and 26,180 clipped parcel
polygons. The first run built the new county parcel cache and completed in
21.686 seconds with five hits and one miss. The immediate repeat reused all six
county layers and completed in 15.611 seconds.

The four local JavaScript files passed `node --check`. Their Clinton County
sizes were 3.68 MB final, 4.17 MB CLU, 3.26 MB CSB, and 6.02 MB parcels. The
installed-QGIS fixture test verifies the selectors, all four data assets,
disabled handling for unavailable optional layers, review counts, final source
attributes, and the unchanged two-feature processing result.

## 2026-07-20 — v0.4.2 HTML swipe review

QGIS 3.44.6 Solothurn completed the cached Clinton County CLU workflow and the
new review export in 15.985 seconds with five cache hits and no misses. The
result contained 6,746 final fields, and the review contained 4,450 raw CSB
features plus 6,746 final features. The generated HTML was 7,911 bytes; its
local simplified JavaScript data files were 3,263,302 bytes for CSB and
3,680,906 bytes for final fields. Both data files passed `node --check`.

The installed-QGIS fixture smoke test also verified the returned `REVIEW` path,
local data files, swipe controls, Esri imagery URL, final source attributes, and
review metadata in `input_inventory.json`. Automated visual opening of the
local `file://` page was blocked by the test browser's URL policy, so moving the
divider and inspecting imagery remain a manual desktop-browser release check.

## 2026-07-20 — v0.4.1 CLU evidence-selection repair

The v0.4.0 Clinton CLU run intersected 10,678 CLU polygons with a dissolved CSB
mask, transferred jagged CSB edges to the output, and failed after 3,448.57
seconds with `GEOS geoprocessing error: intersection failed`.

Version 0.4.1 instead uses point-on-surface tests to select complete CLU
polygons supported by CSB. The cached QGIS 3.44.6 validation retained 7,254
intact CLU polygons, completed the full workflow in 14.287 seconds, and produced
6,746 post-exclusion polygons totaling 218,255.106 acres. SQLite `quick_check`
passed, the spatial index was present, and all 6,746 geometries were valid. Mean
vertices per output polygon decreased from 56.8 in the CSB-only result to 29.3
in the CLU result. Visual review against imagery remains required.

## 2026-07-20 — v0.4.0 Clinton County desktop benchmark

QGIS 3.44.6 Solothurn completed the conservative CSB-backed workflow against
the full local Clinton County source folder. The final GeoPackage passed SQLite
`quick_check`, contained a spatial index and 4,430 polygons, and totaled
216,714.301 acres. The prior v0.3.5 union/parcel output contained 10,610
polygons and 241,014.667 acres.

| Run | Discovery cache | County cache | Runtime | Output polygons |
|---|---|---:|---:|---:|
| Cache-format refresh | rebuilt | 3 hits, 1 miss | 38.835 s | 4,430 |
| Immediate repeat | hit | 4 hits, 0 misses | 5.705 s | 4,430 |
| New QGIS Python process | hit | 4 hits, 0 misses | 5.841 s | 4,430 |

These timings use default v0.4.0 settings: CLU/FTW refinement and parcel
splitting off; roads, buildings, and PAD-US Fee exclusions on; hydrography
unavailable in the local folder. Visual review against imagery remains a manual
release gate.

## 2026-07-20 — v0.3.1 fixture matrix

The headless integration test registered the Processing provider, ran the full
minimal consensus-and-carve workflow, and validated geometry, fields, feature
count, and acreage.

| Runtime | Result | Features | Total acres |
|---|---:|---:|---:|
| QGIS 3.34.15 Prizren | Pass | 2 | 489.269 |
| QGIS 3.40.15 Bratislava | Pass | 2 | 489.269 |
| QGIS 3.44.12 Solothurn LTR | Pass | 2 | 489.269 |
| QGIS 4.2.0 Belém do Pará | Pass | 2 | 489.269 |

Tests ran in the corresponding official `qgis/qgis` Linux containers using
`tests/qgis_smoke_test.py` and the included minimal fixture.

QGIS 3.28 remains pending as a manual release test. The public container tag set
used by this project does not currently expose a maintained 3.28 image.

These results prove API and small-fixture compatibility. They do not replace a
complete pilot-county performance and geometry-equivalence test.

## Desktop UI verification

QGIS 3.44.6 Solothurn loaded the development-linked plugin and opened
`Create county field layer - v0.3.0`. The state selector defaulted to Indiana,
the dependent county selector defaulted to Clinton County and listed Indiana
counties, the source-folder picker rendered, and the right-side help panel
displayed the linked detailed data-requirements guide.

The v0.3.1 dependency-free checks additionally verify `.parquet` discovery and
the official case-insensitive `US_XX.parquet` FTW state-name convention. The
installed QGIS 3.44.6 GDAL build exposes both the Parquet and GeoPackage drivers;
a local Processing run created a real `US_IN.parquet`, detected it as Fields of
the World, and completed the fixture workflow successfully.

The official QGIS Docker images in this matrix do not ship the Parquet driver.
Their v0.3.1 smoke tests therefore validate the explicit missing-driver fallback
and then complete the normal two-feature workflow without FTW.
