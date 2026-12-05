import unittest
from datetime import date

from colorado_permits.collectors.aurora import AuroraCollector
from colorado_permits.collectors.base import CollectionResult
from colorado_permits.models import Permit
from colorado_permits.pipeline import _fail, _success

class AuroraTests(unittest.TestCase):
    def test_money(self): self.assertEqual(AuroraCollector._money("$1,234,567"),1234567.0)
    def test_date(self): self.assertEqual(AuroraCollector._date(1787529600000),"2026-08-24")

    def test_future_issue_value_does_not_advance_freshness_or_remove_the_record(self):
        permits = [
            Permit("CO", "Aurora", "old", "2025-06-03"),
            Permit("CO", "Aurora", "current", "2026-12-04"),
            Permit("CO", "Aurora", "24-2410593-000-00", "2027-03-15", "Electrical Permit"),
        ]
        collector = AuroraCollector()
        source = CollectionResult("Aurora", permits, collector.layer_url)
        today = date(2026, 12, 5)
        timestamp = "2026-12-05T18:00:00+00:00"
        live = _success(source, 2, None, timestamp, today, 10)
        self.assertEqual(live["records_seen"], 3)
        self.assertEqual(live["future_dates_excluded"], 1)
        self.assertEqual(live["oldest_permit_date"], "2025-06-03")
        self.assertEqual(live["newest_permit_date"], "2026-12-04")
        self.assertEqual(live["days_since_newest_permit"], 1)

        prior = {"newest_permit_date": "2027-03-15", "last_success_at": timestamp}
        cached = {permit.key: permit for permit in permits}
        failure = _fail(collector, RuntimeError("timeout"), prior, cached, timestamp, today)
        self.assertEqual(failure["cached_records"], 3)
        self.assertEqual(failure["newest_permit_date"], "2026-12-04")
        self.assertEqual(cached[permits[2].key].issued_date, "2027-03-15")
        no_cache = _fail(collector, RuntimeError("timeout"), prior, {}, timestamp, today)
        self.assertIsNone(no_cache["newest_permit_date"])

if __name__ == "__main__": unittest.main()
