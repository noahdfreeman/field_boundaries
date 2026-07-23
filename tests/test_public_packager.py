# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for privacy-safe public review packaging."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.package_public_review import public_path, sanitize_json, sanitize_summary


class PublicReviewSanitizingTests(unittest.TestCase):
    def test_windows_qgis_uri_keeps_filename_and_layer(self):
        value = r"C:\Users\person\OneDrive\data\hydro.gpkg|layername=NHDFlowline"
        self.assertEqual(public_path(value), "hydro.gpkg|layername=NHDFlowline")

    def test_recursive_inventory_paths_are_removed(self):
        inventory = {
            "source_folder": r"C:\Users\person\OneDrive\data",
            "layers": [{"path": r"C:\private\roads.shp"}],
            "ordinary": "CSB",
        }
        cleaned = sanitize_json(inventory)
        self.assertEqual(cleaned["source_folder"], "data")
        self.assertEqual(cleaned["layers"][0]["path"], "roads.shp")
        self.assertEqual(cleaned["ordinary"], "CSB")

    def test_summary_paths_are_reduced_to_names(self):
        summary = (
            "Source folder: C:\\Users\\person\\OneDrive\\data\n"
            "Interactive review: C:\\Users\\person\\run\\field_boundary_review.html\n"
            "Turbine driveway candidates: none created\n"
        )
        cleaned = sanitize_summary(summary)
        self.assertNotIn("Users", cleaned)
        self.assertIn("Source folder: data", cleaned)
        self.assertIn("Interactive review: field_boundary_review.html", cleaned)
        self.assertIn("Turbine driveway candidates: none created", cleaned)


if __name__ == "__main__":
    unittest.main()
