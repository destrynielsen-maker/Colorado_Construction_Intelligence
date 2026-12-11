"""Verified new housing and principal commercial buildings from the Pikes Peak region."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import re
from typing import NamedTuple

import requests

from .base import CollectionResult, new_session
from ..models import Permit


INDEX = "https://www.pprbd.org/Information/Reports"
LOOKUP = "https://account.pprbd.org/PublicAccess/Permit_Details.aspx"
REPORTS = (
    ("monthly", "https://www.pprbd.org/File/Report?report=46", 31),
    ("weekly", "https://www.pprbd.org/File/Report?report=45", 7),
)
MAX_REPORT_BYTES = 4 * 1024 * 1024
DATE = r"\d{1,2}-[A-Za-z]{3}-\d{4}"
WINDOW = re.compile(rf"PROJECT CODE LISTING\s+({DATE})\s+TO\s+({DATE})", re.I)
PROJECT_CODE = re.compile(r"^\s*Project Code:\s*(\d{3,4})\s+(.+?)\s*$", re.I)
BUILDING = re.compile(rf"^\s*([A-Z0-9]{{5,12}})\s+B\s+({DATE})\s+ADDRESS:\s*(.*)$", re.I)
SUBTOTAL = re.compile(r"^\s*TOTAL NUMBER OF PERMITS:\s*([\d,]+)\s*$", re.I)
CONTRACTOR = re.compile(r"\bContr:\s*([^\r\n]+)", re.I)
COST = re.compile(r"\bCOST:\s*\$?([\d,]+(?:\.\d+)?)", re.I)
UNITS = re.compile(r"\bUNITS:\s*(\d+)\b", re.I)
PROJECT_DESCRIPTION = re.compile(r"^[ \t]*Project:[ \t]*(.*?)(?:[ \t]+Contr:|$)", re.I | re.M)
COMMERCIAL_DESCRIPTIONS = {
    "NEW COMMERCIAL BUILDING (CONDITIONED)",
    "NEW COMMERCIAL BUILDING (UNCONDITIONED)",
    "NEW COMMERCIAL BUILDING (CONDITIONED) / CORE AND SHELL ONLY",
}
COMMERCIAL_CODES = {"324", "327", "328"}
PROJECT_SCOPE = {
    "101": ("NEW SINGLE FAMILY HOUSING", "New Single Family Housing", "Single Family Residence (SFR)"),
    "102": ("NEW TOWN HOUSES (ATTACHED)", "New Attached Townhouse", "Townhouse"),
    "103": ("NEW DUPLEX", "New Duplex", "Duplex"),
    "324": ("NEW OFFICES, BANKS, AND PROFESSIONAL BLDGS/INT FINISHES", "New Commercial Building", "Nonresidential"),
    "327": ("STORES AND OTHER RETAIL BUILDINGS/INT FINISHES", "New Commercial Building", "Nonresidential"),
    "328": ("NONRESIDENTIAL BUILDINGS (STORAGE SHEDS, ETC)", "New Commercial Building", "Nonresidential"),
}


class Report(NamedTuple):
    start: date
    end: date
    permits: list[Permit]


def official_date(value: str) -> date:
    return datetime.strptime(value, "%d-%b-%Y").date()


def duration_window(text: str, today: date, max_days: int) -> tuple[date, date]:
    matches = {(official_date(start), official_date(end)) for start, end in WINDOW.findall(text)}
    if len(matches) != 1:
        raise RuntimeError("Pikes Peak permit report did not provide one official date window")
    start, end = matches.pop()
    if not start <= end <= today or (end - start).days + 1 > max_days:
        raise RuntimeError("Pikes Peak permit report has an invalid date window")
    return start, end


def section(lines: list[str], code: str = "101") -> tuple[list[str], int]:
    beginning = None
    for index, line in enumerate(lines):
        label = PROJECT_CODE.match(line)
        if label and label[1] == code:
            if label[2].upper() != PROJECT_SCOPE[code][0]:
                raise RuntimeError(f"Pikes Peak changed the meaning of Project Code {code}")
            beginning = index + 1
            break
    if beginning is None:
        if any(PROJECT_CODE.match(line) for line in lines) and any(SUBTOTAL.match(line) for line in lines):
            return [], 0
        raise RuntimeError("Pikes Peak permit report had no recognized project-code sections")
    for index in range(beginning, len(lines)):
        line = lines[index]
        total = SUBTOTAL.match(line)
        if total:
            return lines[beginning:index], int(total[1].replace(",", ""))
        label = PROJECT_CODE.match(line)
        if label and label[1] != code:
            break
    raise RuntimeError(f"Pikes Peak Project Code {code} had no official permit subtotal")


def parse_section(lines, url, start, end, code):
    scoped, count = section(lines, code)
    rows = [(index, match) for index, line in enumerate(scoped) if (match := BUILDING.match(line))]
    if len(rows) != count or len({match[1].upper() for _, match in rows}) != count:
        raise RuntimeError(f"Pikes Peak building rows did not reconcile to the Code {code} subtotal")

    _, permit_type, use = PROJECT_SCOPE[code]
    permits = []
    for position, (index, match) in enumerate(rows):
        number, raw_date, address = match.groups()
        issued = official_date(raw_date)
        if not start <= issued <= end or not address.strip():
            raise RuntimeError("Pikes Peak building record had an out-of-window date or missing jobsite")
        stop = rows[position + 1][0] if position + 1 < len(rows) else len(scoped)
        details = "\n".join(scoped[index + 1:stop])
        project = None
        if code in COMMERCIAL_CODES:
            description = PROJECT_DESCRIPTION.search(details)
            if not description or not description[1].strip():
                raise RuntimeError("Pikes Peak commercial building record had no official project description")
            project = " ".join(description[1].split())
            if project.upper() not in COMMERCIAL_DESCRIPTIONS:
                continue
        contractor = CONTRACTOR.search(details)
        valuation = COST.search(details)
        units = UNITS.search(details)
        reported_units = int(units[1]) if units else None
        raw = {"project_code": code, "report_coverage_start": start.isoformat(),
               "report_coverage_end": end.isoformat(), "permit_lookup_url": LOOKUP}
        if project:
            raw["description"] = project
        if code != "101" and reported_units is not None:
            raw["report_units"] = reported_units
        permits.append(
            Permit(
                state="CO",
                jurisdiction=PikesPeakCollector.name,
                permit_number=number.upper(),
                issued_date=issued.isoformat(),
                permit_type=permit_type,
                building_use=use,
                address=" ".join(address.split()),
                units=reported_units if code == "101" else None,
                valuation=float(valuation[1].replace(",", "")) if valuation else None,
                contractor=contractor[1].strip() if contractor else None,
                status="Issued" if code == "101" else None,
                source_name=PikesPeakCollector.name,
                source_url=url,
                raw=raw,
            )
        )
    return permits


def parse_report(text: str, url: str, today: date, max_days: int) -> Report:
    identity = re.sub(r"\W", "", text[:400]).upper()
    if "PIKESPEAKREGION" not in identity:
        raise RuntimeError("Pikes Peak permit report was missing its publisher identity")
    start, end = duration_window(text, today, max_days)
    lines = text.splitlines()
    permits = [permit for code in PROJECT_SCOPE for permit in parse_section(lines, url, start, end, code)]
    if len({permit.key for permit in permits}) != len(permits):
        raise RuntimeError("Pikes Peak permit identity is repeated across project codes")
    return Report(start, end, permits)


def fetch_report(session: requests.Session, url: str) -> str:
    parts = []
    size = 0
    with session.get(url, timeout=(12, 35), stream=True) as response:
        response.raise_for_status()
        if not response.headers.get("content-type", "").lower().startswith("text/plain"):
            raise RuntimeError("Pikes Peak did not return a public plain-text issue report")
        for chunk in response.iter_content(chunk_size=64 * 1024):
            size += len(chunk)
            if size > MAX_REPORT_BYTES:
                raise RuntimeError("Pikes Peak permit report exceeded its expected download size")
            parts.append(chunk)
    raw = b"".join(parts)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


class PikesPeakCollector:
    name = "Pikes Peak Regional Building Department"
    source_url = INDEX
    freshness_days = 8

    def collect(self, session: requests.Session | None = None) -> CollectionResult:
        client = session or new_session()
        today = datetime.now(timezone.utc).date()
        permits = {}
        periods = []
        for kind, url, max_days in REPORTS:
            result = parse_report(fetch_report(client, url), url, today, max_days)
            periods.append(f"{kind} {result.start} through {result.end} ({len(result.permits)} permits)")
            for record in result.permits:
                previous = permits.get(record.key)
                if previous and (previous.issued_date != record.issued_date or previous.permit_type != record.permit_type):
                    raise RuntimeError("Pikes Peak reports disagree on an official permit issue date or project code")
                permits[record.key] = record
        counts = Counter(permit.raw["project_code"] for permit in permits.values())
        scoped = ", ".join(f"Code {code}: {counts[code]}" for code in PROJECT_SCOPE)
        note = (
            "Official public issued-building reports, Codes 101 detached homes, 102 attached townhouses and "
            "103 duplex permits. Codes 324, 327 and 328 qualify only with an explicit new commercial building description. "
            + " and ".join(periods)
            + f". Overlapping reports reconcile to {len(permits)} unique issuer and permit IDs ({scoped})."
        )
        return CollectionResult(self.name, list(permits.values()), self.source_url, note)
