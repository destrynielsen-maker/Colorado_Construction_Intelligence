"""Official issued detached homes and multifamily buildings in the City of Arvada."""

import csv
from datetime import datetime, timedelta
from html.parser import HTMLParser
from io import StringIO
import re
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from ..models import Permit


_PREFIX = "ctl00$cplMain$"
_ISSUED = "Permit_Main.ISSUED"
_SEARCH_RESULT = re.compile(r"Your search returned\s+([0-9,]+)\s+total record\(s\)\.", re.I)
_SCOPE = {
    ("NEW SINGLE FAMILY", "NEW SF DETACHED"): ("New home", 1),
    ("COMMERCIAL", "NEW MULTI-FAMILY"): ("Multifamily", None),
}
_FIELDS = {
    "Permit Number", "Issued Date", "Permit Type", "Permit Sub Type", "Status",
    "Address", "Job Value", "Contractor Name", "Subdivision",
}
_STATUSES = {"ISSUED", "FINALED"}


class SearchForm(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.values = {}
        self.select_name = None
        self.challenge = False
        self.feed(html)
        self.close()
        if self.challenge:
            raise RuntimeError("Arvada public permit search requires verification")
        if not {"__VIEWSTATE", f"{_PREFIX}ddSearchBy", f"{_PREFIX}ddSearchOper"} <= self.values.keys():
            raise RuntimeError("Arvada public permit search form changed")

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if "g-recaptcha" in (attrs.get("class") or "").split() or attrs.get("data-sitekey"):
            self.challenge = True
        name = attrs.get("name")
        if tag == "input" and name and "disabled" not in attrs:
            kind = attrs.get("type")
            if kind in ("hidden", "text") or kind in ("checkbox", "radio") and "checked" in attrs:
                self.values[name] = attrs.get("value") or ""
        if tag == "select":
            self.select_name = name
        if tag == "option" and self.select_name:
            if self.select_name not in self.values or "selected" in attrs:
                self.values[self.select_name] = attrs.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "select":
            self.select_name = None

    def submit(self, action, **controls):
        return {
            **self.values, "__EVENTTARGET": f"{_PREFIX}{action}", "__EVENTARGUMENT": "",
            **{f"{_PREFIX}{key}": value for key, value in controls.items()},
        }


class ArvadaCollector:
    name = "Arvada"
    freshness_days = 14
    lookback_days = 14
    source_url = "https://permits.arvada.org/eTRAKiT3/Search/permit.aspx"
    max_rows = 1000
    max_response_bytes = 3_000_000

    def _read(self, session, data=None, expect_csv=False):
        headers = {"Referer": self.source_url}
        options = {"headers": headers, "timeout": (8, 25), "stream": True}
        response = (session.get(self.source_url, **options) if data is None
                    else session.post(self.source_url, data=data, **options))
        with response:
            response.raise_for_status()
            if response.url != self.source_url:
                raise RuntimeError("Arvada public permit request redirected outside its search form")
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
            expected = "text/csv" if expect_csv else "text/html"
            if mime != expected:
                raise RuntimeError(f"Arvada returned {mime or 'an unknown content type'} instead of {expected}")
            payload = bytearray()
            for chunk in response.iter_content(chunk_size=16_384):
                payload.extend(chunk)
                if len(payload) > self.max_response_bytes:
                    raise RuntimeError("Arvada public permit response exceeded its size limit")
        return payload.decode("utf-8-sig")

    def _issued_rows(self, session, start):
        form = SearchForm(self._read(session))
        html = self._read(session, form.submit("ddSearchBy", ddSearchBy=_ISSUED))
        form = SearchForm(html)
        if form.values[f"{_PREFIX}ddSearchBy"] != _ISSUED:
            raise RuntimeError("Arvada public permit search did not select the issue-date field")
        date_text = start.strftime("%m/%d/%Y")
        html = self._read(session, form.submit("btnSearch", ddSearchOper="AT LEAST", txtSearchString=date_text))
        form = SearchForm(html)
        if (form.values[f"{_PREFIX}ddSearchBy"] != _ISSUED
                or form.values[f"{_PREFIX}ddSearchOper"] != "AT LEAST"
                or form.values.get(f"{_PREFIX}txtSearchString") != date_text):
            raise RuntimeError("Arvada issue-date results did not match the submitted search window")
        count_match = _SEARCH_RESULT.search(html)
        if not count_match:
            raise RuntimeError("Arvada issue-date results did not report a record count")
        count = int(count_match[1].replace(",", ""))
        if count >= self.max_rows:
            raise RuntimeError(f"Arvada issue-date results reached the public {self.max_rows:,}-row cap")
        if not count:
            return []
        export = self._read(session, form.submit("btnExportToExcel"), expect_csv=True)
        reader = csv.DictReader(StringIO(export, newline=""), strict=True)
        if not _FIELDS <= set(reader.fieldnames or []):
            raise RuntimeError("Arvada public export is missing permit issue-date or scope fields")
        rows = list(reader)
        if len(rows) != count or any(None in row or None in row.values() for row in rows):
            raise RuntimeError("Arvada public export did not reconcile to its official search count")
        identifiers = [row["Permit Number"].strip().casefold() for row in rows]
        if "" in identifiers or len(set(identifiers)) != count:
            raise RuntimeError("Arvada public export has a missing or duplicate permit number")
        return rows

    def collect(self, session=None, today=None):
        if session is None:
            with new_session() as public_session:
                return self.collect(public_session, today)
        end = today or datetime.now(ZoneInfo("America/Denver")).date()
        start = end - timedelta(days=self.lookback_days - 1)
        rows = self._issued_rows(session, start)
        permits = []
        future = 0
        for row in rows:
            issued = datetime.strptime(row["Issued Date"].strip(), "%m/%d/%Y").date()
            if issued < start:
                raise RuntimeError("Arvada issue-date search returned a record before the requested window")
            if issued > end:
                future += 1
                continue
            labels = (row["Permit Type"].strip(), row["Permit Sub Type"].strip())
            status = row["Status"].strip()
            building = _SCOPE.get(labels)
            if building is None or status not in _STATUSES:
                continue
            building_use, units = building
            value = row["Job Value"].strip().replace("$", "").replace(",", "")
            permits.append(Permit(
                state="CO", jurisdiction=self.name, permit_number=row["Permit Number"].strip(),
                issued_date=issued.isoformat(), permit_type=labels[1], building_use=building_use,
                units=units, address=row["Address"].strip(), valuation=float(value) if value else None,
                contractor=row["Contractor Name"].strip() or None, status=status,
                source_name="City of Arvada eTRAKiT public permit search", source_url=self.source_url,
                raw={"source_permit_type": labels[0], "source_permit_subtype": labels[1],
                     "source_issued_validated": True, "subdivision_name": row["Subdivision"].strip() or None},
            ))
        note = (
            f"City of Arvada official issue dates from {start} through {end}. "
            f"{len(rows)} export records reconciled to the city's search count. "
            "Coverage includes detached new homes and new multifamily building permits with issued or finaled status."
        )
        if future:
            note += f" {future} source issue date(s) were after the collection date and excluded."
        return CollectionResult(
            self.name, sorted(permits, key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True),
            self.source_url, note,
        )
