# Contributing

Contributions are welcome through the public repository.

## Development rules

- Keep network acquisition separate from the field-layer generator.
- Do not commit private CLU, parcel, owner, farm-management, or production
  boundary data.
- Use synthetic or clearly redistributable fixtures in tests.
- Preserve QGIS 3.28 compatibility unless a documented major release changes
  the minimum.
- Query live Processing parameter definitions instead of adding hard-coded
  version branches for optional parameters.
- Add or update a fixture assertion when changing geometry operations.
- Do not commit `__pycache__`, compiled Python files, QGIS profiles, downloaded
  rasters, or generated plugin ZIPs.

## Before submitting a change

Run:

```powershell
python -m compileall -q field_boundary_tools tests tools
python -m unittest discover -s tests -p "test_*.py"
python tools\package_qgis_plugin.py
```

Changes to geometry behavior should also run `tests/qgis_smoke_test.py` in at
least QGIS 3.44 LTR and QGIS 4.2. Pull requests run the broader container matrix.

Describe any intentional change in feature count, acreage, topology, or field ID
generation in the pull request.

## Licensing

By contributing, you agree that your contribution is licensed under the
project's GPL-3.0-or-later license. A contributor-license-agreement workflow may
be added before accepting third-party contributions intended for dual licensing.


