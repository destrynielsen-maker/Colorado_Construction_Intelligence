from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch

from colorado_permits.classify import classify_permit
from colorado_permits.collectors.douglas_county import DouglasCountyCollector


def feature(object_id, number, *, category="Residential", subtype="RS - Stock", **other):
    return {"attributes": {
        "OBJECTID": object_id, "PERMIT_NUMBER": number, "PERMIT_JOB_TYPE": "Building",
        "CONSTRUCTION_CATEGORY": category, "DESCRIPTION": subtype, "SCOPE_OF_WORK": "New",
        "ISSUED_DATE": int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp() * 1000),
        "STATUS_CURRENT": "ISSUED", "JURISDICTION": "Douglas County",
        "ORIGINAL_ADDRESS_1": "100 TEST ROAD", "ORIGINAL_ADDRESS_2": None,
        "ORIGINAL_CITY": "PARKER", "ORIGINAL_STATE": "CO", "ORIGINAL_ZIP": "80134",
        "JOB_VALUATION": 412000.0, "SUBDIVISION_NAME": None, **other,
    }}


class DouglasCountyTests(unittest.TestCase):
    def test_reconciles_each_official_object_and_uses_county_by_stable_permit_number(self):
        collector = DouglasCountyCollector()
        collector.page_size = 1
        id_list = {"objectIds": [12, 2], "objectIdFieldName": "OBJECTID"}
        first = {"features": [feature(2, "26-05373")]}
        second = {"features": [feature(12, "25-03308", category="Multi-Family", subtype="MF - Townhouse")]}
        with patch.object(collector, "_query", side_effect=[id_list, first, second, id_list]) as query:
            result = collector.collect(object(), date(2026, 12, 5))

        records = {permit.permit_number: classify_permit(permit) for permit in result.permits}
        house = records["26-05373"]
        self.assertEqual((house.key, house.issued_date, house.classification, house.units),
                         ("CO|douglas county|26-05373", "2026-12-02", "SINGLE_FAMILY", 1))
        self.assertEqual(records["25-03308"].classification, "MULTIFAMILY")
        self.assertIsNone(records["25-03308"].units)
        self.assertIn("ORIGINAL_CITY", parse_qs(urlsplit(house.source_url).query)["outFields"][0])
        self.assertEqual([call.kwargs["objectIds"] for call in query.call_args_list[1:3]], ["2", "12"])
        self.assertIn("ISSUED_DATE >= TIMESTAMP '2026-09-07 00:00:00'", query.call_args.kwargs["where"])
        self.assertIn("JURISDICTION = 'Douglas County'", query.call_args.kwargs["where"])

    def test_rejects_unverified_work_and_preserves_midnight_issue_dates(self):
        collector = DouglasCountyCollector()
        start, end = date(2026, 11, 21), date(2026, 12, 5)
        for fields in (
            {"category": "Commercial", "subtype": "CM - Tenant Finish"},
            {"SCOPE_OF_WORK": "Alteration"},
            {"subtype": "RS - Master Plan"},
            {"JURISDICTION": "Parker"},
        ):
            with self.subTest(fields=fields):
                with self.assertRaisesRegex(RuntimeError, "outside its verified scope"):
                    collector._permit(feature(2, "26-05373", **fields)["attributes"], start, end)
        row = feature(2, "26-05373")["attributes"]
        row["ISSUED_DATE"] += 3600000
        with self.assertRaisesRegex(RuntimeError, "issue-date encoding"):
            collector._permit(row, start, end)

    def test_blocks_duplicate_permit_id_even_if_object_ids_differ(self):
        collector = DouglasCountyCollector()
        ids = {"objectIds": [2, 12], "objectIdFieldName": "OBJECTID"}
        page = {"features": [feature(2, "26-05373"), feature(12, "26-05373")]}
        with patch.object(collector, "_query", side_effect=[ids, page]):
            with self.assertRaisesRegex(RuntimeError, "repeated official permit"):
                collector.collect(object(), date(2026, 12, 5))
