# SPDX-License-Identifier: GPL-3.0-or-later
"""Reject malformed or unsafe plugin release archives."""

import sys
import zipfile
from pathlib import Path

archive_path = Path(sys.argv[1])
forbidden = {"user-history.db", ".field_boundary_cache", "__pycache__"}
with zipfile.ZipFile(archive_path) as archive:
    names = archive.namelist()
    if not names or any(not name.startswith("field_boundary_tools/") for name in names):
        raise SystemExit("Archive must contain one field_boundary_tools top-level directory")
    for name in names:
        parts = set(Path(name).parts)
        if parts & forbidden or name.endswith((".pyc", ".pyo")):
            raise SystemExit(f"Forbidden archive member: {name}")
print(f"validated {archive_path}")

