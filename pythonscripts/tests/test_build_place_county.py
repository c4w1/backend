"""Tests for build_place_county.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_place_county as build  # noqa: E402

HEADER = "STATE|STATEFP|PLACEFP|PLACENS|PLACENAME|TYPE|CLASSFP|FUNCSTAT|COUNTIES"
VOCABULARY = {
    "states": [{"geoid": "47", "name": "Tennessee", "usps": "TN"}, {"geoid": "09", "name": "Connecticut", "usps": "CT"}],
    "counties": [
        {"geoid": "47093", "name": "Knox County", "state": "TN"},
        {"geoid": "47105", "name": "Loudon County", "state": "TN"},
        {"geoid": "47009", "name": "Blount County", "state": "TN"},
        {"geoid": "09110", "name": "Capitol Planning Region", "state": "CT"},
        # Same name in another state: must not match a Tennessee place.
        {"geoid": "21121", "name": "Knox County", "state": "KY"},
    ],
}


def table(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def test_places_get_their_names_and_county_codes():
    tennessee = table(
        "TN|47|40000|02404842|Knoxville city|INCORPORATED PLACE|C1|A|Knox County",
        "TN|47|25760|02406494|Farragut town|INCORPORATED PLACE|C1|A|Knox County~~~Loudon County",
        "TN|47|46380|02405036|Maryville city|INCORPORATED PLACE|C1|A|Blount County",
    )
    places, left_out = build.build({"47": tennessee}, VOCABULARY)
    assert places == {
        "4725760": {"name": "Farragut town", "counties": ["47093", "47105"]},
        "4740000": {"name": "Knoxville city", "counties": ["47093"]},
        "4746380": {"name": "Maryville city", "counties": ["47009"]},
    }
    assert left_out == {}


def test_census_designated_places_are_kept_and_defunct_ones_dropped():
    tennessee = table(
        "TN|47|58080|02402738|Powell CDP|CENSUS DESIGNATED PLACE|U1|S|Knox County",
        "TN|47|99999|00000000|Gone city|INCORPORATED PLACE|C1|I|Knox County",
    )
    places, _ = build.build({"47": tennessee}, VOCABULARY)
    assert list(places) == ["4758080"]


def test_a_place_whose_county_is_not_in_the_vocabulary_is_left_out():
    # Connecticut's 2020 file names the old counties, not the 2022 planning regions.
    connecticut = table("CT|09|37000|02378277|Hartford city|INCORPORATED PLACE|C5|A|Hartford County")
    places, left_out = build.build({"09": connecticut}, VOCABULARY)
    assert places == {}
    assert left_out == {"09": 1}


def test_county_names_are_matched_within_the_state():
    kentucky_vocabulary = {**VOCABULARY, "counties": [c for c in VOCABULARY["counties"] if c["state"] == "KY"]}
    tennessee = table("TN|47|40000|02404842|Knoxville city|INCORPORATED PLACE|C1|A|Knox County")
    places, left_out = build.build({"47": tennessee}, kentucky_vocabulary)
    assert places == {} and left_out == {"47": 1}


def test_file_names_follow_the_census_pattern():
    assert build.file_name({"geoid": "47", "usps": "TN"}) == "st47_tn_place2020.txt"


def test_render_is_valid_json():
    places = {"4740000": {"name": "Knoxville city", "counties": ["47093"]}}
    data = json.loads(build.render(places))
    assert data["places"] == places
    assert data["vintage"] == build.PLACE_VINTAGE


def test_render_keeps_accented_names():
    places = {"3524880": {"name": "Española city", "counties": ["35039"]}}
    assert "Española" in build.render(places)
