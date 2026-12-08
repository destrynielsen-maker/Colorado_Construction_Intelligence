from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from ..models import Permit
from .base import CollectionResult, new_session


MOUNTAIN = ZoneInfo("America/Denver")
NUMBER = re.compile(r"PR[RC]NEW20\d{7}")
DETACHED = re.compile(r"^\s*Permit Type\s*:\s*SFD\s*[- ]?\s*Boilerplate\b", re.I | re.M)
SHELL = re.compile(r"^\s*Permit Type\s*:\s*Shell\s*[- ]?\s*(\d+)\s*-\s*plex\b", re.I | re.M)
FOUNDATION = re.compile(r"\bfoundation[\s-]+only\b|cannot proceed with other inspections", re.I)
UNIT_SUFFIX = re.compile(r"\s+UNIT\s+[\w-]+$", re.I)


class ThorntonCollector:
    name = "Thornton"
    freshness_days = 14
    lookback_days = 90
    page_size = 500
    source_url = "https://maps.thorntonco.gov/citydevweb/rest/services/Permits/MapServer/1"
    fields = (
        "OBJECTID", "PermitNumber", "DateIssued", "Type", "WorkClass", "TypeOfWork", "BuildingUse", "Status",
        "Description", "TotalValuation", "ADDRESS", "CITY", "STATE",
    )

    def collect(self, session: requests.Session | None = None, today: date | None = None) -> CollectionResult:
        session = session or new_session()
        end = today or datetime.now(MOUNTAIN).date()
        start = end - timedelta(days=self.lookback_days - 1)
        query = {
            "where": f"DateIssued >= DATE '{start}' AND DateIssued < DATE '{end + timedelta(days=1)}'",
            "f": "json",
        }
        total = self.query(session, query | {"returnCountOnly": "true"}).get("count")
        if type(total) is not int or total < 0:
            raise RuntimeError("Thornton did not return a valid issue-window count")

        groups: dict[str, list[dict]] = defaultdict(list)
        object_ids: set[int] = set()
        for offset in range(0, total, self.page_size):
            payload = self.query(session, query | {
                "outFields": ",".join(self.fields), "returnGeometry": "false", "orderByFields": "OBJECTID ASC",
                "resultOffset": offset, "resultRecordCount": self.page_size,
            })
            features = payload.get("features")
            if not isinstance(features, list) or len(features) != min(self.page_size, total - offset):
                raise RuntimeError("Thornton permit page did not match the official result count")
            for feature in features:
                row = feature.get("attributes", {})
                if not isinstance(row, dict) or not set(self.fields).issubset(row):
                    raise RuntimeError("Thornton permit fields changed")
                oid = row["OBJECTID"]
                if type(oid) is not int or oid in object_ids:
                    raise RuntimeError("Thornton returned a missing or repeated ArcGIS object ID")
                object_ids.add(oid)
                issued = self.issue_date(row["DateIssued"])
                if not start <= issued <= end:
                    raise RuntimeError("Thornton returned a permit outside the requested issue dates")
                if NUMBER.fullmatch(str(row["PermitNumber"] or "")):
                    groups[row["PermitNumber"]].append(row)

        permits = []
        scope_held = 0
        for number, rows in groups.items():
            scopes = {self.scope(row) for row in rows}
            if scopes == {None}:
                if any(FOUNDATION.search(row["Description"] or "") for row in rows):
                    scope_held += 1
                continue
            if len(scopes) != 1:
                raise RuntimeError(f"Thornton returned conflicting construction scope for {number}")
            scope = scopes.pop()
            permits.append(self.grouped_permit(number, rows, *scope))

        note = (
            f"City issue dates from {start} through {end}: {total} GIS rows reconciled; "
            f"{len(permits)} unique scoped permits accepted. "
            f"{scope_held} foundation-only or similarly restricted permit identities held outside coverage. "
            "Scope covers detached single-family boilerplate homes, primary multifamily shells and selected "
            "ground-up commercial records. Townhome child permits and accessory work are excluded. "
            "Shell address rows share one permit number and valuation. Dates use the City's Mountain time zone. "
            "Coverage is limited to the City's mapped records."
        )
        return CollectionResult(self.name, permits, self.source_url, note)

    def query(self, session: requests.Session, params: dict) -> dict:
        response = session.get(self.source_url + "/query", params=params, timeout=30)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Thornton ArcGIS rejected the public permit query")
        return payload

    @staticmethod
    def issue_date(value: int) -> date:
        if type(value) is not int:
            raise RuntimeError("Thornton issue date is not an ArcGIS epoch timestamp")
        return datetime.fromtimestamp(value / 1000, timezone.utc).astimezone(MOUNTAIN).date()

    @staticmethod
    def scope(row: dict) -> tuple[str, int | None] | None:
        kind = (row["Type"] or "").strip()
        work = row["TypeOfWork"]
        description = row["Description"] or ""
        if (row["WorkClass"] != "001" or row["Status"] != "Permit(s) Issued"
                or row["CITY"] != "THORNTON" or row["STATE"] != "CO" or FOUNDATION.search(description)):
            return None
        if kind == "Residential New" and row["BuildingUse"] == "RES":
            if work == "Boilerplate" and DETACHED.search(description):
                return "New single family detached dwelling", 1
            if work == "Shell Building" and (match := SHELL.search(description)) and int(match[1]) > 1:
                return "New multifamily townhome shell", int(match[1])
        if kind == "Commercial New" and row["BuildingUse"] == "COM" and description:
            if work == "Shell Building (commercial)":
                return "New nonresidential commercial shell building", None
            if work == "Retail/Department Store":
                return "New mercantile use building", None
        return None

    def grouped_permit(self, number: str, rows: list[dict], permit_type: str, units: int | None) -> Permit:
        facts = {(row["DateIssued"], row["Description"], row["TotalValuation"]) for row in rows}
        addresses = sorted({(row["ADDRESS"] or "").strip() for row in rows})
        if len(facts) != 1 or "" in addresses or len(addresses) != (units or 1):
            raise RuntimeError(f"Thornton permit {number} has conflicting issue facts or unreconciled addresses")
        date_issued, description, valuation = facts.pop()
        building_addresses = sorted({UNIT_SUFFIX.sub("", address) for address in addresses})
        evidence = urlencode({
            "where": f"PermitNumber = '{number}'",
            "outFields": "PermitNumber,DateIssued,Type,TypeOfWork,Status,Description,ADDRESS,TotalValuation",
            "returnGeometry": "false", "f": "html",
        })
        return Permit(
            state="CO", jurisdiction=self.name, permit_number=number, issued_date=self.issue_date(date_issued).isoformat(),
            permit_type=permit_type, address=" | ".join(building_addresses), units=units, valuation=valuation,
            status=rows[0]["Status"], source_name="City of Thornton Building Permits",
            source_url=self.source_url + "/query?" + evidence,
            raw={
                "official_work_description": description,
                "source_type_of_work": rows[0]["TypeOfWork"],
                "official_source_addresses": addresses,
            },
        )
