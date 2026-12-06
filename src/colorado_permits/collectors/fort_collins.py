"""Full issue dates for detached new homes in Fort Collins' current public permit list."""

from datetime import date, datetime
import json
from urllib.parse import urlencode
from urllib.request import build_opener
from zoneinfo import ZoneInfo

from ..fort_collins_public import (
    FULL_ISSUED, ISSUANCE_TASK, LAYER, SFR, UnverifiedIssuance, inspect_record, official_detail_url, public_get,
)
from ..models import Permit
from .base import CollectionResult


SOURCE = 'City of Fort Collins Public Permit Workflow'


def _query(opener, **parameters):
    parameters.update(f='json', returnGeometry='false')
    return json.loads(public_get(opener, LAYER + '/query?' + urlencode(parameters)))


def _candidates(opener, year):
    series = f'B{year % 100:02d}'
    where = f"B1_APPL_STATUS='{FULL_ISSUED}' AND PERMITTYPE='{SFR}' AND PERMITNUM LIKE '{series}%'"
    result = _query(opener, where=where, returnIdsOnly='true')
    ids = result.get('objectIds')
    count = _query(opener, where=where, returnCountOnly='true')['count']
    if not isinstance(ids, list) or len(ids) != count or len(set(ids)) != count:
        raise ValueError('Fort Collins official candidate IDs did not reconcile to the reported count')
    rows = []
    for offset in range(0, count, 100):
        batch = ids[offset:offset + 100]
        payload = _query(
            opener, objectIds=','.join(map(str, batch)),
            outFields='OBJECTID,PERMITNUM,PERMITTYPE,B1_APPL_STATUS,WEB,ADDRESS',
        )
        recorded = [item['attributes'] for item in payload['features']]
        if (payload.get('exceededTransferLimit') or len(recorded) != len(batch)
                or {row['OBJECTID'] for row in recorded} != set(batch)):
            raise ValueError('Fort Collins official candidate page did not reconcile to its ID set')
        rows.extend(recorded)
    numbers = {row['PERMITNUM'] for row in rows}
    if len(numbers) != count or any(
        not row['PERMITNUM'].startswith(series) or row['PERMITTYPE'] != SFR
        or row['B1_APPL_STATUS'] != FULL_ISSUED or not official_detail_url(row['WEB'])
        for row in rows
    ):
        raise ValueError('Fort Collins returned duplicate, foreign or out-of-scope permit candidates')
    return series, rows


def _verified_permit(permit, row):
    return (
        permit is not None and permit.source_name == SOURCE and permit.source_url == row['WEB']
        and permit.address == (row.get('ADDRESS') or '')
        and (permit.raw or {}).get('official_issuance_task') == ISSUANCE_TASK
        and (permit.raw or {}).get('official_issuance_outcome') == 'OK'
    )


class FortCollinsCollector:
    name = 'Fort Collins'
    freshness_days = 30
    source_url = LAYER

    def collect(self, session=None, *, history=None, today=None):
        today = today or datetime.now(ZoneInfo('America/Denver')).date()
        history = history or {}
        series, candidates = _candidates(build_opener(), today.year)
        permits = []
        reused = 0
        unresolved = 0
        for row in sorted(candidates, key=lambda item: item['PERMITNUM']):
            number = row['PERMITNUM']
            previous = history.get(f'CO|fort collins|{number.lower()}')
            if _verified_permit(previous, row):
                permits.append(previous)
                reused += 1
                continue
            try:
                outcome, issued = inspect_record(row)
            except UnverifiedIssuance:
                unresolved += 1
                continue
            if outcome != 'OK' or date.fromisoformat(issued) > today:
                unresolved += 1
                continue
            permits.append(Permit(
                state='CO', jurisdiction=self.name, permit_number=number, issued_date=issued,
                permit_type=SFR, building_use='Single Family Detached',
                address=row.get('ADDRESS') or '', status='Issued', source_name=SOURCE,
                source_url=row['WEB'],
                raw={'official_issuance_task': ISSUANCE_TASK, 'official_issuance_outcome': outcome},
            ))
        if unresolved and not permits:
            raise ValueError('Fort Collins candidates exposed no verified full issuance dates')
        note = (
            f'Current public GIS, {series} permit-number series, detached new homes with full issuance. '
            f'{len(candidates)} candidate IDs, {len(permits)} verified official workflow dates, '
            f'{reused} reused from unchanged published identities, {unresolved} unresolved and excluded from this refresh. '
            'Scope covers current indexed records in this series.'
        )
        return CollectionResult(self.name, permits, self.source_url, note, completeness_limited=bool(unresolved))
