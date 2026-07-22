# SPDX-License-Identifier: GPL-3.0-or-later
"""Ensure a release tag and plugin metadata version agree."""

import configparser
import sys
from pathlib import Path

tag = sys.argv[1]
version = tag.removeprefix("v")
parser = configparser.ConfigParser(interpolation=None)
parser.read(Path(__file__).parents[1] / "field_boundary_tools" / "metadata.txt", encoding="utf-8")
actual = parser["general"]["version"]
if version != actual:
    raise SystemExit(f"Tag {tag} does not match plugin version {actual}")
print(actual)

