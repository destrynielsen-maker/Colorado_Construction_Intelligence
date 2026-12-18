"""Official issued detached and attached homes and multifamily buildings in Arvada."""

from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from .etrakit import IssuedDateExport, _SEARCH_RESULT
from ..models import Permit


_SCOPE = {
    ("NEW SINGLE FAMILY", "NEW SF DETACHED"): ("New home", 1),
    ("NEW SINGLE FAMILY", "NEW SF ATTACHED"): ("Attached new home", None),
    ("COMMERCIAL", "NEW MULTI-FAMILY"): ("Multifamily", None),
}
_FIELDS = {
    "Permit Number", "Issued Date", "Permit Type", "Permit Sub Type", "Status",
    "Address", "Job Value", "Contractor Name", "Subdivision",
}
_STATUSES = {"ISSUED", "FINALED"}
_PARTIAL = re.compile(r"Your search returned\s+([0-9,]+)\s+of\s+([0-9,]+)\s+total records\.", re.I)


def _partial_count(html):
    # The same notice may be printed both in the alert and in the More Results script.
    counts = {(int(n.replace(",", "")), int(total.replace(",", "")))
              for n, total in _PARTIAL.findall(html)}
    if not counts:
        return None
    shown, total = next(iter(counts))
    if len(counts) != 1 or _SEARCH_RESULT.search(html) or not 0 <= shown < total:
        raise RuntimeError("Arvada reported conflicting result counts")
    return shown, total


def _issue_day(row):
    return datetime.strptime(row["Issued Date"].strip(), "%m/%d/%Y").date()


class ArvadaCollector(IssuedDateExport):
    name = "Arvada"
    freshness_days = 14
    lookback_days = 14
    source_url = "https://permits.arvada.org/eTRAKiT3/Search/permit.aspx"
    export_fields = _FIELDS
    permit_field = "Permit Number"

    def _reconciled_rows(self, session, start, end):
        form = self._issue_form(session)
        form, html = self._issue_search(session, form, start)
        partial = _partial_count(html)
        if not partial:
            return self._export_rows(session, form, html), "", False

        # Never export a truncated result. Try the recent week together to limit requests,
        # then search individual calendar days. A partial day contributes no rows.
        shown, total = partial
        if total >= self.max_rows:
            raise RuntimeError(f"Arvada reported {shown} of {total} records at the public search cap")
        rows, missing = [], []
        reported = 0
        recent = end - timedelta(days=6)
        form, html = self._issue_search(session, form, recent)
        recent_partial = _partial_count(html)
        recent_total = 0
        if recent_partial:
            stop = end + timedelta(days=1)
        else:
            rows = self._export_rows(session, form, html)
            if any(_issue_day(row) < recent for row in rows):
                raise RuntimeError("Arvada recent issue-date export crossed its requested window")
            reported = len(rows)
            stop = recent
        for offset in range((stop - start).days):
            day = start + timedelta(days=offset)
            # Preserve future-dated rows in the reconciliation denominator only.
            operator = "AT LEAST" if day == end else "EQUALS"
            form, html = self._issue_search(session, form, day, operator)
            truncated = _partial_count(html)
            if truncated:
                shown_day, total_day = truncated
                suffix = " onward" if day == end else ""
                missing.append(f"{day}{suffix} ({shown_day} of {total_day})")
            else:
                batch = self._export_rows(session, form, html)
                if any(_issue_day(row) < day or (day < end and _issue_day(row) != day) for row in batch):
                    raise RuntimeError(f"Arvada daily export crossed its requested window for {day}")
                rows.extend(batch)
                total_day = len(batch)
            reported += total_day
            if day >= recent:
                recent_total += total_day
        if recent_partial and recent_total != recent_partial[1]:
            raise RuntimeError("Arvada recent search totals changed during the daily recovery")
        if reported != total:
            raise RuntimeError(f"Arvada split totals {reported} did not reconcile to {total} official records")
        if len({row[self.permit_field].strip().casefold() for row in rows}) != len(rows):
            raise RuntimeError("Arvada repeated a permit across issue dates")
        if not rows:
            raise RuntimeError(f"Arvada could not recover any complete results from {shown} of {total} records")
        detail = f"Original search returned {shown} of {total}. Only reconciled exports were used."
        if missing:
            detail += " Partial coverage. Entire issue dates withheld: " + ", ".join(missing) + "."
        else:
            detail += f" Shorter windows verified all {total} records."
        return rows, detail, bool(missing)

    def collect(self, session=None, today=None):
        if session is None:
            with new_session() as public_session:
                return self.collect(public_session, today)
        end = today or datetime.now(ZoneInfo("America/Denver")).date()
        start = end - timedelta(days=self.lookback_days - 1)
        rows, recovery, limited = self._reconciled_rows(session, start, end)
        permits = []
        future = 0
        latest = None
        for row in rows:
            issued = _issue_day(row)
            if issued < start:
                raise RuntimeError("Arvada issue-date search returned a record before the requested window")
            if issued > end:
                future += 1
                continue
            latest = max(latest or issued, issued)
            labels = (row["Permit Type"].strip(), row["Permit Sub Type"].strip())
            status = row["Status"].strip()
            building = _SCOPE.get(labels)
            if building is None or status not in _STATUSES:
                continue
            building_use, units = building
            number = row["Permit Number"].strip()
            prefix = "RES" if labels[0] == "NEW SINGLE FAMILY" else "COMM"
            if not re.fullmatch(prefix + r"\d{2}-\d{5}", number) or not row["Address"].strip():
                raise RuntimeError("Arvada qualifying record is missing its official building ID or jobsite")
            value = row["Job Value"].strip().replace("$", "").replace(",", "")
            permits.append(Permit(
                state="CO", jurisdiction=self.name, permit_number=number,
                issued_date=issued.isoformat(), permit_type=labels[1], building_use=building_use,
                units=units, address=row["Address"].strip(), valuation=float(value) if value else None,
                contractor=row["Contractor Name"].strip() or None, status=status,
                source_name="City of Arvada eTRAKiT public permit search",
                source_url=f"{self.source_url}?ActivityNo={number}",
                raw={"source_permit_type": labels[0], "source_permit_subtype": labels[1],
                     "source_issued_validated": True, "subdivision_name": row["Subdivision"].strip() or None},
            ))
        note = (
            f"City of Arvada official issue dates from {start} through {end}. "
            f"{len(rows)} rows from complete exports. Latest in-window issue across all types: {latest or 'none'}. "
            "Includes new detached and attached homes and new multifamily buildings with issued or finaled status."
        )
        if recovery:
            note += " " + recovery
        if future:
            note += f" {future} source issue date(s) were after the collection date and excluded."
        return CollectionResult(
            self.name, sorted(permits, key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True),
            self.source_url, note, completeness_limited=limited,
        )
