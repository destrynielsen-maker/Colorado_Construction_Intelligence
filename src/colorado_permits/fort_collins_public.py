"""Read the City of Fort Collins’ public permit listing and issuance workflow."""

from datetime import datetime
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


LAYER = 'https://services1.arcgis.com/dLpFH5mwVvxSN4OE/arcgis/rest/services/Building_Permits/FeatureServer/0'
PORTAL = 'https://accela-aca.fcgov.com'
DETAIL_PATH = '/CitizenAccess/Cap/CapDetail.aspx'
WORKFLOW_PATH = DETAIL_PATH + '/GetProcessingData'
SFR = 'Residential New Single Family Detached'
FULL_ISSUED = 'Issued Full'
ISSUANCE_TASK = 'Full Permit Issuance'
SPAN_ID = 'ctl00_PlaceHolderMain_'
DETAIL_FIELDS = {
    SPAN_ID + 'lblPermitNumber': 'number',
    SPAN_ID + 'lblPermitType': 'type',
    SPAN_ID + 'lblRecordStatus': 'status',
}
LABEL = re.compile(r'>\s*Full Permit Issuance\s*</td>', re.IGNORECASE)
EXPANDER = re.compile(r"""\bid=["']lnk_([a-f0-9-]{36})["']""", re.IGNORECASE)
EVENT = re.compile(r'Status set to\s+(.+?)\s+on\s+(\d{1,2}/\d{1,2}/20\d{2}|TBD)\b')


class UnverifiedIssuance(ValueError):
    """The public details do not establish one affirmative issue date."""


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
        raise UnverifiedIssuance('Official response must contain one Full Permit Issuance task')
    start = markup.rfind('<tr ', 0, matches[0].start())
    if start == -1:
        raise UnverifiedIssuance('Official issuance task row is unavailable')
    heading = markup[start:matches[0].end()]
    expander = EXPANDER.search(heading)
    if not expander:
        raise UnverifiedIssuance('Official issuance task expander is unavailable')
    if status == FULL_ISSUED and "alt='Previously Active'" not in heading:
        raise UnverifiedIssuance('Official Full Permit Issuance task has no completed-state evidence')
    if status != FULL_ISSUED and "alt='active'" not in heading:
        raise UnverifiedIssuance('Expected ready-to-issue control is no longer in the active task')
    task = WorkflowTask(expander.group(1))
    task.feed(markup)
    if task.found != 1:
        raise UnverifiedIssuance('Official issuance task history identity is ambiguous')
    entries = EVENT.findall(' '.join(' '.join(task.text).split()))
    accepted = {(outcome, datetime.strptime(date, '%m/%d/%Y').date().isoformat())
                for outcome, date in entries if date != 'TBD'}
    if status == FULL_ISSUED:
        completed = {day for outcome, day in accepted if outcome == 'OK'}
        if len(completed) != 1:
            raise UnverifiedIssuance('Full Permit Issuance task did not expose a unique successful date')
        day = completed.pop()
        if any(outcome != 'OK' and event_day >= day for outcome, event_day in accepted):
            raise UnverifiedIssuance('Full Permit Issuance has a hold or conflicting status on or after the successful event')
        return 'OK', day
    if len(accepted) != 1:
        raise UnverifiedIssuance('Official control task did not expose one dated outcome')
    return accepted.pop()


def official_detail_url(reference):
    target = urlsplit(reference)
    return (target.scheme == 'https' and target.netloc == urlsplit(PORTAL).netloc and target.path == DETAIL_PATH
            and dict(parse_qsl(target.query)).get('agencyCode') == 'FTCOLLINS')


def inspect_record(attributes):
    reference = attributes['WEB']
    if not official_detail_url(reference):
        raise ValueError('Official GIS record points outside the expected public permit portal')
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    detail = DetailFields()
    detail.feed(public_get(opener, reference).decode('utf-8'))
    if detail.fields.get('number') != attributes['PERMITNUM']:
        raise ValueError('Official public permit record identity could not be confirmed')
    if detail.fields.get('type') != attributes['PERMITTYPE'] or detail.fields.get('status') != attributes['B1_APPL_STATUS']:
        raise UnverifiedIssuance('Public GIS type or status differs from the official permit record')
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
