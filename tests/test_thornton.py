from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors.base import new_session
from colorado_permits.collectors.thornton import ThorntonCollector
from colorado_permits.models import Permit
from colorado_permits.storage import load_permits


TWO_MONTHS_AND_CURRENT = {
    "PRRNEW202601543": ("2026-09-23", "New single family detached dwelling", 1),
    "PRCNEW202505748": ("2026-09-09", "New nonresidential commercial shell building", None),
    "PRCNEW202601049": ("2026-10-21", "New nonresidential commercial shell building", None),
    "PRCNEW202601028": ("2026-10-05", "New mercantile use building", None),
    "PRRNEW202604416": ("2026-10-29", "New multifamily townhome shell", 5),
    "PRRNEW202605045": ("2026-11-04", "New multifamily townhome shell", 3),
    "PRRNEW202605839": ("2026-12-04", "New single family detached dwelling", 1),
}


def example(**fields):
    return {
        "OBJECTID": 11, "PermitNumber": "PRRNEW202604416",
        "DateIssued": int(datetime(2026, 12, 2, 2, tzinfo=timezone.utc).timestamp() * 1000),
        "Type": "Residential New ", "WorkClass": "001", "TypeOfWork": "Shell Building", "BuildingUse": "RES",
        "Status": "Permit(s) Issued", "Description": "Permit Type: SHELL - 3-Plex", "TotalValuation": 987000,
        "ADDRESS": "14875 ONEIDA ST UNIT 1", "CITY": "THORNTON", "STATE": "CO",
    } | fields


def page(*rows):
    return {"features": [{"attributes": row} for row in rows]}


def session_with(*payloads):
    session = Mock()
    session.get.side_effect = [Mock(json=Mock(return_value=payload)) for payload in payloads]
    return session


class ThorntonCollectorTests(TestCase):
    def test_primary_shell_identity_and_mountain_issue_date(self):
        collector = ThorntonCollector()
        collector.page_size = 2
        rows = [
            example(), example(OBJECTID=12, ADDRESS="14875 ONEIDA ST UNIT 2"),
            example(OBJECTID=13, ADDRESS="14875 ONEIDA ST UNIT 3"),
            example(OBJECTID=14, PermitNumber="PRRNEW202605638", TypeOfWork="Townhome Unit",
                    Description="Permit Type: TOWNHOME UNIT\nShell Permit# PRRNEW202604416"),
        ]
        session = session_with({"count": 4}, page(*rows[:2]), page(*rows[2:]))
        result = collector.collect(session, date(2026, 12, 7))
        permit, = result.permits
        self.assertEqual((permit.key, permit.issued_date, permit.units, permit.valuation),
                         ("CO|thornton|prrnew202604416", "2026-12-01", 3, 987000))
        self.assertEqual(permit.address, "14875 ONEIDA ST")
        self.assertEqual(len(permit.raw["official_source_addresses"]), 3)
        self.assertEqual([call.kwargs["params"].get("resultOffset") for call in session.get.call_args_list],
                         [None, 0, 2])

    def test_foundation_only_scope_stays_out(self):
        collector = ThorntonCollector()
        row = example(Description="Permit Type: Shell 4-plex\nFOUNDATION ONLY, CANNOT PROCEED WITH OTHER INSPECTIONS")
        result = collector.collect(session_with({"count": 1}, page(row)), date(2026, 12, 7))
        self.assertEqual(result.permits, [])
        self.assertIn("1 foundation-only or similarly restricted permit", result.note)
        self.assertIn("through 2026-12-07", result.note)

    def test_short_page_or_conflicting_shell_stops_collection(self):
        collector = ThorntonCollector()
        today = date(2026, 12, 7)
        for responses in [
            ({"count": 2}, page(example())),
            ({"count": 2}, page(example(), example())),
            ({"count": 2}, page(example(), example(OBJECTID=12, ADDRESS="14875 ONEIDA ST UNIT 2"))),
        ]:
            with self.subTest(responses=responses), self.assertRaises(RuntimeError):
                collector.collect(session_with(*responses), today)


@skipUnless(os.getenv("THORNTON_HOSTED_ACCEPTANCE") == "1", "separate read-only hosted source check")
class ThorntonOfficialTests(TestCase):
    def test_official_controls_repeat_collection_and_outage(self):
        collector = ThorntonCollector()
        collector.page_size = 500
        with new_session() as session:
            result = collector.collect(session, date(2026, 12, 7))
            repeated = collector.collect(session, date(2026, 12, 7))
        self.assertEqual(result.permits, repeated.permits)
        self.assertEqual(len(result.permits), 45)
        actual = {p.permit_number: (p.issued_date, p.permit_type, p.units) for p in result.permits}
        self.assertEqual(len(actual), len(result.permits))
        for number, expected in TWO_MONTHS_AND_CURRENT.items():
            self.assertEqual(actual.get(number), expected)
        for excluded in ("PRRNEW202605643", "PRRNEW202605637", "PRRNEW202605625", "PRCNEW202604909",
                         "PRRNEW202605647", "PRCNEW202604647"):
            self.assertNotIn(excluded, actual)

        with TemporaryDirectory(prefix="thornton-acceptance-") as directory:
            root = Path(directory)
            ledger = root / "data/permits.json"
            ledger.parent.mkdir()
            shutil.copy2("data/permits.json", ledger)
            before = load_permits(ledger)
            with patch.object(pipeline, "COLLECTORS", [collector]):
                with patch.object(collector, "collect", return_value=result):
                    successful = pipeline.run(root)["sources"][0]
                valid = load_permits(ledger)
                with patch.object(collector, "query", side_effect=RuntimeError("simulated Thornton outage")):
                    failed = pipeline.run(root)["sources"][0]
                after = load_permits(ledger)
            old_keys = set(before)
            new_keys = {permit.key for permit in result.permits}
            self.assertEqual(set(valid), old_keys | new_keys)
            self.assertEqual([p.to_dict() for p in valid.values()], [p.to_dict() for p in after.values()])
            self.assertEqual(failed["technical_status"], "error")
            self.assertEqual(failed["last_success_at"], successful["last_success_at"])
            self.assertEqual(failed["cached_qualifying_records"], len(new_keys))

            public = root / "public"
            data = json.loads((public / "data/permits.json").read_text(encoding="utf-8"))["permits"]
            projected = {Permit.from_dict(row).key: row["issued_date"] for row in data}
            with (public / "data/permits.csv").open(encoding="utf-8", newline="") as file:
                exported = {row["key"]: row["issued_date"] for row in csv.DictReader(file)}
            self.assertEqual(projected, exported)
            self.assertTrue(new_keys <= projected.keys())
            for category, permit_number in (("single-family", "prrnew202605839"), ("multifamily", "prrnew202605045"),
                                            ("commercial", "prcnew202601049")):
                items = ElementTree.parse(public / f"feeds/{category}.xml").findall(".//item")
                guids = [item.findtext("guid") for item in items]
                self.assertEqual(len(guids), len(set(guids)))
                self.assertIn(f"CO|thornton|{permit_number}", guids)
        print(json.dumps({"source_observation": result.note, "verified_controls": actual}, indent=2))
