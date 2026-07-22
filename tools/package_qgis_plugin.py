# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate and package Field Boundary Tools as a QGIS-installable ZIP."""

from __future__ import annotations

import configparser
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "field_boundary_tools"
DIST = ROOT / "dist"
REQUIRED = {
    "__init__.py",
    "compat.py",
    "county_catalog.js",
    "create_field_layer.py",
    "data_discovery.py",
    "DATA_REQUIREMENTS.html",
    "DATA_REQUIREMENTS.md",
    "LICENSE",
    "location_catalog.py",
    "location_widgets.py",
    "metadata.txt",
    "plugin.py",
    "provider.py",
    "README.md",
}


def main() -> None:
    missing = sorted(name for name in REQUIRED if not (PLUGIN / name).is_file())
    if missing:
        raise SystemExit(f"Plugin is missing required files: {', '.join(missing)}")
    county_catalog = PLUGIN / "county_catalog"
    if len(list(county_catalog.glob("*.json"))) != 52:
        raise SystemExit("Plugin county catalog must contain 52 state/territory files")

    parser = configparser.ConfigParser(interpolation=None)
    parser.read(PLUGIN / "metadata.txt", encoding="utf-8")
    metadata = parser["general"]
    required_metadata = (
        "name",
        "version",
        "qgisMinimumVersion",
        "qgisMaximumVersion",
        "description",
        "about",
        "author",
        "email",
        "repository",
        "tracker",
    )
    blank = [key for key in required_metadata if not metadata.get(key, "").strip()]
    if blank:
        raise SystemExit(f"Plugin metadata is blank: {', '.join(blank)}")

    DIST.mkdir(exist_ok=True)
    output = DIST / f"field_boundary_tools-{metadata['version']}.zip"
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(PLUGIN.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
                continue
            relative = path.relative_to(ROOT)
            archive.write(path, relative.as_posix())
    print(output)


if __name__ == "__main__":
    main()

