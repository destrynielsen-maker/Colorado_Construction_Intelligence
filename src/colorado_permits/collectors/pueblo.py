"""Issued primary buildings in SoCoBD's public Pueblo and Boone City report."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from ..models import Permit
from .base import CollectionResult, new_session


SOURCE = "https://socobd.com/reports/index.php"
REPORT = "https://socobd.com/reports/buildingreport.php"
PDF = "https://socobd.com/e-content/building-permit-pdf-generation.php"
ISSUER = "Pueblo and Boone"
PUBLISHER = "Southern Colorado Building Department"
HEADINGS = ("City Buildings", "Manufactured City Buildings", "County Buildings",
            "Manufactured County Buildings", "Demos")
COLUMNS = ("Permit", "Owner", "No.", "Unit", "Street", "Contractor", "Phone Number",
           "Workclass", "Value", "Date")
CLASSES = {
    "101 New Residence": ("Single Family", 1),
    "101 New Single Family Residence": ("Single Family", 1),
    "328 New Coml Bldg": ("Commercial", None),
    "328 New Commercial Building": ("Commercial", None),
}
ROW_ID = re.compile(r"\d{7}")
REPORT_DATES = re.compile(
    r'building-permit-pdf-generation\.php\?startyear="\s*\+\s*"(\d{4}-\d{2}-\d{2})"'
    r'\s*\+\s*"&endyear="\s*\+\s*"(\d{4}-\d{2}-\d{2})"'
)


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables: list[list[tuple[str, ...]]] = []
        self._table: list[tuple[str, ...]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("th", "td") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._table.append(tuple(self._row))
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None


def _permit(row, issued):
    number, _, street_no, unit, street, contractor, _, work, value, _ = row
    scope = CLASSES.get(work)
    if scope is None and work.partition(" ")[0] in {"101", "328"}:
        raise ValueError("SoCoBD issued primary building workclass label changed")
    if scope is None or unit not in ("", "0"):
        return None
    if not re.fullmatch(r"\d+[A-Z]?", street_no) or not re.fullmatch(r"\S.*\s8\d{4}", street):
        raise ValueError("SoCoBD primary building lacks a complete printed jobsite")
    if not re.fullmatch(r"\$[\d,]+(?:\.\d{2})?", value):
        raise ValueError("SoCoBD primary building has an unrecognized printed valuation")
    building_use, units = scope
    label = "New Single Family Residence" if units == 1 else "New Commercial Building"
    evidence = PDF + "?" + urlencode({"startyear": issued.isoformat(), "endyear": issued.isoformat()})
    company = contractor if contractor and contractor.upper() not in {"OWNER", "HOMEOWNER", "N/A", "NONE", "0"} else None
    return Permit(
        state="CO", jurisdiction=ISSUER, permit_number=number, issued_date=issued.isoformat(),
        permit_type=label, building_use=building_use, project_name=label,
        address=f"{street_no} {street}", units=units,
        valuation=float(value[1:].replace(",", "")), contractor=company, status="Issued",
        source_name=PUBLISHER, source_url=evidence,
        raw={"permitclass": building_use, "permittypedesc": "New", "description": label,
             "source_section": HEADINGS[0], "source_workclass": work, "official_issue_date": issued.isoformat()},
    )


def parse_report(html, start, end):
    dates = REPORT_DATES.findall(html)
    headings = tuple(re.findall(r"<h2>\s*([^<]+?)\s*</h2>", html, re.I))
    totals = tuple(map(int, re.findall(r"Total Permits:\s*<strong>(\d+)</strong>", html)))
    if dates != [(start.isoformat(), end.isoformat())] or headings != HEADINGS or len(totals) != len(HEADINGS):
        raise ValueError("SoCoBD issued report dates, sections or printed totals changed")
    parsed = _Tables()
    parsed.feed(html)
    parsed.close()
    if len(parsed.tables) != len(HEADINGS):
        raise ValueError("SoCoBD report did not return all printed tables")

    seen, permits = {}, []
    for heading, table, count in zip(HEADINGS, parsed.tables, totals):
        if not table or table[0] != COLUMNS:
            raise ValueError("SoCoBD issued report column layout changed")
        data = table[1:]
        if count == 0 and data == [("0",) * len(COLUMNS)]:
            data = []
        if len(data) != count:
            raise ValueError(f"SoCoBD {heading} rows do not match its printed subtotal")
        for row in data:
            if len(row) != len(COLUMNS) or not ROW_ID.fullmatch(row[0]) or row[0] in seen:
                raise ValueError("SoCoBD issued report has a missing or repeated permit ID")
            issued = date.fromisoformat(row[-1])
            if row[-1] != issued.isoformat() or not start <= issued <= end:
                raise ValueError("SoCoBD printed issue date is outside the requested window")
            seen[row[0]] = issued.isoformat()
            if heading == HEADINGS[0] and (permit := _permit(row, issued)):
                permits.append(permit)
    return seen, permits


def fetch_window(session, start, end, report_type="Data"):
    form = {"type": report_type, "startyear": start.isoformat(), "endyear": end.isoformat()}
    with session.post(REPORT, data=form, timeout=(8, 30), allow_redirects=False) as response:
        response.raise_for_status()
        if (response.status_code != 200 or len(response.content) > 3_000_000
                or response.headers.get("Content-Type", "").split(";", 1)[0] != "text/html"):
            raise ValueError("SoCoBD issued report returned an unexpected response")
        return parse_report(response.text, start, end)


class PuebloCollector:
    name = ISSUER
    source_url = SOURCE
    freshness_days = 14

    def collect(self, session: requests.Session | None = None,
                today: date | None = None) -> CollectionResult:
        if session is None:
            with new_session() as public:
                return self.collect(public, today)
        end = today or datetime.now(ZoneInfo("America/Denver")).date()
        prior_end = end.replace(day=1) - timedelta(days=1)
        start = prior_end.replace(day=1)
        windows = ((start, prior_end), (end.replace(day=1), end))
        seen, permits = {}, []
        for first, last in windows:
            dated, result = fetch_window(session, first, last)
            if seen.keys() & dated.keys():
                raise ValueError("SoCoBD repeated an issued permit ID across reporting windows")
            seen.update(dated)
            permits.extend(result)
        latest = max((permit.issued_date for permit in permits), default="none in the current window")
        note = (
            f"SoCoBD's City Buildings scope for Pueblo and Boone, issued {start} through {end}. "
            f"{len(seen)} dated records reconciled to their official report subtotals. "
            f"{len(permits)} explicit new detached homes or whole commercial buildings with no unit number. "
            f"Latest qualifying issue: {latest}. Unincorporated Pueblo County, manufactured buildings, "
            "accessory work, commercial units, repairs and reissues fall outside this collector."
        )
        return CollectionResult(self.name, permits, self.source_url, note)
