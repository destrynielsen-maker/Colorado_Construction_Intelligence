from __future__ import annotations

import csv
import json
import os
import shutil
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors.base import new_session
from colorado_permits.collectors.denver import DenverCollector
from colorado_permits.models import Permit
from colorado_permits.storage import load_permits


TEST_DAY = date(2026, 12, 7)
CONTROL_DATES = {
    "2026-RESCON-0002324": "2026-12-01",
    "2025-RESCON-0002795": "2026-11-24",
    "2026-RESCON-0002561": "2026-11-23",
    "2026-RESCON-0002643": "2026-11-21",
    "2026-RESCON-0001973": "2026-11-19",
    "2026-RESCON-0001124": "2026-11-18",
    "2026-RESCON-0002140": "2026-11-13",
    "2026-RESCON-0000671": "2026-11-12",
    "2026-RESCON-0001816": "2026-11-10",
}


def example(**changes):
    return {
        "OBJECTID": 41, "PERMIT_NUM": "2026-RESCON-0002324", "DATE_ISSUED": 1796083200000,
        "CLASS": "New Building", "STAT_CODE_1": "001", "STAT_CODE_2": None, "STAT_CODE_3": None,
        "UNITS": "1", "CO_REQUIRED": "Yes", "CANCEL": None, "ADDRESS": "1395 S Milwaukee ST",
        "VALUATION": 1237000, "CONTRACTOR_NAME": "Example Construction", "LOG_NUM": None,
    } | changes


def response(payload):
    return Mock(json=Mock(return_value=payload))


def page(*rows):
    return {"features": [{"attributes": row} for row in rows]}


def session_with(*payloads):
    session = Mock()
    session.get.side_effect = [response(payload) for payload in payloads]
    return session


class DenverCollectorTests(TestCase):
    def test_exact_work_scope_utc_issue_day_and_repeat_identity(self):
        collector = DenverCollector()
        collector.page_size = 2
        controls = [
            example(), example(OBJECTID=42),
            example(OBJECTID=43, ADDRESS="200 Test ST ADU"),
            example(OBJECTID=44, STAT_CODE_2="012"),
            example(OBJECTID=45, STAT_CODE_1="026"),
            example(OBJECTID=46, CANCEL=1796083200000),
            example(OBJECTID=47, UNITS=None),
            example(OBJECTID=48, CO_REQUIRED="No"),
        ]
        payloads = [{"count": 8}] + [page(*controls[index:index + 2]) for index in range(0, len(controls), 2)]
        session = session_with(*payloads)
        permits = collector.collect(session, TEST_DAY).permits
        self.assertEqual(len(permits), 1)
        self.assertEqual(permits[0].issued_date, "2026-12-01")
        self.assertEqual(permits[0].key, "CO|denver|2026-rescon-0002324")
        self.assertIn("PERMIT_NUM+%3D+%272026-RESCON-0002324%27", permits[0].source_url)
        self.assertEqual([call.kwargs["params"].get("resultOffset") for call in session.get.call_args_list],
                         [None, 0, 2, 4, 6])
        self.assertEqual(collector.collect(session_with(*payloads), TEST_DAY).permits, permits)

    def test_incomplete_or_conflicting_reads_fail(self):
        collector = DenverCollector()
        collector.page_size = 1
        scenarios = [
            ({"count": "2"},),
            ({"count": 1}, page()),
            ({"count": 2}, page(example()), page(example())),
            ({"count": 2}, page(example()), page(example(OBJECTID=42, ADDRESS="4910 Other ST"))),
            ({"count": 1}, page(example(CLASS="Addition"))),
            ({"count": 1}, {"error": {"message": "invalid query"}}),
        ]
        for payloads in scenarios:
            with self.subTest(payloads=payloads), self.assertRaises(RuntimeError):
                collector.collect(session_with(*payloads), TEST_DAY)
        empty = collector.collect(session_with({"count": 0}), TEST_DAY)
        self.assertEqual(empty.permits, [])
        self.assertIn("0 GIS rows reconciled", empty.note)
        self.assertIn("through 2026-12-07", empty.note)


@skipUnless(os.getenv("DENVER_HOSTED_ACCEPTANCE") == "1", "separate read-only hosted source check")
class DenverOfficialTests(TestCase):
    def test_official_repeat_boundaries_and_failed_refresh_preservation(self):
        collector = DenverCollector()
        collector.page_size = 20
        with new_session() as session:
            baseline = collector.collect(session, TEST_DAY)
            collector.lookback_days = 37
            first = collector.collect(session, TEST_DAY)
            repeated = collector.collect(session, TEST_DAY)
            collector.lookback_days = 30
            november = collector.collect(session, date(2026, 11, 30))
            collector.lookback_days = 7
            december = collector.collect(session, TEST_DAY)
            exhibit = collector.query(session, {
                "where": "PERMIT_NUM = '2025-RESCON-0000860'",
                "outFields": "PERMIT_NUM,DATE_ISSUED,CLASS,STAT_CODE_1",
                "returnGeometry": "false", "f": "json",
            })["features"]
        self.assertEqual(first.permits, repeated.permits)
        signatures = {permit.permit_number: permit.issued_date for permit in first.permits}
        self.assertEqual(signatures, CONTROL_DATES)
        self.assertEqual({p.permit_number: p.issued_date for p in november.permits + december.permits}, signatures)
        self.assertEqual(len(exhibit), 1)
        row = exhibit[0]["attributes"]
        self.assertEqual((row["CLASS"], row["STAT_CODE_1"], collector.issue_date(row["DATE_ISSUED"])),
                         ("Addition", "001", date(2026, 2, 26)))
        self.assertNotIn("2025-RESCON-0000860", signatures)
        self.verify_publication_replay(collector, baseline)
        print(json.dumps({"official_controls": signatures, "accepted_90_day": len(baseline.permits),
                          "source_observation": baseline.note}, indent=2))

    def verify_publication_replay(self, collector, verified):
        with TemporaryDirectory(prefix="denver-acceptance-") as directory:
            root = Path(directory)
            ledger = root / "data/permits.json"
            public = root / "public"
            ledger.parent.mkdir()
            shutil.copy2("data/permits.json", ledger)
            before = load_permits(ledger)
            with patch.object(pipeline, "COLLECTORS", [collector]):
                with patch.object(collector, "collect", return_value=verified):
                    pipeline.run(root)
                    first = load_permits(ledger)
                    successful = pipeline.run(root)
                valid = load_permits(ledger)
                self.assertTrue(before.keys() <= valid.keys())
                new_keys = {permit.key for permit in verified.permits}
                self.assertEqual(valid.keys() - before.keys(), new_keys - before.keys())
                self.assertEqual(first.keys(), valid.keys())
                self.assertTrue(all(first[key].first_seen_at == valid[key].first_seen_at for key in new_keys))
                self.assertEqual(successful["sources"][0]["qualifying_records"], len(new_keys))

                with patch.object(collector, "query", side_effect=RuntimeError("simulated ArcGIS outage")):
                    failed = pipeline.run(root)
                after = load_permits(ledger)
                self.assertEqual(valid.keys(), after.keys())
                self.assertEqual([p.to_dict() for p in valid.values()], [p.to_dict() for p in after.values()])
                health = failed["sources"][0]
                self.assertEqual(health["technical_status"], "error")
                self.assertEqual(health["last_success_at"], successful["sources"][0]["last_success_at"])
                self.assertEqual(health["cached_qualifying_records"], len(new_keys))

            data = public / "data"
            json_permits = json.loads((data / "permits.json").read_text(encoding="utf-8"))["permits"]
            published = {Permit.from_dict(row).key: (row["permit_number"], row["issued_date"]) for row in json_permits}
            with (data / "permits.csv").open(encoding="utf-8", newline="") as stream:
                csv_permits = {row["key"]: (row["permit_number"], row["issued_date"]) for row in csv.DictReader(stream)}
            self.assertEqual(published, csv_permits)
            self.assertTrue(new_keys <= published.keys())
            for name in ("new-construction", "single-family"):
                feed = ElementTree.parse(public / f"feeds/{name}.xml").findall(".//item")
                guids = [item.findtext("guid") for item in feed]
                self.assertEqual(len(guids), len(set(guids)))
                self.assertIn("CO|denver|2026-rescon-0002324", guids)
