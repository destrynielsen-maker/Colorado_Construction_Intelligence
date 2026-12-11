from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from colorado_permits.feeds import write_all_feeds
from colorado_permits.models import Permit
from colorado_permits.storage import load_permits, save_permits


def permit(number, issued_date="2026-12-05"):
    return Permit(
        state="CO",
        jurisdiction="Example City",
        permit_number=number,
        issued_date=issued_date,
        permit_type="New Detached Dwelling",
        address="Example jobsite",
        source_name="Example public register",
        source_url="https://example.test/issued",
        classification="SINGLE_FAMILY",
        qualifies=True,
        score=30,
    )


def snapshot(folder):
    return {
        path.name: [
            (item.findtext("guid"), item.findtext("pubDate"))
            for item in ElementTree.parse(path).findall("./channel/item")
        ]
        for path in folder.glob("*.xml")
    }


class FeedRetentionTests(unittest.TestCase):
    def test_equal_ranked_membership_survives_storage_reload_at_cap(self):
        records = [permit(f"BP{i:03}") for i in range(251)]
        site = "https://example.test/"
        with TemporaryDirectory() as temp:
            root = Path(temp)
            feeds = root / "feeds"
            ledger = root / "permits.json"
            save_permits(ledger, records, "2026-12-05T00:00:00+00:00")
            write_all_feeds(feeds, records, site)
            prior = snapshot(feeds)
            restored = list(load_permits(ledger).values())
            self.assertNotEqual([p.key for p in records], [p.key for p in restored])

            write_all_feeds(feeds, restored, site)
            self.assertEqual(snapshot(feeds), prior)

            new = permit("BP-NEW", "2026-12-06")
            write_all_feeds(feeds, restored + [new], site)
            final = snapshot(feeds)
            for feed in ("new-construction.xml", "single-family.xml", "top-opportunities.xml"):
                self.assertEqual(len(prior[feed]), 250)
                self.assertEqual(len(final[feed]), 250)
                self.assertEqual(final[feed][0][0], new.key)
                self.assertEqual(final[feed][1:], prior[feed][:-1])
            for feed in ("commercial.xml", "multifamily.xml"):
                self.assertEqual(final[feed], prior[feed])


if __name__ == "__main__":
    unittest.main()
