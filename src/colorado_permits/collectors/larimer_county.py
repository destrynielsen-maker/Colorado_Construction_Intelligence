"""Larimer County primary-building issuances from the public EnerGov guest search."""

from datetime import date, datetime, time, timedelta, timezone
import re
from uuid import UUID
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from ..models import Permit


_PORTAL = "https://onlineportal.larimer.org/EnerGov_Prod/selfservice"
_TENANT = "LarimerCOProd"
_HOME = f"{_PORTAL}/{_TENANT}"
_SEARCH = f"{_PORTAL}/api/energov/search"
_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "tenantId": "1",
    "tenantName": _TENANT,
    "Tyler-TenantUrl": _TENANT,
    "Tyler-Tenant-Culture": "en-US",
    "Referer": _HOME,
}
_BUILDING_USE = {
    "New Single Family Home": "New home",
    "New Commercial Building": "Non-residential",
}
_ISSUED = "BLD Issued"
_PERMIT_MODULE = 2
_PERMIT_NUMBER = re.compile(r"\d{2}-(?:RES|COM)\d{4,}")
_NON_PRIMARY = re.compile(
    r"\b(?:adu|accessory dwelling|detached utility|garage only|fence|swimming pool|"
    r"antenna|fuel tank|cell tower|tenant finish|tenant improvement|addition|"
    r"alteration|remodel|repair)\b",
    re.I,
)


def _query_bound(day, local_zone):
    midnight = datetime.combine(day, time.min, tzinfo=local_zone)
    return midnight.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _official_issue_day(value):
    if not isinstance(value, str):
        raise RuntimeError("Larimer County permit has no official issue date")
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise RuntimeError("Larimer County official issue date is not a valid ISO value") from exc
    if stamp.tzinfo is not None:
        raise RuntimeError("Larimer County official issue date is no longer a local civil value")
    return stamp.date()


def _request(session, method, url, payload=None):
    response = session.request(
        method, url, headers=_HEADERS, json=payload, timeout=(8, 22), allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200 or response.url != url:
        raise RuntimeError("Unexpected Larimer County public guest response")
    return response


def _result(response):
    body = response.json()
    if not isinstance(body, dict) or body.get("Success") is not True or not isinstance(body.get("Result"), dict):
        raise RuntimeError("Larimer County public permit search did not return a successful result")
    return body["Result"]


def _permit(row, issue_day, uuid):
    category = row.get("CaseType")
    use = _BUILDING_USE.get(category)
    if not use or row.get("CaseWorkclass") != "New" or row.get("CaseStatus") != _ISSUED:
        return None
    number = row["CaseNumber"]
    if not _PERMIT_NUMBER.fullmatch(number):
        raise RuntimeError("Larimer County primary building is missing its expected official permit number")
    description = (row.get("Description") or "").strip()
    if _NON_PRIMARY.search(description):
        return None

    address = row.get("Address")
    site = ""
    if isinstance(address, dict) and address.get("AddressTypeName") == "Location":
        site = (address.get("FullAddress") or "").strip()

    return Permit(
        state="CO", jurisdiction="Larimer County", permit_number=number, issued_date=issue_day.isoformat(),
        permit_type=category, building_use=use, project_name=description or None, address=site,
        status=_ISSUED, source_name="Larimer County Building Division",
        source_url=f"{_HOME}#/permit/{uuid}",
        raw={
            "official_issue_timestamp": row["IssueDate"],
            "official_application_timestamp": row.get("ApplyDate"),
            "official_permit_type": category,
            "official_work_class": row["CaseWorkclass"],
        },
    )


class LarimerCountyCollector:
    name = "Larimer County"
    source_url = f"{_HOME}#/search"
    freshness_days = 14
    lookback_days = 30
    window_days = 7
    page_size = 25
    max_pages = 16

    def _window(self, session, template, start, end, local_zone, permit_ids, case_ids):
        first_page = None
        permits = []
        for page in range(1, self.max_pages + 1):
            options = {
                **template, "Keyword": "", "ExactMatch": True, "SearchModule": _PERMIT_MODULE,
                "FilterModule": 1, "SearchMainAddress": False, "PageNumber": 0,
                "PageSize": 0, "SortBy": "relevance", "SortAscending": True,
                "PermitCriteria": {
                    **template["PermitCriteria"], "PermitTypeId": "none", "PermitStatusId": "none",
                    "IssueDateFrom": _query_bound(start, local_zone),
                    "IssueDateTo": _query_bound(end, local_zone), "SearchMainAddress": False,
                    "EnableDescriptionSearch": False, "PageNumber": page, "PageSize": self.page_size,
                    "SortBy": "PermitNumber.keyword", "SortAscending": False,
                },
            }
            result = _result(_request(session, "POST", f"{_SEARCH}/search", options))
            total, pages, rows = (result.get(key) for key in ("TotalFound", "TotalPages", "EntityResults"))
            if type(total) is not int or type(pages) is not int or not 0 <= pages <= self.max_pages or total < 0:
                raise RuntimeError("Larimer County result has invalid or unbounded pagination")
            expected_pages = (total + self.page_size - 1) // self.page_size
            if pages != expected_pages and (total, pages) != (0, 1):
                raise RuntimeError("Larimer County result page count disagrees with total")
            if first_page is None:
                first_page = (total, pages)
            if (total, pages) != first_page:
                raise RuntimeError("Larimer County result count changed while paging")
            expected_rows = min(self.page_size, max(0, total - (page - 1) * self.page_size))
            if not isinstance(rows, list) or len(rows) != expected_rows:
                raise RuntimeError("Larimer County returned an incomplete issue-date page")

            for row in rows:
                if not isinstance(row, dict) or row.get("ModuleName") != _PERMIT_MODULE:
                    raise RuntimeError("Larimer County issue-date search returned a non-permit row")
                number, identity = row.get("CaseNumber"), row.get("CaseId")
                if not isinstance(number, str) or not number or not isinstance(identity, str):
                    raise RuntimeError("Larimer County returned a missing permit identity")
                try:
                    uuid = str(UUID(identity))
                except ValueError as exc:
                    raise RuntimeError("Larimer County returned an invalid case UUID") from exc
                if number.upper() in permit_ids or uuid in case_ids:
                    raise RuntimeError("Larimer County returned a duplicate permit identity")
                permit_ids.add(number.upper())
                case_ids.add(uuid)

                issue_day = _official_issue_day(row.get("IssueDate"))
                if not start <= issue_day <= end:
                    raise RuntimeError("Larimer County returned a date outside the issue window")
                permit = _permit(row, issue_day, uuid)
                if permit is not None:
                    permits.append(permit)
            if page >= pages:
                return permits, total
        raise RuntimeError("Larimer County issue-date search reached the page limit")

    def collect(self, session=None, as_of: date | None = None):
        if session is None:
            with new_session() as public:
                return self.collect(public, as_of)
        local_zone = ZoneInfo("America/Denver")
        end = as_of or datetime.now(local_zone).date()
        start = end - timedelta(days=self.lookback_days - 1)
        _request(session, "GET", _HOME)
        template = _result(_request(session, "GET", f"{_SEARCH}/criteria"))
        criteria = template.get("PermitCriteria")
        if not isinstance(criteria, dict) or not {"IssueDateFrom", "IssueDateTo"} <= criteria.keys():
            raise RuntimeError("Larimer County public guest criteria lack official issue dates")

        permit_ids, case_ids = set(), set()
        permits, inspected = [], 0
        cursor = start
        while cursor <= end:
            upper = min(end, cursor + timedelta(days=self.window_days - 1))
            window, total = self._window(session, template, cursor, upper, local_zone, permit_ids, case_ids)
            permits.extend(window)
            inspected += total
            cursor = upper + timedelta(days=1)

        return CollectionResult(
            self.name,
            sorted(permits, key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True),
            self.source_url,
            "Larimer County Building Division issuances. "
            f"{inspected} public permit records reconciled from {start} through {end}; "
            f"{len(permits)} issued new single-family homes and new principal commercial buildings collected. "
            "County issuer follows the official permitting source, independent of postal city.",
        )
