from datetime import date, datetime
import csv
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.classify import classify_permit
from colorado_permits.collectors.base import new_session
from colorado_permits.collectors.westminster import WestminsterCollector


CONTROLS = {
    "BLDG26-4765": "10170 AMES ST",
    "BLDG26-4767": "10168 AMES ST",
    "BLDG26-5246": "10142 AMES ST",
    "BLDG26-5247": "10140 AMES ST",
}
ISSUE_DAY = date(2026, 12, 8)


def public_records(root):
    data = json.loads((root / "data" / "permits.json").read_text(encoding="utf-8"))
    return {(row["jurisdiction"], row["permit_number"]): row["issued_date"] for row in data["permits"]}


def rss_records(root):
    return {
        path.name: {item.findtext("guid"): item.findtext("pubDate")
                    for item in ElementTree.parse(path).findall("channel/item")}
        for path in (root / "feeds").glob("*.xml")
    }


def issued_map(rows):
    return {row["Permit #"]: datetime.strptime(row["Issued Date"].strip(), "%m/%d/%Y").date()
            for row in rows}


class WestminsterTests(unittest.TestCase):
    def test_official_issue_day_and_narrow_scope(self):
        common = {"Issued Date": "12/08/2026", "Permit Type": "RESIDENTIAL NEW",
                  "Permit Sub Type": "SINGLE FAMILY ATTACHED", "Address": "10170 AMES ST"}
        rows = [
            {**common, "Permit #": "BLDG26-4765"},
            {**common, "Permit #": "BLDG26-1234", "Permit Type": "COMMERCIAL", "Permit Sub Type": "BUILDING"},
            {**common, "Permit #": "BLDG26-1235", "Permit Type": "RESIDENTIAL EXTERIOR"},
            {**common, "Permit #": "BLDG26-1236", "Issued Date": "12/09/2026"},
        ]
        collector = WestminsterCollector()
        with patch.object(collector, "_issued_rows", return_value=rows):
            result = collector.collect(object(), today=ISSUE_DAY)
        self.assertEqual(len(result.permits), 1)
        permit = classify_permit(result.permits[0])
        self.assertEqual(permit.key, "CO|westminster|bldg26-4765")
        self.assertEqual(permit.classification, "SINGLE_FAMILY")
        self.assertEqual(permit.issued_date, ISSUE_DAY.isoformat())
        self.assertEqual(permit.status, "Issuance recorded")
        self.assertIn("ActivityNo=BLDG26-4765", permit.source_url)
        self.assertIn("1 issue dates after collection", result.note)

    @unittest.skipUnless(os.environ.get("WESTMINSTER_HOSTED_ACCEPTANCE"), "Hosted public source check")
    def test_official_windows_and_failed_refresh_retention(self):
        collector = WestminsterCollector()
        older, newer = date(2026, 11, 25), date(2026, 12, 1)
        with new_session() as session:
            earlier_rows = issued_map(collector._issued_rows(session, older))
            later_rows = issued_map(collector._issued_rows(session, newer))
            earlier_days = {pid: day for pid, day in earlier_rows.items() if older <= day <= ISSUE_DAY}
            later_days = {pid: day for pid, day in later_rows.items() if newer <= day <= ISSUE_DAY}
            self.assertEqual({pid: day for pid, day in earlier_days.items() if day >= newer}, later_days)
            self.assertGreater(len(earlier_days), len(later_days))
            result = collector.collect(session, today=ISSUE_DAY)
            repeated = {row.permit_number: row for row in result.permits}
            for pid, address in CONTROLS.items():
                self.assertEqual(earlier_days[pid], ISSUE_DAY)
                permit = repeated[pid]
                self.assertEqual(permit.address, address)
                self.assertEqual(permit.issued_date, ISSUE_DAY.isoformat())
                with session.get(permit.source_url, timeout=(8, 25), allow_redirects=False) as response:
                    response.raise_for_status()
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(pid, response.text)
                    self.assertIn(address, response.text)
                    self.assertIn("SINGLE FAMILY ATTACHED", response.text)
                    self.assertRegex(response.text, r"12/0?8/2026")
            print(f"Westminster reconciled {len(earlier_days)} and {len(later_days)} dated IDs, "
                  f"with {len(repeated)} new attached-home permits through {ISSUE_DAY}.")

        origin = Path("public")
        before = public_records(origin)
        before_feed = rss_records(origin)
        expected = {**before, **{(p.jurisdiction, p.permit_number): p.issued_date for p in result.permits}}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree("data", root / "data")
            shutil.copytree(origin, root / "public")
            with patch.object(pipeline, "COLLECTORS", [collector]), patch.object(
                collector, "collect", side_effect=(result, result, RuntimeError("HTTP 503")),
            ):
                first, second, failure = (pipeline.run(root)["sources"][0] for _ in range(3))
            self.assertEqual(first["technical_status"], "ok")
            self.assertEqual(failure["technical_status"], "error")
            self.assertEqual(failure["last_success_at"], second["last_success_at"])
            self.assertEqual(failure["cached_records"], len(repeated))
            output = root / "public"
            self.assertEqual(public_records(output), expected)
            with (output / "data" / "permits.csv").open(encoding="utf-8", newline="") as stream:
                exported = {(row["jurisdiction"], row["permit_number"]): row["issued_date"]
                            for row in csv.DictReader(stream)}
            self.assertEqual(exported, expected)
            feeds = rss_records(output)
            self.assertEqual(set(feeds), set(before_feed))
            for feed in feeds:
                for guid in before_feed[feed].keys() & feeds[feed].keys():
                    self.assertEqual(feeds[feed][guid], before_feed[feed][guid])
            for pid in CONTROLS:
                self.assertIn(f"CO|westminster|{pid.lower()}", feeds["single-family.xml"])
