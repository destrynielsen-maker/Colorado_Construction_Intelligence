"""Official new detached, duplex and multifamily issuances from the City of Boulder."""
from datetime import date, datetime, timedelta
from math import isfinite
import re
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from ..models import Permit


_DETACHED = "Building Permit - Single Family Detached Dwelling"
_ATTACHED = "Building Permit - Single Family Attached Dwelling"
_MULTIFAMILY = "Building Permit - Multifamily"
_PLEX = re.compile(
    r"^(?:Building [A-Za-z0-9]+:\s*)?New (?P<units>4|8)[- ]Plex(?: Type \d+,?)? Multifamily"
    r"(?: building)?\.?(?:\s+Approximately [\d,]+ SF\.?)?$", re.I,
)
_TYPES = {
    (_DETACHED, "1"): ("New home", re.compile(r"\bsingle[ -]family (?:home|residence|dwelling)\b", re.I)),
    (_ATTACHED, "2"): ("Duplex", re.compile(r"\bnew\b[^.;\n]{0,80}\bduplex\b", re.I)),
    (_MULTIFAMILY, "4"): ("Multifamily", _PLEX),
    (_MULTIFAMILY, "8"): ("Multifamily", _PLEX),
}
_LIMITED_WORK = re.compile(r"\b(?:foundation|footing|framing|shell|garage)[- ]only\b", re.I)
_FIELDS = (
    "ObjectId", "PermitID", "PermitNum", "MasterPermitNum", "IssuedDate", "AppliedDate",
    "StatusCurrent", "OriginalCity", "OriginalState", "OriginalZip", "OriginalAddress",
    "PermitType", "PermitWorkType", "Description", "ProjectName", "NewHousingUnits",
    "EstProjectCost", "ContractorCompanyName", "ContractorTrade",
)


def _valuation(value):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if isfinite(amount) and amount >= 0 else None


class BoulderCollector:
    name = "Boulder"
    freshness_days = 14
    lookback_days = 90
    page_size = 100
    source_url = (
        "https://services.arcgis.com/ePKBjXrBZ2vEEgWd/arcgis/rest/services/"
        "Construction_Permits/FeatureServer/0"
    )

    def _query(self, session, **params):
        response = session.get(f"{self.source_url}/query", params={"f": "json", **params}, timeout=(8, 25))
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise RuntimeError(f"Boulder ArcGIS query failed: {payload['error'].get('message')}")
        return payload

    def _object_ids(self, session, where):
        result = self._query(session, where=where, returnIdsOnly="true")
        ids = result.get("objectIds")
        if (result.get("objectIdFieldName") != "ObjectId" or not isinstance(ids, list)
                or any(type(value) is not int for value in ids) or len(set(ids)) != len(ids)):
            raise RuntimeError("Boulder ArcGIS returned invalid or duplicate object IDs")
        return sorted(ids)

    def _permit(self, row, start, end):
        category = row.get("PermitType")
        units = row.get("NewHousingUnits")
        scope = _TYPES.get((category, units))
        if (scope is None or "MasterPermitNum" not in row
                or row.get("MasterPermitNum") is not None or row.get("OriginalCity") != "BOULDER"
                or row.get("PermitWorkType") != "New" or row.get("StatusCurrent") != "Issued"):
            raise RuntimeError("Boulder ArcGIS returned a record outside the requested permit scope")

        official_date = row.get("IssuedDate")
        try:
            issued = date.fromisoformat(official_date)
            source_id = str(UUID(row.get("PermitID")))
        except (AttributeError, TypeError, ValueError) as exc:
            raise RuntimeError("Boulder record lacks a valid official issue date or PermitID") from exc
        if official_date != issued.isoformat() or not start <= issued <= end:
            raise RuntimeError("Boulder official issue date is outside the requested civil window")
        number = (row.get("PermitNum") or "").strip()
        if not number:
            raise RuntimeError("Boulder record lacks an official displayed permit number")

        building_use, primary_work = scope
        description = (row.get("Description") or "").strip()
        match = primary_work.search(description)
        if not match or _LIMITED_WORK.search(description):
            return source_id, None
        street = (row.get("OriginalAddress") or "").strip()
        evidence_fields = "PermitID,PermitNum,IssuedDate,PermitType,PermitWorkType,Description,NewHousingUnits"
        if category == _MULTIFAMILY:
            if match["units"] != units:
                raise RuntimeError("Boulder multifamily unit count conflicts with official description")
            if not re.fullmatch(r"BLD-MFD\d{4}-\d{5}", number) or not street or row.get("OriginalState") != "CO":
                raise RuntimeError("Boulder multifamily record lacks a verified number or jobsite")
            evidence_fields += ",OriginalAddress,OriginalCity,OriginalState,ProjectName,ContractorCompanyName,ContractorTrade"
        postal = " ".join(filter(None, (row.get("OriginalCity"), row.get("OriginalState"), row.get("OriginalZip"))))
        company = (row.get("ContractorCompanyName") or "").strip()
        contractor = (
            company if row.get("ContractorTrade") == "Contractor: General"
            and company.casefold() != "contractor of record not designated" else None
        )
        evidence = urlencode({
            "where": f"PermitID = '{source_id}'",
            "outFields": evidence_fields,
            "returnGeometry": "false", "f": "pjson",
        })
        return source_id, Permit(
            state="CO", jurisdiction=self.name, permit_number=number, issued_date=official_date,
            permit_type=category, building_use=building_use, project_name=(row.get("ProjectName") or "").strip() or None,
            address=", ".join(filter(None, (street, postal))), units=int(units),
            valuation=_valuation(row.get("EstProjectCost")), contractor=contractor or None, status=row["StatusCurrent"],
            source_name="City of Boulder Planning & Development Services", source_url=f"{self.source_url}/query?{evidence}",
            raw={
                "official_permit_id": source_id,
                "official_application_date": row.get("AppliedDate"),
                "official_work_type": row["PermitWorkType"],
                "official_description": description,
            },
        )

    def collect(self, session=None, as_of=None):
        if session is None:
            with new_session() as public_session:
                return self.collect(public_session, as_of)
        end = as_of or datetime.now(ZoneInfo("America/Denver")).date()
        start = end - timedelta(days=self.lookback_days - 1)
        where = (
            "OriginalCity = 'BOULDER' AND StatusCurrent = 'Issued' AND PermitWorkType = 'New'"
            " AND MasterPermitNum IS NULL"
            f" AND ((PermitType = '{_DETACHED}' AND NewHousingUnits = '1')"
            f" OR (PermitType = '{_ATTACHED}' AND NewHousingUnits = '2')"
            f" OR (PermitType = '{_MULTIFAMILY}' AND NewHousingUnits IN ('4','8')))"
            f" AND IssuedDate >= '{start}' AND IssuedDate <= '{end}'"
        )
        ids = self._object_ids(session, where)
        if self._query(session, where=where, returnCountOnly="true").get("count") != len(ids):
            raise RuntimeError("Boulder ArcGIS object IDs did not reconcile to the official count")

        permits, permit_ids = [], set()
        for offset in range(0, len(ids), self.page_size):
            page = ids[offset:offset + self.page_size]
            result = self._query(
                session, where=where, objectIds=",".join(map(str, page)),
                outFields=",".join(_FIELDS), returnGeometry="false",
            )
            rows = [feature["attributes"] for feature in result["features"]]
            if sorted(row["ObjectId"] for row in rows) != page or result.get("exceededTransferLimit"):
                raise RuntimeError("Boulder ArcGIS result did not reconcile to the requested object IDs")
            for row in rows:
                source_id, permit = self._permit(row, start, end)
                if source_id in permit_ids:
                    raise RuntimeError(f"Boulder ArcGIS repeated official PermitID {source_id}")
                permit_ids.add(source_id)
                if permit is not None:
                    permits.append(permit)

        if self._object_ids(session, where) != ids:
            raise RuntimeError("Boulder ArcGIS object IDs changed during collection")
        accepted = sorted(permits, key=lambda p: (p.issued_date, p.key), reverse=True)
        return CollectionResult(
            self.name, accepted, self.source_url,
            f"City of Boulder issue dates from {start} through {end}. "
            f"{len(ids)} source candidates reconciled, {len(accepted)} confirmed new residential permits. "
            "Scope is limited to principal detached homes, duplexes and explicit new four- and eight-plex "
            "multifamily buildings with matching unit counts and work descriptions.",
        )
