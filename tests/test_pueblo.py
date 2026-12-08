import csv
from datetime import date
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors import pueblo


NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))
DECEMBER = (date(2026, 12, 1), date(2026, 12, 7))
EXPECTED = {
    "2610093": "2026-11-16", "2610095": "2026-11-16", "2610572": "2026-11-30",
    "2610772": "2026-12-03", "2610794": "2026-12-03", "2610796": "2026-12-03",
    "2610939": "2026-12-07",
}
CONTROLS = {
    "2610796": ("2903 W 18TH ST 81003", "Single Family"),
    "2610939": ("415 E 40TH ST 81008", "Commercial"),
}


def _table(heading, records, printed_count):
    header = "<tr>" + "".join(f"<th>{label}</th>" for label in pueblo.COLUMNS) + "</tr>"
    rows = records or [("0",) * len(pueblo.COLUMNS)]
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<h2>{heading}</h2><table>{header}{body}</table>Total Permits: <strong>{printed_count}</strong>"


def _report(records, *, county=(), printed_count=None):
    groups = (records, (), county, (), ())
    totals = (len(records) if printed_count is None else printed_count, 0, len(county), 0, 0)
    tables = "".join(_table(heading, group, total) for heading, group, total in zip(pueblo.HEADINGS, groups, totals))
    return tables + '"e-content/building-permit-pdf-generation.php?startyear=" + "2026-11-01" + "&endyear=" + "2026-11-30"'


def _row(number, work, issued, unit=""):
    return (number, "Applicant", "100", unit, "A ST 81003", "Builder Co", "", work, "$170,000", issued)


def _published(root):
    rows = json.loads((root / "data" / "permits.json").read_text(encoding="utf-8"))["permits"]
    return {(p["jurisdiction"], p["permit_number"]): p["issued_date"] for p in rows}


def _feeds(root):
    return {
        file.name: {item.findtext("guid"): item.findtext("pubDate")
                    for item in ElementTree.parse(file).findall("./channel/item")}
        for file in (root / "feeds").glob("*.xml")
    }


class PuebloTest(TestCase):
    def test_counted_city_scope_excludes_county_accessories_and_commercial_units(self):
        rows = [
            _row("2600001", "101 New Residence", "2026-11-20"),
            _row("2600002", "328 New Coml Bldg", "2026-11-20", unit="222"),
            _row("2600003", "714 Res.Fndtn.Repairs", "2026-11-20"),
        ]
        county = [_row("2600004", "101 New Residence", "2026-11-20")]
        observed, permits = pueblo.parse_report(_report(rows, county=county), *NOVEMBER)
        self.assertEqual(len(observed), 4)
        self.assertEqual([permit.permit_number for permit in permits], ["2600001"])
        self.assertEqual(permits[0].address, "100 A ST 81003")
        self.assertEqual(permits[0].contractor, "Builder Co")
        self.assertIsNone(permits[0].owner)
        self.assertTrue(permits[0].source_url.endswith("startyear=2026-11-20&endyear=2026-11-20"))

    def test_empty_report_distinct_from_short_rows_and_wrong_date(self):
        complete, permits = pueblo.parse_report(_report([]), *NOVEMBER)
        self.assertEqual((complete, permits), ({}, []))
        invalid = _row("2600001", "101 New Residence", "2026-12-01")
        with self.assertRaisesRegex(ValueError, "outside the requested window"):
            pueblo.parse_report(_report([invalid]), *NOVEMBER)
        with self.assertRaisesRegex(ValueError, "printed subtotal"):
            pueblo.parse_report(_report([], printed_count=1), *NOVEMBER)

    @skipUnless(os.environ.get("PUEBLO_HOSTED_ACCEPTANCE"), "requires the public issued-report forms")
    def test_hosted_report_and_isolated_publication(self):
        with pueblo.new_session() as session:
            for window, expected in ((NOVEMBER, 51), (DECEMBER, 19)):
                observed, selected = pueblo.fetch_window(session, *window)
                normal_observed, normal_selected = pueblo.fetch_window(session, *window, report_type="Normal")
                self.assertEqual((observed, selected), (normal_observed, normal_selected))
                self.assertEqual(len(observed), expected)
            result = pueblo.PuebloCollector().collect(session, today=DECEMBER[-1])
            self.assertEqual({p.permit_number: p.issued_date for p in result.permits}, EXPECTED)
            self.assertIn("70 dated records reconciled", result.note)
            for permit in result.permits:
                if permit.permit_number in CONTROLS:
                    self.assertEqual((permit.address, permit.building_use), CONTROLS[permit.permit_number])
                    with session.get(permit.source_url, timeout=(8, 25), allow_redirects=False) as evidence:
                        self.assertEqual(evidence.status_code, 200)
                        self.assertTrue(evidence.content.startswith(b"%PDF-"))
                    print(permit.permit_number, permit.issued_date, permit.address, permit.source_url)

        with TemporaryDirectory() as temp:
            root = Path(temp)
            original = Path("public")
            shutil.copytree("data", root / "data")
            shutil.copytree(original, root / "public")
            before = _published(original)
            expected = {**before, **{(p.jurisdiction, p.permit_number): p.issued_date for p in result.permits}}
            with patch.object(pipeline, "COLLECTORS", [pueblo.PuebloCollector()]), patch.object(
                pueblo.PuebloCollector, "collect", side_effect=(result, result, RuntimeError("HTTP 503")),
            ):
                success, repeat, failure = (pipeline.run(root) for _ in range(3))
            public = root / "public"
            self.assertEqual(_published(public), expected)
            self.assertEqual(success["sources"][0]["technical_status"], "ok")
            self.assertEqual(failure["sources"][0]["technical_status"], "error")
            self.assertEqual(failure["sources"][0]["last_success_at"], repeat["sources"][0]["last_success_at"])
            self.assertEqual(failure["sources"][0]["cached_records"], 7)
            with (public / "data" / "permits.csv").open(encoding="utf-8", newline="") as stream:
                imported = {(row["jurisdiction"], row["permit_number"]): row["issued_date"]
                            for row in csv.DictReader(stream)}
            self.assertEqual(imported, expected)
            before_feeds, feeds = _feeds(original), _feeds(public)
            self.assertEqual(len(feeds), 5)
            self.assertEqual(before_feeds.keys(), feeds.keys())
            for name, existing in before_feeds.items():
                for identity in existing.keys() & feeds[name].keys():
                    self.assertEqual(feeds[name][identity], existing[identity])
            self.assertIn("CO|pueblo and boone|2610796", feeds["single-family.xml"])
            self.assertIn("CO|pueblo and boone|2610939", feeds["commercial.xml"])
