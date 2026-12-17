"""Public issued-date search and reconciled CSV export for eTRAKiT."""

import csv
from html.parser import HTMLParser
from io import StringIO
import re


_PREFIX = "ctl00$cplMain$"
_ISSUED = "Permit_Main.ISSUED"
_SEARCH_RESULT = re.compile(r"Your search returned\s+([0-9,]+)\s+total record\(s\)\.", re.I)


class SearchForm(HTMLParser):
    def __init__(self, html, issuer):
        super().__init__(convert_charrefs=True)
        self.values = {}
        self.select_name = None
        self.challenge = False
        self.feed(html)
        self.close()
        if self.challenge:
            raise RuntimeError(f"{issuer} public permit search requires verification")
        if not {"__VIEWSTATE", f"{_PREFIX}ddSearchBy", f"{_PREFIX}ddSearchOper"} <= self.values.keys():
            raise RuntimeError(f"{issuer} public permit search form changed")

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


class IssuedDateExport:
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
                raise RuntimeError(f"{self.name} public permit request redirected outside its search form")
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
            expected = "text/csv" if expect_csv else "text/html"
            if mime != expected:
                raise RuntimeError(f"{self.name} returned {mime or 'an unknown content type'} instead of {expected}")
            payload = bytearray()
            for chunk in response.iter_content(chunk_size=16_384):
                payload.extend(chunk)
                if len(payload) > self.max_response_bytes:
                    raise RuntimeError(f"{self.name} public permit response exceeded its size limit")
        return payload.decode("utf-8-sig")

    def _issued_rows(self, session, start):
        form = self._issue_form(session)
        form, html = self._issue_search(session, form, start)
        return self._export_rows(session, form, html)

    def _issue_form(self, session):
        form = SearchForm(self._read(session), self.name)
        html = self._read(session, form.submit("ddSearchBy", ddSearchBy=_ISSUED))
        form = SearchForm(html, self.name)
        if form.values[f"{_PREFIX}ddSearchBy"] != _ISSUED:
            raise RuntimeError(f"{self.name} public permit search did not select the issue-date field")
        return form

    def _issue_search(self, session, form, start, operator="AT LEAST"):
        date_text = start.strftime("%m/%d/%Y")
        html = self._read(session, form.submit("btnSearch", ddSearchOper=operator, txtSearchString=date_text))
        form = SearchForm(html, self.name)
        if (form.values[f"{_PREFIX}ddSearchBy"] != _ISSUED
                or form.values[f"{_PREFIX}ddSearchOper"] != operator
                or form.values.get(f"{_PREFIX}txtSearchString") != date_text):
            raise RuntimeError(f"{self.name} issue-date results did not match the submitted search window")
        return form, html

    def _export_rows(self, session, form, html):
        count_match = _SEARCH_RESULT.search(html)
        if not count_match:
            raise RuntimeError(f"{self.name} issue-date results did not report a record count")
        count = int(count_match[1].replace(",", ""))
        if count >= self.max_rows:
            raise RuntimeError(f"{self.name} issue-date results reached the public {self.max_rows:,}-row cap")
        if not count:
            return []
        export = self._read(session, form.submit("btnExportToExcel"), expect_csv=True)
        reader = csv.DictReader(StringIO(export, newline=""), strict=True)
        if not self.export_fields <= set(reader.fieldnames or []):
            raise RuntimeError(f"{self.name} public export is missing permit issue-date or scope fields")
        rows = list(reader)
        if len(rows) != count or any(None in row or None in row.values() for row in rows):
            raise RuntimeError(f"{self.name} public export did not reconcile to its official search count")
        identifiers = [row[self.permit_field].strip().casefold() for row in rows]
        if "" in identifiers or len(set(identifiers)) != count:
            raise RuntimeError(f"{self.name} public export has a missing or duplicate permit number")
        return rows
