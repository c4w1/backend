#!/usr/bin/env python3
"""
Build data/reference/place-county.json: each Census place (city, town, village or
census designated place), its name, and the counties it lies in.

A source with `coverage: [{level: place, fips: "4740000"}]` covers one place. The code is
the 7-digit place GEOID: 2-digit state FIPS plus 5-digit place FIPS (4740000 is
Knoxville, TN). export_catalog.py adds the place's name and counties to the catalog
export, so the website can label it and match it to community libraries by county.

Sources (U.S. Census Bureau 2020 place reference files, public domain, one per state):
  https://www2.census.gov/geo/docs/reference/codes2020/place/st47_tn_place2020.txt
Each row names the counties a place lies in, separated by "~~~". Names are matched to
county GEOIDs through geo-vocabulary.json within the place's state.

Connecticut's 2020 file names the old counties, but the website's county list uses the
2022 planning regions, so Connecticut places are left out for now. Places whose county
names can't be matched are left out and counted in the summary.

Usage:
    python build_place_county.py                 # download from census.gov
    python build_place_county.py --from <dir>    # read the stNN_xx_place2020.txt files downloaded by hand
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
DEFAULT_OUT = ROOT / "data" / "reference" / "place-county.json"
DEFAULT_VOCABULARY = ROOT / "data" / "reference" / "geo-vocabulary.json"

URL_PATTERN = "https://www2.census.gov/geo/docs/reference/codes2020/place/st{fips}_{usps}_place2020.txt"
PLACE_VINTAGE = 2020
# FUNCSTAT values for places that no longer exist or never governed anything.
SKIPPED_STATUS = {"F", "I"}


def file_name(state: dict) -> str:
    return URL_PATTERN.format(fips=state["geoid"], usps=state["usps"].lower()).rsplit("/", 1)[-1]


def read_text(state: dict, from_dir: Path | None) -> str:
    if from_dir is not None:
        raw = (from_dir / file_name(state)).read_bytes()
    else:
        url = URL_PATTERN.format(fips=state["geoid"], usps=state["usps"].lower())
        with urllib.request.urlopen(url, timeout=300) as response:
            raw = response.read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def county_lookup(vocabulary: dict) -> dict[str, dict[str, str]]:
    """{state FIPS: {county name: county GEOID}} from geo-vocabulary.json."""
    lookup: dict[str, dict[str, str]] = {}
    for county in vocabulary["counties"]:
        lookup.setdefault(county["geoid"][:2], {})[county["name"]] = county["geoid"]
    return lookup


def places_in_state(text: str, counties_by_name: dict[str, str]) -> tuple[dict[str, dict], list[str]]:
    """Places in one state file, and the GEOIDs of places left out because a county didn't match."""
    places: dict[str, dict] = {}
    unmatched: list[str] = []
    for row in csv.DictReader(io.StringIO(text), delimiter="|"):
        if (row.get("FUNCSTAT") or "").strip() in SKIPPED_STATUS:
            continue
        geoid = f'{row["STATEFP"].strip()}{row["PLACEFP"].strip()}'
        names = [name.strip() for name in (row.get("COUNTIES") or "").split("~~~") if name.strip()]
        counties = [counties_by_name.get(name) for name in names]
        if not names or None in counties:
            unmatched.append(geoid)
            continue
        places[geoid] = {"name": row["PLACENAME"].strip(), "counties": sorted(set(counties))}
    return places, unmatched


def build(texts: dict[str, str], vocabulary: dict) -> tuple[dict[str, dict], dict[str, int]]:
    """`texts` is {state FIPS: file text}. Returns (places, {state FIPS: places left out})."""
    lookup = county_lookup(vocabulary)
    places: dict[str, dict] = {}
    left_out: dict[str, int] = {}
    for state_fips, text in texts.items():
        found, unmatched = places_in_state(text, lookup.get(state_fips, {}))
        places.update(found)
        if unmatched:
            left_out[state_fips] = len(unmatched)
    return dict(sorted(places.items())), left_out


def render(places: dict[str, dict]) -> str:
    """One place per line so a new vintage gives a readable diff."""
    header = {
        "vintage": PLACE_VINTAGE,
        "source": URL_PATTERN,
        "note": "Written by pythonscripts/build_place_county.py; don't edit by hand. "
        "Each 7-digit place GEOID with its Census name and the counties it lies in.",
    }
    lines = [json.dumps(header, ensure_ascii=False)[:-1] + ',\n  "places": {']
    items = [f'    "{geoid}": {json.dumps(place, ensure_ascii=False)}' for geoid, place in places.items()]
    lines.append(",\n".join(items))
    lines.append("  }\n}\n")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="from_dir", type=Path, help="directory with the state files downloaded by hand")
    parser.add_argument("--vocabulary", type=Path, default=DEFAULT_VOCABULARY)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    vocabulary = json.loads(args.vocabulary.read_text(encoding="utf-8"))
    texts: dict[str, str] = {}
    for state in vocabulary["states"]:
        try:
            texts[state["geoid"]] = read_text(state, args.from_dir)
        except OSError as exc:
            sys.exit(
                f"Could not read {file_name(state)}: {exc}\n"
                "Download the state files by hand and use --from <dir>."
            )

    places, left_out = build(texts, vocabulary)
    args.out.write_text(render(places), encoding="utf-8", newline="\n")
    print(f"Wrote {len(places)} places -> {args.out}")
    if left_out:
        detail = ", ".join(f"{fips}: {count}" for fips, count in sorted(left_out.items()))
        print(f"Left out (county names not in geo-vocabulary.json), by state FIPS: {detail}")


if __name__ == "__main__":
    main()
