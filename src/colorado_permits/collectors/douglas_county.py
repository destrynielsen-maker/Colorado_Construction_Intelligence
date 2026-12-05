"""Official new home and multifamily issuances in unincorporated Douglas County."""
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from ..models import Permit


_BUILDING_USES = {
    "Residential": {"RS - Custom": "New home", "RS - Stock": "New home"},
    "Multi-Family": {"MF - Apartment": "Apartment", "MF - Townhouse": "Townhouse"},
}
_FIELDS = (
    "OBJECTID", "PERMIT_NUMBER", "PERMIT_JOB_TYPE", "CONSTRUCTION_CATEGORY", "DESCRIPTION",
    "SCOPE_OF_WORK", "ISSUED_DATE", "STATUS_CURRENT", "JURISDICTION", "ORIGINAL_ADDRESS_1",
    "ORIGINAL_ADDRESS_2", "ORIGINAL_CITY", "ORIGINAL_STATE", "ORIGINAL_ZIP", "JOB_VALUATION",
    "SUBDIVISION_NAME",
)


class DouglasCountyCollector:
    name = "Douglas County"
    freshness_days = 14
    lookback_days = 90
    page_size = 250
    source_url = (
        "https://services.arcgis.com/seTexOicoRXDvRsJ/arcgis/rest/services/"
        "All_Permits_View/FeatureServer/0"
    )

    def _query(self, session, **params):
        response = session.get(f"{self.source_url}/query", params={"f": "json", **params}, timeout=(8, 25))
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise RuntimeError(f"Douglas County ArcGIS query failed: {payload['error'].get('message')}")
        return payload

    def _object_ids(self, session, where):
        result = self._query(session, where=where, returnIdsOnly="true")
        ids = result.get("objectIds")
        if (result.get("objectIdFieldName") != "OBJECTID" or not isinstance(ids, list)
                or any(type(value) is not int for value in ids) or len(set(ids)) != len(ids)):
            raise RuntimeError("Douglas County returned invalid or duplicate object IDs")
        return sorted(ids)

    def _permit(self, row, start, end):
        category = row["CONSTRUCTION_CATEGORY"]
        subtype = row["DESCRIPTION"]
        building_use = _BUILDING_USES.get(category, {}).get(subtype)
        if (row["JURISDICTION"] != self.name or row["PERMIT_JOB_TYPE"] != "Building"
                or row["SCOPE_OF_WORK"] != "New" or building_use is None):
            raise RuntimeError("Douglas County ArcGIS returned a permit outside its verified scope")
        number = (row["PERMIT_NUMBER"] or "").strip()
        stamp = row["ISSUED_DATE"]
        if not number or type(stamp) is not int:
            raise RuntimeError("Douglas County record lacks a permit number or official issue date")
        issued = datetime.fromtimestamp(stamp / 1000, tz=timezone.utc)
        if issued.time() != time() or not start <= issued.date() <= end:
            raise RuntimeError("Douglas County issue-date encoding or collection window changed")
        street = " ".join(filter(None, (row["ORIGINAL_ADDRESS_1"], row["ORIGINAL_ADDRESS_2"])))
        postal = " ".join(filter(None, (row["ORIGINAL_CITY"], row["ORIGINAL_STATE"], row["ORIGINAL_ZIP"])))
        safe_number = number.replace("'", "''")
        evidence = urlencode({
            "where": f"PERMIT_NUMBER = '{safe_number}' AND JURISDICTION = 'Douglas County'",
            "outFields": ",".join(_FIELDS), "returnGeometry": "false", "f": "pjson",
        })
        return Permit(
            state="CO", jurisdiction=self.name, permit_number=number,
            issued_date=issued.date().isoformat(), permit_type=subtype, building_use=building_use,
            address=", ".join(part.strip() for part in (street, postal) if part.strip()),
            units=1 if category == "Residential" else None, valuation=row["JOB_VALUATION"],
            status=row["STATUS_CURRENT"], source_name="Douglas County Building Division",
            source_url=f"{self.source_url}/query?{evidence}",
            raw={"construction_category": category, "work_scope": row["SCOPE_OF_WORK"],
                 "source_issued_validated": True, "subdivision_name": row["SUBDIVISION_NAME"]},
        )

    def collect(self, session=None, today=None):
        if session is None:
            with new_session() as public_session:
                return self.collect(public_session, today)
        end = today or datetime.now(ZoneInfo("America/Denver")).date()
        start = end - timedelta(days=self.lookback_days - 1)
        stop = end + timedelta(days=1)
        categories = []
        for category, subtypes in _BUILDING_USES.items():
            labels = ", ".join(f"'{label}'" for label in subtypes)
            categories.append(f"(CONSTRUCTION_CATEGORY = '{category}' AND DESCRIPTION IN ({labels}))")
        where = (
            "JURISDICTION = 'Douglas County' AND PERMIT_JOB_TYPE = 'Building' AND SCOPE_OF_WORK = 'New'"
            f" AND ({' OR '.join(categories)})"
            f" AND ISSUED_DATE >= TIMESTAMP '{start} 00:00:00'"
            f" AND ISSUED_DATE < TIMESTAMP '{stop} 00:00:00'"
        )
        ids = self._object_ids(session, where)
        permits = {}
        for offset in range(0, len(ids), self.page_size):
            page = ids[offset:offset + self.page_size]
            result = self._query(
                session, where=where, objectIds=",".join(map(str, page)),
                outFields=",".join(_FIELDS), returnGeometry="false",
            )
            features = [feature["attributes"] for feature in result["features"]]
            if sorted(row["OBJECTID"] for row in features) != page or result.get("exceededTransferLimit"):
                raise RuntimeError("Douglas County ArcGIS result did not reconcile to the requested object IDs")
            for row in features:
                permit = self._permit(row, start, end)
                if permit.key in permits:
                    raise RuntimeError(f"Douglas County repeated official permit {permit.permit_number}")
                permits[permit.key] = permit
        if self._object_ids(session, where) != ids:
            raise RuntimeError("Douglas County ArcGIS object IDs changed during collection")
        return CollectionResult(
            self.name,
            sorted(permits.values(), key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True),
            self.source_url,
            f"Unincorporated Douglas County. Official issue dates searched from {start} through {end}. "
            f"{len(permits)} records reconciled. Source scope covers explicit custom and stock new homes "
            "and new apartment and townhouse permits. Building records in incorporated towns are separate.",
        )
