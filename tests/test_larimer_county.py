from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from colorado_permits import pipeline
from colorado_permits.classify import classify_permit
from colorado_permits.collectors.base import CollectionResult
from colorado_permits.collectors.larimer_county import LarimerCountyCollector, _query_bound
from colorado_permits.models import Permit
from colorado_permits.storage import load_permits, save_permits


PERMIT_CRITERIA = {"PermitCriteria": {"IssueDateFrom": None, "IssueDateTo": None}}
EARLY = (date(2026, 11, 16), date(2026, 11, 21))
RECENT = (date(2026, 11, 30), date(2026, 12, 5))
HOME = "26-RES0489"
BUILDING = "26-COM0049"
SFR_CASE_ID = "75f9db67-e429-4911-9bc9-d50ea04d02c4"
COMMERCIAL_CASE_ID = "10597186-d953-41d6-bd7b-7dc8a33c1835"


def record(number=HOME, identity=SFR_CASE_ID, **overrides):
    return {
        "CaseNumber": number, "CaseId": identity, "ModuleName": 2,
        "CaseType": "New Single Family Home", "CaseWorkclass": "New",
        "CaseStatus": "BLD Issued", "IssueDate": "2026-11-16T15:06:33",
        "ApplyDate": "2026-09-04T07:51:05", "Description": "Residential - Single Family Home",
        "Address": {"AddressTypeName": "Location", "FullAddress": "1 SAMPLE STREET FORT COLLINS CO"},
        **overrides,
    }


def report(*records, count=None, pages=1):
    payload = {"Success": True, "Result": {
        "EntityResults": list(records), "TotalFound": len(records) if count is None else count,
        "TotalPages": pages,
    }}
    return SimpleNamespace(json=lambda: payload)


class LarimerCountyTests(unittest.TestCase):
    def setUp(self):
        self.county = LarimerCountyCollector()
        self.zone = ZoneInfo("America/Denver")

    def test_two_windows_with_building_only_geography_and_status(self):
        home = record()
        commercial = record(
            BUILDING, COMMERCIAL_CASE_ID, CaseType="New Commercial Building",
            IssueDate="2026-12-04T10:42:56", ApplyDate="2026-07-24T12:00:00",
            Description="Commercial - Water Testing Facility",
        )
        tower = record(
            "26-COM0035", "9d009660-0370-46de-ad1c-022c27b98110",
            CaseType="New Commercial Structure/Tower", CaseWorkclass="Structure Other Than a Building",
            IssueDate="2026-11-30T11:16:53",
        )
        prior_issue_in_resubmittal = record(
            "26-RES0002", "d57bc27b-1e80-4a69-a5f2-7de7ffb245e1",
            CaseStatus="BLD Resubmittal Applied", IssueDate="2026-11-30T13:36:30",
        )
        accessory = record(
            "26-RES0003", "ea08ea34-8be5-45b0-9c0f-880d1cf7d73a",
            Description="Accessory Dwelling", IssueDate="2026-12-02T12:00:00",
        )
        with patch("colorado_permits.collectors.larimer_county._request",
                   side_effect=[report(home), report(commercial, tower, prior_issue_in_resubmittal, accessory)]) as get:
            numbers, cases = set(), set()
            first, _ = self.county._window(object(), PERMIT_CRITERIA, *EARLY, self.zone, numbers, cases)
            second, _ = self.county._window(object(), PERMIT_CRITERIA, *RECENT, self.zone, numbers, cases)
        converted = [classify_permit(p) for p in first + second]
        self.assertEqual(
            [(p.key, p.issued_date, p.classification) for p in converted],
            [
                ("CO|larimer county|26-res0489", "2026-11-16", "SINGLE_FAMILY"),
                ("CO|larimer county|26-com0049", "2026-12-04", "COMMERCIAL"),
            ],
        )
        self.assertTrue(all("FORT COLLINS" in p.address for p in converted))
        self.assertTrue(all(p.source_url.endswith(p_id) for p, p_id in zip(converted, [SFR_CASE_ID, COMMERCIAL_CASE_ID])))
        self.assertEqual(converted[1].raw["official_application_timestamp"], "2026-07-24T12:00:00")
        self.assertEqual(get.call_args_list[0].args[3]["PermitCriteria"]["IssueDateFrom"], "2026-11-16T07:00:00.000Z")
        self.assertEqual(get.call_args_list[1].args[3]["PermitCriteria"]["IssueDateTo"], "2026-12-05T07:00:00.000Z")
        self.assertEqual(_query_bound(date(2026, 7, 4), self.zone), "2026-07-04T06:00:00.000Z")

    def test_fails_closed_on_incomplete_dates_or_non_permit_records(self):
        for page, message in [
            (report(record(), count=2), "incomplete"),
            (report(record(IssueDate=None)), "no official issue date"),
            (report(record(IssueDate="2026-11-22T00:00:00")), "outside the issue window"),
            (report(record(ModuleName="Plan")), "non-permit"),
        ]:
            with self.subTest(message=message), patch("colorado_permits.collectors.larimer_county._request", return_value=page):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.county._window(object(), PERMIT_CRITERIA, *EARLY, self.zone, set(), set())

    def test_duplicate_across_pages_fails_without_returning_partial_results(self):
        self.county.page_size = 1
        first = report(record(), count=2, pages=2)
        second = report(record(), count=2, pages=2)
        with patch("colorado_permits.collectors.larimer_county._request", side_effect=[first, second]):
            with self.assertRaisesRegex(RuntimeError, "duplicate permit identity"):
                self.county._window(object(), PERMIT_CRITERIA, *EARLY, self.zone, set(), set())

    def test_failed_refresh_preserves_existing_issuers_and_county_records(self):
        with patch("colorado_permits.collectors.larimer_county._request", return_value=report(record())):
            county_permits, _ = self.county._window(object(), PERMIT_CRITERIA, *EARLY, self.zone, set(), set())
        outcome = CollectionResult(self.county.name, county_permits, self.county.source_url)
        other = [
            Permit("CO", name, f"O-{i}", "2026-11-16", building_use="New home")
            for i, name in enumerate(
                ["Aurora", "Pikes Peak Regional Building Department", "Douglas County", "Arvada"], 1
            )
        ]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store = root / "data" / "permits.json"
            save_permits(store, other, "2026-12-05T00:00:00+00:00")
            with patch.object(pipeline, "COLLECTORS", [self.county]):
                with patch.object(self.county, "collect", return_value=outcome):
                    before = pipeline.run(root)["sources"][0]
                retained = load_permits(store)
                with patch.object(self.county, "collect", side_effect=TimeoutError("County source timed out")):
                    after = pipeline.run(root)["sources"][0]
            current = load_permits(store)
            self.assertEqual(set(current), {p.key for p in other + county_permits})
            self.assertEqual({k: p.to_dict() for k, p in current.items()},
                             {k: p.to_dict() for k, p in retained.items()})
            self.assertEqual(after["technical_status"], "error")
            self.assertEqual(after["cached_records"], 1)
            self.assertEqual(after["last_success_at"], before["last_success_at"])
            self.assertEqual(after["newest_permit_date"], "2026-11-16")
            public = root / "public"
            items = ET.parse(public / "feeds" / "single-family.xml").findall(".//guid")
            self.assertIn(county_permits[0].key, {row.text for row in items})
