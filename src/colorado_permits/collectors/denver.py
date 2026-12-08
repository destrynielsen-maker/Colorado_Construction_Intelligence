from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

import requests

from ..models import Permit
from .base import CollectionResult, new_session


PERMIT_NUMBER = re.compile(r"20\d{2}-RESCON-\d{7}")
ACCESSORY_ADDRESS = re.compile(r"\b(?:ADU|ACCESSORY|CARPORT|GAR|GARAGE|SHED)\b", re.IGNORECASE)
DATE_BASIS = "Denver ArcGIS DATE_ISSUED, the day the construction permit fee was paid"


class DenverCollector:
    name = "Denver"
    freshness_days = 14
    lookback_days = 90
    page_size = 200
    layer_url = (
        "https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/ArcGIS/rest/services/"
        "ODC_DEV_RESIDENTIALCONSTPERMIT_P/FeatureServer/316"
    )
    source_url = layer_url
    fields = (
        "OBJECTID", "PERMIT_NUM", "DATE_ISSUED", "CLASS", "STAT_CODE_1", "STAT_CODE_2", "STAT_CODE_3",
        "UNITS", "CO_REQUIRED", "CANCEL", "ADDRESS", "VALUATION", "CONTRACTOR_NAME", "LOG_NUM",
    )

    def collect(self, session: requests.Session | None = None, today: date | None = None) -> CollectionResult:
        session = session or new_session()
        end = today or datetime.now(timezone.utc).date()
        start = end - timedelta(days=self.lookback_days - 1)
        base = {
            "where": f"DATE_ISSUED >= DATE '{start}' AND DATE_ISSUED < DATE '{end + timedelta(days=1)}' "
                     "AND CLASS = 'New Building'",
            "f": "json",
        }
        total = self.query(session, base | {"returnCountOnly": "true"}).get("count")
        if type(total) is not int or total < 0:
            raise RuntimeError("Denver did not return a valid permit count")

        permits: dict[str, Permit] = {}
        object_ids: set[int] = set()
        latest: date | None = None
        for offset in range(0, total, self.page_size):
            payload = self.query(session, base | {
                "outFields": ",".join(self.fields), "returnGeometry": "false", "orderByFields": "OBJECTID ASC",
                "resultOffset": offset, "resultRecordCount": self.page_size,
            })
            features = payload.get("features")
            if not isinstance(features, list) or len(features) != min(self.page_size, total - offset):
                raise RuntimeError("Denver permit page did not match the official result count")
            for feature in features:
                row = feature.get("attributes", {})
                if not isinstance(row, dict) or not set(self.fields).issubset(row):
                    raise RuntimeError("Denver permit fields changed")
                oid = row["OBJECTID"]
                if type(oid) is not int or oid in object_ids:
                    raise RuntimeError("Denver returned a missing or repeated ArcGIS object ID")
                object_ids.add(oid)
                if row["CLASS"] != "New Building":
                    raise RuntimeError("Denver returned a permit outside the requested work class")
                issued = self.issue_date(row["DATE_ISSUED"])
                if not start <= issued <= end:
                    raise RuntimeError("Denver returned a permit outside the requested issue dates")
                latest = max(latest or issued, issued)
                permit = self.to_permit(row, issued)
                if permit and permits.setdefault(permit.key, permit) != permit:
                    raise RuntimeError(f"Denver returned conflicting facts for {permit.permit_number}")

        note = (
            f"City-issued residential New Building records from {start} through {end}: "
            f"{total} GIS rows reconciled, {len(permits)} qualifying detached one-family permits. "
            f"Latest issue date among scanned New Building rows: {latest or 'none'}. "
            "Scope requires certificate of occupancy, one reported unit, sole statistical code 001, "
            "and no reported cancellation or accessory work in the address. "
            f"Issue date basis: {DATE_BASIS}. Latest status is unreported. "
            "Other residential types, commercial permits and planning records are outside coverage."
        )
        return CollectionResult(self.name, list(permits.values()), self.layer_url, note)

    def query(self, session: requests.Session, params: dict) -> dict:
        response = session.get(self.layer_url + "/query", params=params, timeout=25)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Denver ArcGIS rejected the public permit query")
        return payload

    @staticmethod
    def issue_date(value: int) -> date:
        if type(value) is not int:
            raise RuntimeError("Denver issue date is not an ArcGIS epoch timestamp")
        # This field carries Denver's printed calendar day at midnight UTC.
        return datetime.fromtimestamp(value / 1000, timezone.utc).date()

    def to_permit(self, row: dict, issued: date) -> Permit | None:
        if (row["STAT_CODE_1"] != "001" or row["STAT_CODE_2"] or row["STAT_CODE_3"]
                or row["UNITS"] != "1" or row["CO_REQUIRED"] != "Yes" or row["CANCEL"] is not None):
            return None
        address = str(row["ADDRESS"] or "").strip()
        if not address or ACCESSORY_ADDRESS.search(address):
            return None
        number = str(row["PERMIT_NUM"] or "").strip()
        if not PERMIT_NUMBER.fullmatch(number):
            raise RuntimeError("Denver returned an invalid construction permit number in the qualifying scope")
        evidence = urlencode({
            "where": f"PERMIT_NUM = '{number}'", "outFields": ",".join(self.fields[1:]),
            "returnGeometry": "false", "f": "html",
        })
        return Permit(
            state="CO", jurisdiction=self.name, permit_number=number, issued_date=issued.isoformat(),
            permit_type="New single family detached dwelling", address=address, units=1,
            valuation=row["VALUATION"], contractor=str(row["CONTRACTOR_NAME"] or "").strip() or None,
            source_name="City and County of Denver Residential Construction Permits",
            source_url=self.layer_url + "/query?" + evidence,
            raw={
                "building_log_number": row["LOG_NUM"],
                "source_work_class": row["CLASS"],
                "source_statistical_code": row["STAT_CODE_1"],
                "source_certificate_of_occupancy_required": row["CO_REQUIRED"],
                "issue_date_basis": DATE_BASIS,
            },
        )
