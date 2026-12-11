from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from colorado_permits.classify import classify_permit
from colorado_permits.collectors.pikes_peak import PikesPeakCollector, parse_report


def example(start="28-Nov-2026", end="04-Dec-2026", issued="30-Nov-2026", count=1):
    return f"""P I K E S   P E A K   R E G I O N          05-Dec-2026
PROJECT CODE LISTING {start} TO {end}

Project Code: 101   NEW SINGLE FAMILY HOUSING
------------------------------------------------------------------------------
Q72072  B {issued}  ADDRESS: 100 TEST WAY      COLORADO SPRINGS 80900
  COST: $376,902.00
  LEGAL DESC: SAMPLE   UNITS: 1  Zone:
  Project: RESIDENCE  Contr: EXAMPLE HOMES LLC
------------------------------------------------------------------------------
TOTAL NUMBER OF PERMITS: {count}
Project Code: 101     NEW SINGLE FAMILY HOUSING
Project Code: 434   RESIDENTIAL ALTERATIONS (REMODEL, ADDITIONS, ETC)
------------------------------------------------------------------------------
Q71976  B {issued}  ADDRESS: 200 TEST WAY      COLORADO SPRINGS 80900
  Project: REROOF
------------------------------------------------------------------------------
TOTAL NUMBER OF PERMITS: 1
"""


class PikesPeakTests(unittest.TestCase):
    def test_explicit_scope_and_per_record_issue_date(self):
        source = parse_report(example(issued="04-Dec-2026"), "https://example.test/weekly", date(2026, 12, 5), 7)
        self.assertEqual((source.start, source.end), (date(2026, 11, 28), date(2026, 12, 4)))
        self.assertEqual([permit.permit_number for permit in source.permits], ["Q72072"])
        self.assertEqual(source.permits[0].issued_date, "2026-12-04")
        self.assertEqual(source.permits[0].contractor, "EXAMPLE HOMES LLC")
        self.assertEqual(source.permits[0].valuation, 376902.0)
        self.assertEqual(source.permits[0].units, 1)
        self.assertEqual(classify_permit(source.permits[0]).classification, "SINGLE_FAMILY")

    def test_unreconciled_subtotal_and_invalid_issue_dates_fail(self):
        with self.assertRaisesRegex(RuntimeError, "subtotal"):
            parse_report(example(count=2), "https://example.test/weekly", date(2026, 12, 5), 7)
        with self.assertRaisesRegex(RuntimeError, "out-of-window date"):
            parse_report(example(issued="05-Dec-2026"), "https://example.test/weekly", date(2026, 12, 5), 7)
        with self.assertRaisesRegex(RuntimeError, "invalid date window"):
            parse_report(example(end="12-Dec-2026"), "https://example.test/weekly", date(2026, 12, 5), 7)

    def test_attached_project_code_distinguishes_permits_and_defers_unit_and_status_claims(self):
        text = example().replace("101   NEW SINGLE FAMILY HOUSING", "103   NEW DUPLEX").replace(
            "101     NEW SINGLE FAMILY HOUSING", "103     NEW DUPLEX")
        permit, = parse_report(text, "https://example.test/weekly", date(2026, 12, 5), 7).permits
        self.assertEqual((permit.raw["project_code"], permit.raw["report_units"], permit.units, permit.status),
                         ("103", 1, None, None))
        self.assertEqual(classify_permit(permit).classification, "MULTIFAMILY")
        with self.assertRaisesRegex(RuntimeError, "changed the meaning of Project Code 103"):
            parse_report(text.replace("NEW DUPLEX", "DUPLEX ALTERATIONS"), "https://example.test/weekly", date(2026, 12, 5), 7)

    def test_commercial_code_requires_a_primary_building_description(self):
        text = example() + """Project Code: 324   NEW OFFICES, BANKS, AND PROFESSIONAL BLDGS/INT FINISHES
Q70507  B 30-Nov-2026  ADDRESS: 300 TEST WAY FOUNTAIN 80817
  Project: NEW COMMERCIAL BUILDING (CONDITIONED) / CORE AND SHELL ONLY  Contr: EXAMPLE COMMERCIAL LLC
Q71371  B 30-Nov-2026  ADDRESS: 400 TEST WAY FOUNTAIN 80817
  Project: INTERIOR FINISH  Contr: EXAMPLE COMMERCIAL LLC
TOTAL NUMBER OF PERMITS: 2
"""
        source = parse_report(text, "https://example.test/weekly", date(2026, 12, 5), 7)
        self.assertEqual([permit.permit_number for permit in source.permits], ["Q72072", "Q70507"])
        commercial = classify_permit(source.permits[1])
        self.assertEqual(commercial.classification, "COMMERCIAL")
        self.assertEqual(commercial.raw["description"], "NEW COMMERCIAL BUILDING (CONDITIONED) / CORE AND SHELL ONLY")
        self.assertIsNone(commercial.status)
        self.assertIsNone(commercial.units)
        with self.assertRaisesRegex(RuntimeError, "no official project description"):
            parse_report(text.replace("Project: INTERIOR FINISH", "Other: INTERIOR FINISH"),
                         "https://example.test/weekly", date(2026, 12, 5), 7)

    @patch("colorado_permits.collectors.pikes_peak.datetime", wraps=datetime)
    @patch("colorado_permits.collectors.pikes_peak.fetch_report")
    def test_overlapping_reports_keep_one_id_and_reject_disagreeing_dates(self, fetch, clock):
        clock.now.return_value = datetime(2026, 12, 5, tzinfo=timezone.utc)
        monthly = example(start="01-Nov-2026", end="30-Nov-2026")
        weekly = example()
        fetch.side_effect = [monthly, weekly, monthly, weekly]
        collector = PikesPeakCollector()
        first = collector.collect(object()).permits
        second = collector.collect(object()).permits
        self.assertEqual([p.key for p in first], ["CO|pikes peak regional building department|q72072"])
        self.assertEqual([p.to_dict() for p in first], [p.to_dict() for p in second])
        self.assertEqual(fetch.call_count, 4)
        fetch.side_effect = [monthly, example(issued="29-Nov-2026")]
        with self.assertRaisesRegex(RuntimeError, "disagree"):
            collector.collect(object())


if __name__ == "__main__":
    unittest.main()
