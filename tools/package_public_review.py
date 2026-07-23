# SPDX-License-Identifier: GPL-3.0-or-later
"""Create a lightweight, public-safe ZIP from one completed county run."""

from __future__ import annotations

import argparse, json, re, shutil, tempfile, zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

try:
    from shapely.geometry import mapping, shape
except ImportError:
    mapping = shape = None

EXCLUDED = {"clu.js", "parcels.js"}
FINAL_FILES = {"final_fields_hydro_carved.js", "final_fields_no_hydro.js"}
KEEP = {"field_id", "ag_source", "cult_pct", "acres", "irr_pct", "solar_pct",
        "cdl25_crop1", "cdl25_pct1", "cdl25_crop2", "cdl25_pct2", "cdl25_crop3", "cdl25_pct3",
        "cdl24_crop1", "cdl24_pct1", "cdl24_crop2", "cdl24_pct2", "cdl24_crop3", "cdl24_pct3"}


def public_path(value: str) -> str:
    """Reduce an absolute local path or QGIS URI to its public-safe filename."""
    source, separator, suffix = value.partition("|")
    if re.match(r"^[A-Za-z]:[\\/]", source):
        filename = PureWindowsPath(source).name
    elif source.startswith("/"):
        filename = PurePosixPath(source).name
    else:
        return value
    return filename + (separator + suffix if separator else "")


def sanitize_json(value):
    """Recursively remove absolute filesystem paths from exported metadata."""
    if isinstance(value, dict):
        return {key: sanitize_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_json(item) for item in value]
    if isinstance(value, str):
        return public_path(value)
    return value


def sanitize_summary(text: str) -> str:
    """Replace absolute path values in the human-readable run summary."""
    lines = []
    for line in text.splitlines():
        label, separator, value = line.partition(": ")
        if separator:
            line = label + separator + public_path(value)
        lines.append(line)
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def read_js(path: Path):
    text = path.read_text(encoding="utf-8")
    position = text.rfind(" = ")
    if position < 0:
        raise ValueError(f"Unrecognized review JavaScript: {path}")
    return text[:position + 3], json.loads(text[position + 3:].strip().removesuffix(";"))


def optimize_js(source: Path, destination: Path, tolerance: float) -> set[str]:
    prefix, collection = read_js(source)
    sources: set[str] = set()
    for feature in collection.get("features", []):
        properties = feature.get("properties") or {}
        if source.name in FINAL_FILES:
            sources.add(str(properties.get("ag_source", "")))
            feature["properties"] = {key: value for key, value in properties.items() if key in KEEP}
        if tolerance and shape is not None and feature.get("geometry"):
            geometry = shape(feature["geometry"]).simplify(tolerance, preserve_topology=True)
            feature["geometry"] = mapping(geometry)
    destination.write_text(prefix + json.dumps(collection, separators=(",", ":")) + ";\n", encoding="utf-8")
    return sources


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_folder", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--county-label", required=True)
    parser.add_argument("--attribution", type=Path)
    args = parser.parse_args()
    run = args.run_folder.resolve()
    data_source = run / "field_boundary_review_data"
    if not (run / "field_boundary_review.html").is_file() or not data_source.is_dir():
        raise SystemExit("The run folder does not contain a complete HTML review")
    with tempfile.TemporaryDirectory(prefix="field_boundary_public_review_") as temporary:
        root = Path(temporary) / re.sub(r"[^A-Za-z0-9_-]+", "-", args.county_label).strip("-")
        data_out = root / "field_boundary_review_data"
        data_out.mkdir(parents=True)
        final_sources: set[str] = set()
        for source in data_source.iterdir():
            if not source.is_file() or source.name in EXCLUDED or source.name.endswith(".aux.xml"):
                continue
            destination = data_out / source.name
            if source.suffix.lower() == ".js":
                final_sources |= optimize_js(source, destination, 0.00001 if source.name in FINAL_FILES else 0.000025)
            else:
                shutil.copy2(source, destination)
        if "CLU" in final_sources:
            raise SystemExit("Refusing public export: regenerate the county without CLU-derived fields")
        html = (run / "field_boundary_review.html").read_text(encoding="utf-8")
        html = re.sub(r'^.*field_boundary_review_data/(?:clu|parcels)\.js.*\n?', '', html, flags=re.M)
        (root / "field_boundary_review.html").write_text(html, encoding="utf-8")
        inventory_path = run / "input_inventory.json"
        if inventory_path.is_file():
            inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
            (root / inventory_path.name).write_text(
                json.dumps(sanitize_json(inventory), indent=2) + "\n",
                encoding="utf-8",
            )
        summary_path = run / "run_summary.txt"
        if summary_path.is_file():
            (root / summary_path.name).write_text(
                sanitize_summary(summary_path.read_text(encoding="utf-8")),
                encoding="utf-8",
            )
        if args.attribution and args.attribution.is_file():
            shutil.copy2(args.attribution, root / "DATA_ATTRIBUTION.md")
        else:
            (root / "DATA_ATTRIBUTION.md").write_text("# Data attribution\n\nComplete before publication.\n", encoding="utf-8")
        (root / "START_HERE.html").write_text(
            "<!doctype html><meta charset='utf-8'><title>Field Boundary Review</title>"
            f"<h1>{args.county_label}</h1><p>Extract this ZIP, then <a href='field_boundary_review.html'>"
            "open the interactive review</a>. Online basemaps require internet access.</p>", encoding="utf-8")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in root.rglob("*"):
                if path.is_file(): archive.write(path, path.relative_to(root.parent).as_posix())
    print(args.output)


if __name__ == "__main__":
    main()

