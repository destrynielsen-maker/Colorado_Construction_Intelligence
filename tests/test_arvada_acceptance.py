"""Read-only City controls and publication replay in a temporary copy."""
import csv
from datetime import date
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors.arvada import ArvadaCollector
from colorado_permits.collectors.base import new_session


def public_rows(root):
    records = json.loads((root / "data/permits.json").read_text(encoding="utf-8"))["permits"]
    ids = {(r["jurisdiction"], r["permit_number"]): r["issued_date"] for r in records}
    if len(ids) != len(records):
        raise AssertionError("Duplicate published permit")
    return ids


def feeds(root):
    return {path.name: {item.findtext("guid"): item.findtext("pubDate")
                        for item in ElementTree.parse(path).findall("channel/item")}
            for path in (root / "feeds").glob("*.xml")}


@unittest.skipUnless(os.environ.get("ARVADA_HOSTED_ACCEPTANCE"), "Hosted public source check")
class ArvadaAcceptance(unittest.TestCase):
    def test_official_exports_and_failure_preservation(self):
        collector = ArvadaCollector()
        with new_session() as session:
            result = collector.collect(session, today=date(2026, 12, 17))
            print(result.note)
            controls = {p.permit_number: p for p in result.permits}
            self.assertEqual(len(result.permits), len(controls))
            self.assertEqual(
                {p.permit_number for p in result.permits
                 if p.permit_type == "NEW SF ATTACHED" and p.issued_date == "2026-12-10"},
                {f"RES25-00{i}" for i in range(938, 945)},
            )
            form = collector._issue_form(session)
            for day, number, address, subtype in (
                (4, "COMM25-00061", "15995 W 91ST LN", "NEW MULTI-FAMILY"),
                (10, "RES25-00938", "5349 ALLISON ST", "NEW SF ATTACHED"),
                (15, "RES26-01315", "16915 W 92ND LOOP", "NEW SF DETACHED"),
            ):
                issued = date(2026, 12, day)
                p = controls[number]
                self.assertEqual((p.issued_date, p.address, p.permit_type), (issued.isoformat(), address, subtype))
                form, html = collector._issue_search(session, form, issued, "EQUALS")
                daily = collector._export_rows(session, form, html)
                self.assertEqual([(r["Address"].strip(), r["Issued Date"].strip(), r["Permit Sub Type"].strip())
                                  for r in daily if r["Permit Number"].strip() == number],
                                 [(address, issued.strftime("%m/%d/%Y"), subtype)])
                with session.get(p.source_url, timeout=(8, 25), allow_redirects=False) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(number, response.text)
                print(number, p.issued_date, p.permit_type, len(daily), "daily rows")
        self.assertIsNone(controls["RES25-00938"].units)
        self.assertEqual(controls["RES25-00938"].contractor, "Renovar Inc")
        public = Path("public")
        expected = public_rows(public)
        prior_feeds = feeds(public)
        previous = pipeline._previous(public / "data/sources.json")[collector.name]
        for p in result.permits:
            self.assertEqual(expected.setdefault((p.jurisdiction, p.permit_number), p.issued_date), p.issued_date)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "public"
            shutil.copytree("data", root / "data")
            shutil.copytree(public, output)
            with patch.object(pipeline, "COLLECTORS", [collector]), patch.object(
                collector, "collect", side_effect=(result, result, RuntimeError("HTTP 503")),
            ):
                first, second, failure = (pipeline.run(root)["sources"][0] for _ in range(3))
            if result.completeness_limited:
                self.assertEqual((first["status"], second["technical_status"]), ("degraded", "partial"))
                self.assertEqual(second["last_success_at"], previous["last_success_at"])
            else:
                self.assertEqual(second["technical_status"], "ok")
            self.assertEqual(failure["technical_status"], "error")
            self.assertEqual(failure["last_success_at"], second["last_success_at"])
            self.assertEqual(failure["cached_records"], sum(issuer == collector.name for issuer, _ in expected))
            self.assertEqual(public_rows(output), expected)
            with (output / "data/permits.csv").open(encoding="utf-8", newline="") as stream:
                exported = list(csv.DictReader(stream))
            self.assertEqual(len(exported), len(expected))
            self.assertEqual({(r["jurisdiction"], r["permit_number"]): r["issued_date"] for r in exported}, expected)
            current = feeds(output)
            self.assertEqual(current.keys(), prior_feeds.keys())
            for feed in current:
                for guid in current[feed].keys() & prior_feeds[feed].keys():
                    self.assertEqual(current[feed][guid], prior_feeds[feed][guid])
            print("Retained Arvada permits after repeat and failure:", failure["cached_records"])
