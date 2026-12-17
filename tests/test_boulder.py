from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree as ET

from colorado_permits import pipeline
from colorado_permits.classify import classify_permit
from colorado_permits.collectors.base import CollectionResult
from colorado_permits.collectors.boulder import BoulderCollector
from colorado_permits.models import Permit
from colorado_permits.storage import load_permits, save_permits


START, END = date(2026, 11, 6), date(2026, 12, 5)
DETACHED = "Building Permit - Single Family Detached Dwelling"
ATTACHED = "Building Permit - Single Family Attached Dwelling"
NUMBER = "BLD-SFD2024-00179"
HOME_ID = "2d9f4d30-3172-4019-bba4-7af22ddb7edd"
DUPLEX_ID = "02783379-e092-406b-91cd-f89e46044db9"


def home(**overrides):
    return {
        "ObjectId": 1, "PermitID": HOME_ID, "PermitNum": NUMBER,
        "MasterPermitNum": None, "IssuedDate": "2026-11-19", "AppliedDate": "2024-05-08",
        "StatusCurrent": "Issued", "OriginalCity": "BOULDER", "OriginalState": "CO",
        "OriginalZip": "80302", "OriginalAddress": "1 Example Street",
        "PermitType": DETACHED, "PermitWorkType": "New", "NewHousingUnits": "1",
        "Description": "New 3 story single family home with a finished basement and mechanical room.",
        "EstProjectCost": "1400000.0", "ContractorTrade": "Contractor: General",
        "ContractorCompanyName": "Example General Contractor",
        **overrides,
    }


def duplex(**overrides):
    return home(**{
        "ObjectId": 2, "PermitID": DUPLEX_ID, "PermitNum": "BLD-SFA2026-00036",
        "IssuedDate": "2026-12-01", "AppliedDate": "2026-06-24",
        "PermitType": ATTACHED, "NewHousingUnits": "2",
        "Description": "Construction of a new 5,100 sf duplex.",
        **overrides,
    })


def ids(*values):
    return {"objectIdFieldName": "ObjectId", "objectIds": list(values)}


def rows(*values):
    return {"features": [{"attributes": value} for value in values]}


class BoulderTests(unittest.TestCase):
    def setUp(self):
        self.collector = BoulderCollector()
        self.collector.lookback_days = 30
        self.collector.page_size = 1

    def test_reconciles_pages_and_uses_guid_for_duplicate_visible_numbers(self):
        official = [
            ids(2, 1), {"count": 2}, rows(home()), rows(duplex(PermitNum=NUMBER)), ids(1, 2),
        ]
        with patch.object(self.collector, "_query", side_effect=official) as query:
            result = self.collector.collect(object(), as_of=END)
        permits = {permit.key: classify_permit(permit) for permit in result.permits}
        self.assertEqual(
            {key: (permit.permit_number, permit.issued_date, permit.classification, permit.units)
             for key, permit in permits.items()},
            {
                f"CO|boulder|{HOME_ID}": (NUMBER, "2026-11-19", "SINGLE_FAMILY", 1),
                f"CO|boulder|{DUPLEX_ID}": (NUMBER, "2026-12-01", "MULTIFAMILY", 2),
            },
        )
        self.assertEqual(query.call_args_list[2].kwargs["objectIds"], "1")
        self.assertEqual(query.call_args_list[3].kwargs["objectIds"], "2")
        clause = query.call_args_list[0].kwargs["where"]
        self.assertIn("IssuedDate >= '2026-11-06' AND IssuedDate <= '2026-12-05'", clause)
        self.assertIn("StatusCurrent = 'Issued' AND PermitWorkType = 'New'", clause)
        for permit in permits.values():
            source_id = permit.raw["official_permit_id"]
            self.assertEqual(parse_qs(urlparse(permit.source_url).query)["where"], [f"PermitID = '{source_id}'"])

    def test_excludes_ambiguous_work_and_rejects_invalid_source_rows(self):
        for mismatch in [
            home(Description="Foundation only for a new single family home."),
            duplex(Description="Construction of two attached townhomes."),
        ]:
            with self.subTest(description=mismatch["Description"]):
                self.assertIsNone(self.collector._permit(mismatch, START, END)[1])
        for mismatch, message in [
            (home(IssuedDate="2026-12-06"), "civil window"),
            (home(IssuedDate=None), "valid official issue date"),
            (home(PermitID="not-unique"), "valid official issue date or PermitID"),
            (home(OriginalCity="LONGMONT"), "permit scope"),
            (home(PermitWorkType="Alteration"), "permit scope"),
            (home(PermitType="Building Permit - Multifamily"), "permit scope"),
            (home(PermitType="Building Permit - Non-Residential"), "permit scope"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                self.collector._permit(mismatch, START, END)

    def test_new_multifamily_requires_a_principal_issued_building_and_matching_unit_count(self):
        sample = home(PermitType="Building Permit - Multifamily", PermitNum="BLD-MFD2025-00094",
                      NewHousingUnits="8", Description="Building A: New 8-Plex Type 1, Multifamily. Approximately 8225 SF.")
        for amount, text in [
            (8, sample["Description"]),
            (4, "Building B: New 4-Plex Multifamily building. Approximately 4,151 SF."),
        ]:
            row = {**sample, "Description": text, "NewHousingUnits": str(amount)}
            p = classify_permit(self.collector._permit(row, START, END)[1])
            self.assertEqual((p.classification, p.units, p.contractor), ("MULTIFAMILY", amount, "Example General Contractor"))
            self.assertIn("ContractorTrade", p.source_url)
            self.assertEqual(p.raw["official_description"], text)
        self.assertIsNone(self.collector._permit({**sample, "ContractorTrade": "Architect"}, START, END)[1].contractor)
        for scope in ("Addition to a multifamily building", "Foundation only for new 8-Plex Multifamily.",
                      "New 8-Plex Multifamily. Shell only.", "New 8-Plex Multifamily and 4-Plex Multifamily",
                      "New 8-Plex Multifamily. Electrical.", "Community Center BLDG. Approximately 914 SF."):
            with self.subTest(scope=scope):
                self.assertIsNone(self.collector._permit({**sample, "Description": scope}, START, END)[1])
        for change in ({"NewHousingUnits": "4"}, {"PermitNum": NUMBER}, {"OriginalState": "WY"},
                       {"OriginalAddress": ""}, {"MasterPermitNum": "OTHER"}, {"StatusCurrent": "Approved"},
                       {"PermitWorkType": "Addition"}, {"NewHousingUnits": None}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.collector._permit({**sample, **change}, START, END)

    def test_rejects_inconsistent_count_page_and_duplicate_source_guid(self):
        for official, message in [
            ([ids(1), {"count": 2}], "official count"),
            ([ids(1), {"count": 1}, rows(home(ObjectId=2))], "requested object IDs"),
            ([ids(1, 2), {"count": 2}, rows(home()), rows(home(ObjectId=2))], "repeated official PermitID"),
            ([ids(1), {"count": 1}, rows(home()), ids(2)], "changed during collection"),
        ]:
            with self.subTest(message=message), patch.object(self.collector, "_query", side_effect=official):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.collector.collect(object(), as_of=END)

    def test_export_ledger_and_rss_preserve_ids_when_boulder_refresh_fails(self):
        permit = self.collector._permit(home(), START, END)[1]
        result = CollectionResult(self.collector.name, [permit], self.collector.source_url)
        existing = Permit("CO", "Aurora", NUMBER, "2026-11-18", building_use="New home",
                          raw={"official_permit_id": HOME_ID})
        with TemporaryDirectory() as temp:
            root = Path(temp)
            history = root / "data" / "permits.json"
            save_permits(history, [existing], "2026-12-05T00:00:00+00:00")
            with patch.object(pipeline, "COLLECTORS", [self.collector]):
                with patch.object(self.collector, "collect", return_value=result):
                    first = pipeline.run(root)["sources"][0]
                    replayed = pipeline.run(root)["sources"][0]
                after_success = load_permits(history)
                with patch.object(self.collector, "collect", side_effect=TimeoutError("Boulder request failed")):
                    failed = pipeline.run(root)["sources"][0]

            self.assertEqual(first["technical_status"], "ok")
            self.assertEqual(first["newest_permit_date"], "2026-11-19")
            self.assertEqual(failed["technical_status"], "error")
            self.assertEqual(failed["cached_records"], 1)
            self.assertEqual(failed["last_success_at"], replayed["last_success_at"])
            self.assertEqual(existing.key, f"CO|aurora|{NUMBER.lower()}")
            self.assertEqual(load_permits(history), after_success)
            data = root / "public" / "data"
            with (data / "permits.csv").open(encoding="utf-8", newline="") as source:
                csv_rows = list(csv.DictReader(source))
            published = json.loads((data / "permits.json").read_text(encoding="utf-8"))["permits"]
            self.assertEqual({row["key"] for row in csv_rows}, {existing.key, permit.key})
            self.assertEqual({Permit.from_dict(row).key for row in published}, {existing.key, permit.key})
            self.assertEqual({row["permit_number"] for row in published}, {NUMBER})
            rss = ET.parse(root / "public" / "feeds" / "single-family.xml")
            self.assertEqual({guid.text for guid in rss.findall(".//guid")}, {existing.key, permit.key})
