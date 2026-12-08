"""Official issued detached homes and multifamily buildings in the City of Arvada."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .base import CollectionResult, new_session
from .etrakit import IssuedDateExport
from ..models import Permit


_SCOPE = {
    ("NEW SINGLE FAMILY", "NEW SF DETACHED"): ("New home", 1),
    ("COMMERCIAL", "NEW MULTI-FAMILY"): ("Multifamily", None),
}
_FIELDS = {
    "Permit Number", "Issued Date", "Permit Type", "Permit Sub Type", "Status",
    "Address", "Job Value", "Contractor Name", "Subdivision",
}
_STATUSES = {"ISSUED", "FINALED"}


class ArvadaCollector(IssuedDateExport):
    name = "Arvada"
    freshness_days = 14
    lookback_days = 14
    source_url = "https://permits.arvada.org/eTRAKiT3/Search/permit.aspx"
    export_fields = _FIELDS
    permit_field = "Permit Number"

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
