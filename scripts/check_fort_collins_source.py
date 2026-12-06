"""Read-only acceptance for the City of Fort Collins' public permit workflow."""

from datetime import datetime
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import json
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


LAYER = 'https://services1.arcgis.com/dLpFH5mwVvxSN4OE/arcgis/rest/services/Building_Permits/FeatureServer/0'
PORTAL = 'https://accela-aca.fcgov.com'
DETAIL_PATH = '/CitizenAccess/Cap/CapDetail.aspx'
WORKFLOW_PATH = DETAIL_PATH + '/GetProcessingData'
SFR = 'Residential New Single Family Detached'
FULL_ISSUED = 'Issued Full'
CONTROL = {
    'B2608651': (FULL_ISSUED, 'OK', '2026-11-13'),
    'B2608618': (FULL_ISSUED, 'OK', '2026-11-16'),
    'B2609069': ('Ready to Issue', 'Hold', '2026-12-04'),
}
SPAN_ID = 'ctl00_PlaceHolderMain_'
DETAIL_FIELDS = {
    SPAN_ID + 'lblPermitNumber': 'number',
    SPAN_ID + 'lblPermitType': 'type',
    SPAN_ID + 'lblRecordStatus': 'status',
}
LABEL = re.compile(r'>\s*Full Permit Issuance\s*</td>', re.IGNORECASE)
EXPANDER = re.compile(r"""\bid=["']lnk_([a-f0-9-]{36})["']""", re.IGNORECASE)
EVENT = re.compile(r'Status set to\s+(.+?)\s+on\s+(\d{1,2}/\d{1,2}/20\d{2}|TBD)\b')


class DetailFields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'span':
            self.current = DETAIL_FIELDS.get(dict(attrs).get('id'))
            if self.current:
                self.fields[self.current] = ''

    def handle_data(self, text):
        if self.current:
            self.fields[self.current] += text.strip()

    def handle_endtag(self, tag):
        if tag == 'span':
            self.current = None


class WorkflowTask(HTMLParser):
    def __init__(self, target):
        super().__init__()
        self.target = target
        self.depth = 0
        self.found = 0
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            if self.depth:
                self.depth += 1
            elif dict(attrs).get('id') == self.target:
                self.depth = 1
                self.found += 1

    def handle_endtag(self, tag):
        if tag == 'tr' and self.depth:
            self.depth -= 1

    def handle_data(self, text):
        if self.depth and text.strip():
            self.text.append(text)


def public_get(opener, url, limit=1_500_000):
    with opener.open(Request(url, headers={
        'User-Agent': 'ColoradoConstructionIntelligence/0.1 (+public-permit-research)',
        'Accept': 'application/json, text/html',
    }), timeout=25) as response:
        answer = response.read(limit + 1)
    if len(answer) > limit:
        raise ValueError('Official response exceeds accepted read size')
    return answer


def workflow_task(markup, status):
    matches = list(LABEL.finditer(markup))
    if len(matches) != 1:
        raise ValueError('Official response must contain one Full Permit Issuance task')
    start = markup.rfind('<tr ', 0, matches[0].start())
    if start == -1:
        raise ValueError('Official issuance task row is unavailable')
    heading = markup[start:matches[0].end()]
    expander = EXPANDER.search(heading)
    if not expander:
        raise ValueError('Official issuance task expander is unavailable')
    if status == FULL_ISSUED and "alt='Previously Active'" not in heading:
        raise ValueError('Official Full Permit Issuance task has no completed-state evidence')
    if status != FULL_ISSUED and "alt='active'" not in heading:
        raise ValueError('Expected ready-to-issue control is no longer in the active task')
    task = WorkflowTask(expander.group(1))
    task.feed(markup)
    if task.found != 1:
        raise ValueError('Official issuance task history identity is ambiguous')
    entries = EVENT.findall(' '.join(' '.join(task.text).split()))
    accepted = {(outcome, datetime.strptime(date, '%m/%d/%Y').date().isoformat())
                for outcome, date in entries if date != 'TBD'}
    if len(accepted) != 1:
        raise ValueError('Official issuance task did not expose one dated control outcome')
    return accepted.pop()


def inspect_record(attributes):
    reference = attributes['WEB']
    target = urlsplit(reference)
    if target.scheme != 'https' or target.netloc != urlsplit(PORTAL).netloc or target.path != DETAIL_PATH:
        raise ValueError('Official GIS record points outside the expected public permit portal')
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    detail = DetailFields()
    detail.feed(public_get(opener, reference).decode('utf-8'))
    if detail.fields != {
        'number': attributes['PERMITNUM'], 'type': attributes['PERMITTYPE'], 'status': attributes['B1_APPL_STATUS'],
    }:
        raise ValueError('Public GIS and official permit record disagree')
    query = Request(PORTAL + WORKFLOW_PATH, data=json.dumps({
        'agencyCode': 'FTCOLLINS', 'moduleName': 'Building',
    }).encode('utf-8'), headers={
        'User-Agent': 'ColoradoConstructionIntelligence/0.1 (+public-permit-research)',
        'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json',
        'Origin': PORTAL, 'Referer': reference,
    })
    with opener.open(query, timeout=25) as response:
        body = response.read(1_500_001)
    if len(body) > 1_500_000:
        raise ValueError('Official workflow response exceeds accepted read size')
    markup = json.loads(body)['d']
    return workflow_task(markup, detail.fields['status'])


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
