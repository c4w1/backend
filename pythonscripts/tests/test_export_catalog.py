"""Tests for export_catalog.py. Run: python3 -m unittest discover -s pythonscripts/tests"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import textwrap
import unittest
from contextlib import closing
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import export_catalog  # noqa: E402
import import_sources_to_sqlite as importer  # noqa: E402

SCHEMA = SCRIPTS.parent / "database" / "schema.sql"


class ExportCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "sources.db"
        yml = self.dir / "a.yml"
        yml.write_text(textwrap.dedent("""
            id: a-source
            title: A Source
            description: Card text.
            provider: {name: Agency, url: "https://example.gov"}
            filters: {year: false, state: true, county: true, zipcode: false}
            download: {url: "https://example.gov/a.zip", format: zip/xlsx}
            sensitive: false
            student_suitability: not_suitable
            geographic_granularity: county
            coverage: [{level: county, fips: "47093"}, {level: nation}]
            location: {latitude: 35.99, longitude: -83.94, label: Knox}
            description_tags: [education, housing]
            pedagogical_tags: {civic-education: true}
        """), encoding="utf-8")
        plain = self.dir / "b.yml"
        plain.write_text("id: b-source\ntitle: B Source\nfilters: {zipcode: true}\n", encoding="utf-8")
        importer.import_files([yml, plain], self.db, SCHEMA)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_export_shape(self) -> None:
        export = export_catalog.build_export(self.db)
        self.assertEqual(export["sourceCount"], 2)
        a, b = export["sources"]
        self.assertEqual(a["id"], "a-source")
        self.assertEqual(a["coverage"], [{"level": "county", "geoid": "47093"}, {"level": "nation", "geoid": "US"}])
        self.assertEqual(a["location"], {"latitude": 35.99, "longitude": -83.94, "label": "Knox"})
        self.assertEqual(a["student_suitability"], "not_suitable")
        self.assertEqual(a["geographic_granularity"], "county")
        self.assertEqual(a["download"], {"url": "https://example.gov/a.zip", "format": "zip/xlsx"})
        self.assertNotIn("download", b)
        self.assertEqual(a["description_tags"], ["education", "housing"])
        self.assertEqual(a["analysis_tags"], {"pedagogical_tags": {"civic-education": True}})
        self.assertIs(a["sensitive"], False)
        self.assertEqual(b["student_suitability"], "unreviewed")
        self.assertNotIn("coverage", b)
        self.assertNotIn("location", b)

    def test_export_sheet_and_header_row(self) -> None:
        named = self.dir / "c.yml"
        named.write_text(
            'id: c-source\ntitle: C\ndownload: {url: "https://x.gov/a.xlsx", sheet: Data, header_row: 4}\nfilters: {county: true}\n',
            encoding="utf-8",
        )
        indexed = self.dir / "d.yml"
        indexed.write_text(
            'id: d-source\ntitle: D\ndownload: {url: "https://x.gov/a.xlsx", sheet: 1}\nfilters: {county: true}\n', encoding="utf-8"
        )
        unset = self.dir / "e.yml"
        unset.write_text('id: e-source\ntitle: E\ndownload: {url: "https://x.gov/a.csv"}\nfilters: {county: true}\n', encoding="utf-8")
        importer.import_files([named, indexed, unset], self.db, SCHEMA)
        by_id = {s["id"]: s for s in export_catalog.build_export(self.db)["sources"]}
        self.assertEqual(by_id["c-source"]["download"]["sheet"], "Data")
        self.assertIs(type(by_id["c-source"]["download"]["header_row"]), int)
        self.assertEqual(by_id["c-source"]["download"]["header_row"], 4)
        self.assertEqual(by_id["d-source"]["download"]["sheet"], 1)
        self.assertIs(type(by_id["d-source"]["download"]["sheet"]), int)
        self.assertNotIn("header_row", by_id["d-source"]["download"])
        self.assertNotIn("sheet", by_id["e-source"]["download"])
        self.assertNotIn("header_row", by_id["e-source"]["download"])

    def test_export_is_deterministic(self) -> None:
        first = export_catalog.render(export_catalog.build_export(self.db))
        second = export_catalog.render(export_catalog.build_export(self.db))
        self.assertEqual(first, second)
        self.assertNotIn("imported_at", first)
        json.loads(first)

    def add_source(self, body: str) -> None:
        path = self.dir / "extra.yml"
        path.write_text(body, encoding="utf-8")
        importer.import_files([path], self.db, SCHEMA)

    def test_national_level_sources_are_left_out_but_stay_in_sqlite(self) -> None:
        self.add_source("id: us-totals\ntitle: US\nfilters: {year: true, state: false, county: false, zipcode: false}\n")
        export = export_catalog.build_export(self.db)
        self.assertEqual([s["id"] for s in export["sources"]], ["a-source", "b-source"])
        self.assertEqual(export["sourceCount"], 2)
        self.assertEqual(export["excludedNationalLevel"], ["us-totals"])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT id FROM sources WHERE id = 'us-totals'").fetchone(), ("us-totals",))

    def test_tract_and_zip_coverage_lists_their_counties(self) -> None:
        self.add_source(
            "id: sub-county\ntitle: S\nfilters: {zipcode: true}\ngeographic_granularity: zip\n"
            "coverage:\n  - {level: tract, fips: '47093004600'}\n  - {level: zip, zcta: '37801'}\n"
        )
        by_id = {s["id"]: s for s in export_catalog.build_export(self.db)["sources"]}
        self.assertEqual(
            by_id["sub-county"]["coverage"],
            [
                {"level": "tract", "geoid": "47093004600", "counties": ["47093"]},
                # ZCTA 37801 (Maryville, TN) crosses from Blount County into Monroe County.
                {"level": "zip", "geoid": "37801", "counties": ["47009", "47123"]},
            ],
        )

    def test_place_coverage_lists_its_name_and_counties(self) -> None:
        self.add_source(
            "id: city\ntitle: C\nfilters: {county: true}\ngeographic_granularity: place\n"
            "coverage:\n  - {level: place, fips: '4725760'}\n"
        )
        places = self.dir / "place-county.json"
        places.write_text(
            json.dumps({"places": {"4725760": {"name": "Farragut town", "counties": ["47093", "47105"]}}}),
            encoding="utf-8",
        )
        export = export_catalog.build_export(self.db, place_path=places)
        by_id = {s["id"]: s for s in export["sources"]}
        self.assertEqual(
            by_id["city"]["coverage"],
            [{"level": "place", "geoid": "4725760", "name": "Farragut town", "counties": ["47093", "47105"]}],
        )

    def test_unknown_place_stops_the_export(self) -> None:
        self.add_source("id: p\ntitle: P\nfilters: {county: true}\ncoverage:\n  - {level: place, fips: '4740000'}\n")
        with self.assertRaisesRegex(ValueError, "place 4740000"):
            export_catalog.build_export(self.db, place_path=self.dir / "missing.json")

    def test_county_coverage_has_no_county_list(self) -> None:
        a = export_catalog.build_export(self.db)["sources"][0]
        self.assertNotIn("counties", a["coverage"][0])

    def test_unknown_zcta_stops_the_export(self) -> None:
        self.add_source("id: z\ntitle: Z\nfilters: {zipcode: true}\ncoverage:\n  - {level: zip, zcta: '00000'}\n")
        with self.assertRaisesRegex(ValueError, "ZCTA 00000"):
            export_catalog.build_export(self.db)

    def test_a_source_without_filters_stops_the_export(self) -> None:
        self.add_source("id: no-filters\ntitle: N\n")
        with self.assertRaisesRegex(ValueError, "no-filters"):
            export_catalog.build_export(self.db)


if __name__ == "__main__":
    unittest.main()
