"""City of Westminster new attached homes from its public issued-date export."""

from datetime import datetime, timedelta
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..models import Permit
from .base import CollectionResult, new_session
from .etrakit import IssuedDateExport


PERMIT_PAGE = "https://develop.cityofwestminster.us/eTRAKiT/Search/Permit.aspx"
ATTACHED_HOME = ("RESIDENTIAL NEW", "SINGLE FAMILY ATTACHED")
PERMIT_NUMBER = re.compile(r"BLDG\d{2}-\d{4,}")


class WestminsterCollector(IssuedDateExport):
    name = "Westminster"
    source_url = "https://develop.cityofwestminster.us/eTRAKiT/Search/permit.aspx"
    freshness_days = 14
    lookback_days = 14
    permit_field = "Permit #"
    export_fields = {permit_field, "Issued Date", "Permit Type", "Permit Sub Type", "Address"}

    def collect(self, session=None, today=None):
        if session is None:
            with new_session() as public_session:
                return self.collect(public_session, today)
        end = today or datetime.now(ZoneInfo("America/Denver")).date()
        start = end - timedelta(days=self.lookback_days - 1)
        rows = self._issued_rows(session, start)

        permits, future = [], 0
        for row in rows:
            issued = datetime.strptime(row["Issued Date"].strip(), "%m/%d/%Y").date()
            if issued < start:
                raise ValueError("Westminster issued export contains a row before the requested window")
            if issued > end:
                future += 1
                continue
            labels = (row["Permit Type"].strip(), row["Permit Sub Type"].strip())
            if labels != ATTACHED_HOME:
                continue
            number, address = row[self.permit_field].strip(), row["Address"].strip()
            if not PERMIT_NUMBER.fullmatch(number) or not address:
                raise ValueError("Westminster attached home is missing its official permit ID or jobsite")
            evidence = f"{PERMIT_PAGE}?{urlencode({'ActivityNo': number})}"
            permits.append(Permit(
                state="CO", jurisdiction=self.name, permit_number=number, issued_date=issued.isoformat(),
                permit_type="Single-family attached new home", building_use="Single Family", units=1,
                address=address, status="Issuance recorded", source_name="City of Westminster eTRAKiT",
                source_url=evidence, raw={"source_permit_type": labels[0], "source_permit_subtype": labels[1],
                                         "source_issued_validated": True},
            ))

        note = (
            f"City of Westminster issue dates searched from {start} through {end}. "
            f"{len(rows)} export records reconciled to the City's search count. "
            f"{len(permits)} explicit new single-family attached-home permits. "
            "The export supplies an official issue day. Check the linked permit for its current status. "
            "Other residential subtypes, commercial work, and trade permits fall outside this collection."
        )
        if future:
            note += f" {future} issue dates after collection were excluded."
        return CollectionResult(self.name, permits, self.source_url, note)
