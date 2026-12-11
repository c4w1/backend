#!/usr/bin/env python3
"""
Export the SQLite catalog (database/sources.db) to data/exports/catalog.json.

The website builds from this export, so SQLite (not the YAML) is what the
site shows. Run after importing:

    python import_sources_to_sqlite.py all
    python export_catalog.py

National-level sources stay in SQLite but not in the export, which lists their ids
under excludedNationalLevel. A source without filters stops the export; see
catalog_scope.py.

Output is deterministic (sorted, no timestamps), so re-running without data
changes produces no diff. Use --check in CI to fail when the committed export
is out of date with the database.

Tract and zip (ZCTA) coverage entries also list the counties they lie in, so the
website can match them to community libraries without a crosswalk of its own:
a tract's county is the first 5 digits of its GEOID, and a ZCTA's counties come
from data/reference/zcta-county.json (see build_zcta_county.py). A ZCTA that is
not in that file stops the export.

Place (city or town) coverage entries carry the place's Census name and its
counties, from data/reference/place-county.json (see build_place_county.py). A
place that is not in that file stops the export.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from catalog_scope import is_national_level, missing_filters_message

SCRIPT_DIR =Path(__file__).resolve().parent
DEFAULT_DB_PATH = SCRIPT_DIR.parent / "database" / "sources.db"
DEFAULT_OUT_PATH = SCRIPT_DIR.parent / "data" / "exports" / "catalog.json"
DEFAULT_ZCTA_PATH = SCRIPT_DIR.parent / "data" / "reference" / "zcta-county.json"
DEFAULT_PLACE_PATH = SCRIPT_DIR.parent / "data" / "reference" / "place-county.json"
EXPORT_VERSION = 1


def _drop_empty(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if value not in (None, "", [], {})}


def load_zcta_counties(path: Path = DEFAULT_ZCTA_PATH) -> dict[str, list[str]]:
    return json.loads(path.read_text(encoding="utf-8"))["zctas"]


def load_places(path: Path = DEFAULT_PLACE_PATH) -> dict[str, dict[str, Any]]:
    """{place GEOID: {"name", "counties"}}; empty until build_place_county.py has written the file."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["places"]


def coverage_entry(
    level: str,
    geoid: str,
    zcta_counties: dict[str, list[str]],
    places: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One exported coverage entry; place, tract and zip entries carry the counties they lie in."""
    entry: dict[str, Any] = {"level": level, "geoid": geoid}
    if level == "place":
        place = (places or {}).get(geoid)
        if not place:
            raise ValueError(
                f"place {geoid} is not in data/reference/place-county.json (run build_place_county.py)"
            )
        entry["name"] = place["name"]
        entry["counties"] = place["counties"]
    elif level == "tract":
        entry["counties"] = [geoid[:5]]
    elif level == "zip":
        counties = zcta_counties.get(geoid)
        if not counties:
            raise ValueError(f"ZCTA {geoid} is not in data/reference/zcta-county.json")
        entry["counties"] = counties
    return entry


def _source_record(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    zcta_counties: dict[str, list[str]],
    places: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    source_id = row["id"]

    filters = conn.execute(
        "SELECT year, state, county, zipcode FROM source_filters WHERE source_id = ?", (source_id,)
    ).fetchone()

    variables = [
        r["variable_name"]
        for r in conn.execute(
            "SELECT variable_name FROM source_variables"
            " WHERE source_id = ? AND visibility = 'frontend' ORDER BY sort_order",
            (source_id,),
        )
    ]

    description_rows = conn.execute(
        "SELECT tag_name, active FROM description_tags WHERE source_id = ? ORDER BY id",
        (source_id,),
    ).fetchall()
    description_tags = [r["tag_name"] for r in description_rows if r["active"]]

    analysis_tags: dict[str, dict[str, bool]] = {}
    for r in conn.execute(
        "SELECT tag_set, tag_name, value FROM analysis_tags"
        " WHERE source_id = ? ORDER BY tag_set, id",
        (source_id,),
    ):
        analysis_tags.setdefault(r["tag_set"], {})[r["tag_name"]] = bool(r["value"])

    coverage = [
        coverage_entry(r["level"], r["geoid"], zcta_counties, places)
        for r in conn.execute(
            "SELECT level, geoid FROM source_coverage WHERE source_id = ? ORDER BY level, geoid",
            (source_id,),
        )
    ]

    location_row = conn.execute(
        "SELECT latitude, longitude, label FROM source_location WHERE source_id = ?", (source_id,)
    ).fetchone()

    record = {
        "id": source_id,
        "title": row["title"],
        "version": row["version"],
        "description": row["description"],
        "about": row["about"],
        "notes": row["notes"],
        "published_date": row["published_date"],
        "provider": _drop_empty(
            {"name": row["provider_name"], "agency": row["provider_agency"], "url": row["website_url"]}
        ),
        "download": _drop_empty(
            {
                "url": row["download_url"],
                "description": row["download_description"],
                "file_size": row["download_file_size"],
                "format": row["download_format"],
                "sheet": int(row["download_sheet"])
                if row["download_sheet"] and row["download_sheet"].isdigit()
                else row["download_sheet"],
                "header_row": row["download_header_row"],
            }
        ),
        "requires_account": bool(row["requires_account"]),
        "sensitive": bool(row["sensitive"]),
        "pipeline_ready": bool(row["pipeline_ready"]),
        "student_suitability": row["student_suitability"],
        "geographic_granularity": row["geographic_granularity"],
        "coverage": coverage,
        "location": _drop_empty(dict(location_row)) if location_row else None,
        "filters": {k: bool(filters[k]) for k in ("year", "state", "county", "zipcode")}
        if filters
        else None,
        "variables": variables,
        "description_tags": description_tags,
        "analysis_tags": analysis_tags,
    }
    # Keep booleans (False is meaningful); drop only missing/empty values.
    return {k: v for k, v in record.items() if isinstance(v, bool) or v not in (None, "", [], {})}


def build_export(
    db_path: Path, zcta_path: Path = DEFAULT_ZCTA_PATH, place_path: Path = DEFAULT_PLACE_PATH
) -> dict[str, Any]:
    zcta_counties = load_zcta_counties(zcta_path)
    places = load_places(place_path)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM sources ORDER BY id").fetchall()
        records = [_source_record(conn, row, zcta_counties, places) for row in rows]
    finally:
        conn.close()

    missing = [r["id"] for r in records if "filters" not in r]
    if missing:
        raise ValueError(missing_filters_message(missing))

    excluded = [r["id"] for r in records if is_national_level(r["filters"])]
    sources = [r for r in records if r["id"] not in excluded]
    return {
        "exportVersion": EXPORT_VERSION,
        "sourceCount": len(sources),
        "excludedNationalLevel": excluded,
        "sources": sources,
    }


def render(export: dict[str, Any]) -> str:
    return json.dumps(export, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--check", action="store_true", help="fail if --out differs from the database")
    args = parser.parse_args()

    if not args.db.exists():
        sys.exit(f"Database not found: {args.db}\nRun: python import_sources_to_sqlite.py all")

    try:
        export = build_export(args.db)
    except ValueError as exc:
        sys.exit(f"ERROR: {exc}")
    text = render(export)

    if args.check:
        current = args.out.read_text(encoding="utf-8").replace("\r\n", "\n") if args.out.exists() else ""
        if current != text:
            sys.exit(f"{args.out} is out of date. Run: python export_catalog.py")
        print(f"{args.out} is up to date.")
        return

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"Exported {export['sourceCount']} source(s) -> {args.out}")


if __name__ == "__main__":
    main()
