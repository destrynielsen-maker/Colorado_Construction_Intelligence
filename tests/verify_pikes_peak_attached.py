"""Read-only acceptance against the official November and weekly issued building reports."""
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from colorado_permits import pipeline
from colorado_permits.collectors.base import new_session
from colorado_permits.collectors.pikes_peak import COMMERCIAL_CODES, PikesPeakCollector, REPORTS, fetch_report, parse_report
from colorado_permits.storage import load_permits


COMMERCIAL_CONTROLS = {
    "Q68096": ("2026-11-04", "324"),
    "Q69124": ("2026-11-11", "327"),
    "Q70507": ("2026-11-20", "327"),
    "Q69121": ("2026-11-11", "328"),
    "Q69125": ("2026-11-11", "328"),
    "Q69126": ("2026-11-11", "328"),
    "Q69127": ("2026-11-11", "328"),
    "Q69129": ("2026-11-11", "328"),
    "Q69130": ("2026-11-11", "328"),
    "Q69131": ("2026-11-11", "328"),
    "Q69132": ("2026-11-11", "328"),
    "Q69271": ("2026-11-12", "328"),
}


def feed_map(folder):
    return {p.name: {item.findtext("guid"): item.findtext("pubDate")
                    for item in ElementTree.parse(p).findall(".//item")} for p in folder.glob("*.xml")}


def main():
    today = datetime(2026, 12, 11, tzinfo=timezone.utc).date()
    entries = {}
    raw = {}
    with new_session() as session:
        for _, url, width in REPORTS:
            raw[url] = fetch_report(session, url)
            result = parse_report(raw[url], url, today, width)
            for permit in result.permits:
                previous = entries.get(permit.key)
                assert previous is None or (previous.issued_date, previous.raw["project_code"]) == (
                    permit.issued_date, permit.raw["project_code"])
                entries[permit.key] = permit
    attached = {p.permit_number: (p.issued_date, p.raw["project_code"])
                for p in entries.values() if p.raw["project_code"] in {"102", "103"}}
    commercial = {p.permit_number: (p.issued_date, p.raw["project_code"])
                  for p in entries.values() if p.raw["project_code"] in COMMERCIAL_CODES}
    assert commercial == COMMERCIAL_CONTROLS
    assert {p.address for p in entries.values() if p.permit_number == "Q70507"} == {
        "6640 CAMDEN BLVD FOUNTAIN 80817"}
    assert sum(code == "102" for _, code in attached.values()) == 49
    assert sum(code == "103" for _, code in attached.values()) == 1
    assert attached["Q69875"] == ("2026-11-17", "102") and attached["Q71781"] == ("2026-12-03", "103")
    assert sum(p.permit_number == "Q72072" and p.issued_date == "2026-12-04" for p in entries.values()) == 1
    assert sum(p.permit_number == "Q67638" and p.issued_date == "2026-11-02" for p in entries.values()) == 1
    with patch("colorado_permits.collectors.pikes_peak.fetch_report", side_effect=lambda _, url: raw[url]):
        collector = PikesPeakCollector()
        observed = collector.collect(object())
        repeated = collector.collect(object())
    assert observed == repeated
    assert len(observed.permits) == len(entries)

    with TemporaryDirectory() as temp:
        root = Path(temp)
        shutil.copytree("data", root / "data")
        shutil.copytree("public", root / "public")
        ledger = root / "data/permits.json"
        public = root / "public"
        prior = load_permits(ledger)
        feeds = public / "feeds"
        old_feeds = feed_map(feeds)
        with patch.object(pipeline, "COLLECTORS", [collector]):
            with patch.object(collector, "collect", return_value=observed):
                pipeline.run(root)
                success = pipeline.run(root)["sources"][0]
            live = load_permits(ledger)
            assert len(live) == len(prior.keys() | entries.keys())
            assert all(retained.issued_date == live[key].issued_date and retained.first_seen_at == live[key].first_seen_at
                       for key, retained in prior.items())
            data = public / "data"
            rows = json.loads((data / "permits.json").read_text(encoding="utf-8"))["permits"]
            with (data / "permits.csv").open(encoding="utf-8", newline="") as stream:
                tabular = list(csv.DictReader(stream))
            fields = ("permit_number", "issued_date", "classification")
            controls = [{tuple(row[field] for field in fields) for row in sample
                         if row["permit_number"] in (attached.keys() | commercial.keys())
                         and row["jurisdiction"] == collector.name} for sample in (rows, tabular)]
            assert controls[0] == controls[1] == (
                {(pid, day, "MULTIFAMILY") for pid, (day, _) in attached.items()}
                | {(pid, day, "COMMERCIAL") for pid, (day, _) in commercial.items()}
            )
            active = feed_map(feeds)
            attached_keys = {permit.key for permit in entries.values() if permit.permit_number in attached}
            assert attached_keys <= active["multifamily.xml"].keys()
            assert not (attached_keys & active["single-family.xml"].keys())
            commercial_keys = {permit.key for permit in entries.values() if permit.permit_number in commercial}
            assert commercial_keys <= active["commercial.xml"].keys()
            assert not (commercial_keys & (active["single-family.xml"].keys() | active["multifamily.xml"].keys()))
            for name, old in old_feeds.items():
                assert all(active[name][key] == old[key] for key in active[name].keys() & old.keys())
                if old.keys() - active[name].keys():
                    assert len(active[name]) == 250
            with patch.object(collector, "collect", side_effect=RuntimeError("fixture unavailable")):
                failure = pipeline.run(root)["sources"][0]
            assert failure["technical_status"] == "error" and failure["last_success_at"] == success["last_success_at"]
            assert load_permits(ledger) == live and feed_map(feeds) == active
    print(json.dumps({"attached_controls": attached, "commercial_controls": commercial,
                      "coverage": observed.note, "preserved": len(prior)}))


if __name__ == "__main__":
    main()
