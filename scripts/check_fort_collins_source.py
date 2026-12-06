"""Read-only acceptance for the City of Fort Collins’ public permit workflow."""

import json
from urllib.parse import urlencode
from urllib.request import build_opener
from colorado_permits.fort_collins_public import FULL_ISSUED, LAYER, SFR, inspect_record, public_get


CONTROL = {
    'B2608651': (FULL_ISSUED, 'OK', '2026-11-13'),
    'B2608618': (FULL_ISSUED, 'OK', '2026-11-16'),
    'B2609069': ('Ready to Issue', 'Hold', '2026-12-04'),
}

def main():
    opener = build_opener()
    metadata = json.loads(public_get(opener, LAYER + '?f=json'))
    if metadata['name'] != 'Current Building Permits' or not metadata['supportsAdvancedQueries']:
        raise ValueError('Official Fort Collins GIS service changed')
    params = urlencode({
        'where': 'PERMITNUM IN (' + ','.join("'" + number + "'" for number in CONTROL) + ')',
        'outFields': 'PERMITNUM,PERMITTYPE,B1_APPL_STATUS,WEB',
        'returnGeometry': 'false', 'f': 'json',
    })
    payload = json.loads(public_get(opener, LAYER + '/query?' + params))
    records = [row['attributes'] for row in payload['features']]
    if len(records) != len(CONTROL) or {record['PERMITNUM'] for record in records} != CONTROL.keys():
        raise ValueError('Official current candidate set did not return the pinned controls exactly')
    for record in sorted(records, key=lambda item: item['PERMITNUM']):
        number = record['PERMITNUM']
        status, outcome, day = CONTROL[number]
        if record['PERMITTYPE'] != SFR or record['B1_APPL_STATUS'] != status:
            raise ValueError('Official candidate permit type or current status changed for ' + number)
        evidence = inspect_record(record)
        if evidence != (outcome, day):
            raise ValueError('Official permit date or workflow outcome changed for ' + number)
        print(number, 'issued' if status == FULL_ISSUED and outcome == 'OK' else 'excluded', outcome, day)


if __name__ == '__main__':
    main()
