# QGIS compatibility policy

## Support contract

| QGIS version | Support level | Verification |
|---|---|---|
| 4.2 | Primary | Automated headless smoke test plus manual release QA |
| 3.44 LTR | Primary | Automated headless smoke test plus manual release QA |
| 3.40 | Compatible | Automated headless smoke test |
| 3.34 | Compatible | Automated headless smoke test |
| 3.28 | Minimum | Required manual release test |
| Earlier than 3.28 | Unsupported | Generator stops with a clear version error |

The plugin metadata declares `qgisMinimumVersion=3.28` and
`qgisMaximumVersion=4.99`. The plugin remains marked experimental until the
complete pilot-county integration test passes on every target version.

## How compatibility is maintained

QGIS Processing algorithms gain optional parameters between releases. Before
each child algorithm runs, the generator reads that algorithm's parameter
definitions from the live Processing registry and removes parameters the
installed version does not recognize. This currently handles parameters such as
`CONVERT_CURVED_GEOMETRIES` and `SEPARATE_DISJOINT` without version-specific
copies of the workflow.

Geometry repair uses the linework method (`METHOD=0`) when the installed QGIS
exposes a repair-method selector. On versions without that selector, the
parameter is omitted and the available default is used. This avoids requiring
the newer GEOS structure-repair implementation.

The generator also performs a startup preflight for every required native
Processing algorithm. Missing capabilities are reported before county data is
processed.

GeoParquet is an optional input capability because GDAL driver packaging varies
between QGIS distributions. When the Parquet driver is available, official FTW
files named `US_XX.parquet` are read directly. When it is unavailable, the tool
stops with a clear GeoPackage-conversion fallback instead of silently omitting
the selected state's FTW data. Core processing remains supported without FTW.

## Output-equivalence standard

"Runs successfully" is not enough for geospatial compatibility. A supported
release must also satisfy these checks on the same fixture:

- output layer opens and contains valid polygon geometry;
- expected fields `ag_source`, `field_id`, `county_fips`, and `acres` exist;
- expected feature count is unchanged;
- total acreage remains inside the fixture tolerance;
- no new sub-threshold slivers are produced;
- the HTML review, CSB JavaScript, and final-field JavaScript are created and
  the review metadata matches the output feature count;
- a pilot-county symmetric-difference comparison stays within the approved
  tolerance established before the first stable release.

`tests/qgis_smoke_test.py` enforces the small-fixture checks.
`tests/qgis_pilot_benchmark.py` runs a real local county, reports cache
hits/misses and runtime, and leaves its timestamped outputs available for visual
review. Cross-version pilot-county tolerances still require reviewed imagery.

## Running the matrix

Dependency-free checks:

```powershell
python -m unittest discover -s tests -p "test_*.py"
python tools\package_qgis_plugin.py
```

Local pilot benchmark (inside QGIS Python):

```powershell
$env:FIELD_BOUNDARY_PILOT_DATA = "C:\path\to\source_data"
$env:FIELD_BOUNDARY_BENCHMARK_RUNS = "2"
& "C:\path\to\OSGeo4W\bin\python-qgis.bat" tests\qgis_pilot_benchmark.py
```

GitHub Actions runs the headless fixture against official `qgis/qgis` container
tags for 3.34, 3.40, 3.44, and 4.2. QGIS 3.28 must be tested manually using an
installed desktop build before a stable release.

