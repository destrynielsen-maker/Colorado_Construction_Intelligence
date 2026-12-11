"""Verify the configured Thornton access hold using the standard publication path."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors import ThorntonCollector
from colorado_permits.storage import load_permits


def feed_map(folder):
    return {p.name: {item.findtext("guid"): item.findtext("pubDate")
                    for item in ElementTree.parse(p).findall(".//item")} for p in folder.glob("*.xml")}


class ThorntonRetentionTest(TestCase):
    def test_production_holds_the_route_and_publishes_existing_history(self):
        collector, = [one for one in pipeline.COLLECTORS if isinstance(one, ThorntonCollector)]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree("data", root / "data")
            shutil.copytree("public", root / "public")
            ledger = root / "data/permits.json"
            public = root / "public"
            prior = load_permits(ledger)
            feeds = public / "feeds"
            old_feeds = feed_map(feeds)
            previous = pipeline._previous(public / "data/sources.json")["Thornton"]
            prior_statewide = json.loads((public / "data/permits.json").read_text(encoding="utf-8"))["permits"]
            with patch.object(pipeline, "COLLECTORS", [collector]), patch.object(collector, "collect") as collect:
                health = pipeline.run(root)["sources"][0]
                replay = pipeline.run(root)["sources"][0]
            collect.assert_not_called()
            assert prior == load_permits(ledger)
            assert health == replay
            assert health["cached_qualifying_records"] == sum(
                p.jurisdiction == "Thornton" and p.qualifies for p in prior.values())
            assert health["cached_qualifying_records"] >= 42
            assert health["last_attempt_at"] == previous["last_attempt_at"]
            assert health["last_success_at"] == previous["last_success_at"]
            assert "Access hold" in health["note"] and health["technical_status"] == "error"
            assert health["newest_permit_date"] == previous["newest_permit_date"]
            after = json.loads((public / "data/permits.json").read_text(encoding="utf-8"))["permits"]
            for rows in (prior_statewide, after):
                rows.sort(key=lambda record: (record["jurisdiction"], record["permit_number"]))
            assert prior_statewide == after
            after_feeds = feed_map(feeds)
            assert old_feeds == after_feeds
            print(json.dumps({"retained_history": len(prior), "published_ids": len(after), "thornton": health,
                              "subscriptions": {name: len(items) for name, items in after_feeds.items()}}))
