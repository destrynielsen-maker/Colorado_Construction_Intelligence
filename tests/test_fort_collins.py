"""Date-evidence and retention controls for the Fort Collins detached-permit collector."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from colorado_permits.collectors.fort_collins import FortCollinsCollector
from colorado_permits.fort_collins_public import FULL_ISSUED, ISSUANCE_TASK, SFR, UnverifiedIssuance, workflow_task
from colorado_permits.pipeline import _success, run
from colorado_permits.storage import save_permits


TODAY = date(2026, 12, 6)
DETAIL = (
    'https://accela-aca.fcgov.com/CitizenAccess/Cap/CapDetail.aspx'
    '?Module=Building&TabName=Building&capID1=26COM&capID2=00000&capID3=00253&agencyCode=FTCOLLINS'
)
TASK_ID = '55488441-b209-4f72-8a48-e5826723570d'


def markup(events, task_state='Previously Active'):
    history = ''.join(
        f'<tr><td>Status set to <span>{status}</span> on <span>{day}</span></td></tr>'
        for status, day in events
    )
    return (
        f'<tr class="task"><td><img alt=\'{task_state}\'><a id="lnk_{TASK_ID}"></a>'
        f'</td><td>{ISSUANCE_TASK}</td></tr>'
        f'<tr id="{TASK_ID}"><td><table>{history}</table></td></tr>'
    )


def candidate(number):
    return {'PERMITNUM': number, 'PERMITTYPE': SFR, 'B1_APPL_STATUS': FULL_ISSUED,
            'WEB': DETAIL, 'ADDRESS': '100 EXAMPLE ST'}


class FortCollinsTests(unittest.TestCase):
    def test_issuance_requires_completed_full_task_and_one_unambiguous_ok_date(self):
        self.assertEqual(workflow_task(markup([('Hold','11/12/2026'),('OK','11/13/2026')]), FULL_ISSUED),
                         ('OK','2026-11-13'))
        self.assertEqual(workflow_task(markup([('Hold','12/4/2026')], task_state='active'), 'Ready to Issue'),
                         ('Hold','2026-12-04'))
        for events in (
            [('Hold','12/4/2026')],
            [('OK','11/13/2026'),('OK','11/14/2026')],
            [('OK','11/13/2026'),('Hold','11/14/2026')],
        ):
            with self.subTest(events=events), self.assertRaises(UnverifiedIssuance):
                workflow_task(markup(events), FULL_ISSUED)

    @patch('colorado_permits.collectors.fort_collins._candidates')
    @patch('colorado_permits.collectors.fort_collins.inspect_record')
    def test_confirmed_dates_reuse_identity_and_unresolved_dates_remain_partial(self, inspect, candidates):
        candidates.return_value = ('B26', [candidate('B2601234'),candidate('B2605678')])
        inspect.side_effect = [('OK','2026-11-13'),UnverifiedIssuance('Conflicting official dates')]
        collector = FortCollinsCollector()
        initial = collector.collect(today=TODAY)
        self.assertEqual([p.key for p in initial.permits],['CO|fort collins|b2601234'])
        self.assertTrue(initial.completeness_limited)
        inspect.reset_mock()
        inspect.side_effect = UnverifiedIssuance('Conflicting official dates')
        prior = {p.key:p for p in initial.permits}
        repeated = collector.collect(history=prior,today=TODAY)
        self.assertEqual(repeated.permits,initial.permits)
        self.assertEqual(inspect.call_count,1)
        status = _success(repeated,1,{'last_success_at':'2026-12-05T00:00:00+00:00'},'2026-12-06T00:00:00+00:00',TODAY,30)
        self.assertEqual((status['status'],status['technical_status'],status['last_success_at']),
                         ('degraded','partial','2026-12-05T00:00:00+00:00'))

    @patch('colorado_permits.collectors.fort_collins._candidates')
    @patch('colorado_permits.collectors.fort_collins.inspect_record')
    def test_source_failure_preserves_verified_records(self, inspect, candidates):
        candidates.return_value = ('B26',[candidate('B2601234')])
        inspect.return_value = ('OK','2026-11-13')
        collector = FortCollinsCollector()
        initial = collector.collect(today=TODAY)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            save_permits(root/'data'/'permits.json',initial.permits,'2026-12-06T00:00:00+00:00')
            candidates.side_effect = HTTPError('https://example.invalid',429,'Official source throttled',None,io.BytesIO())
            with patch('colorado_permits.pipeline.COLLECTORS',[collector]):
                run(root)
            status = json.loads((root/'public/data/sources.json').read_text())['sources'][0]
            retained = json.loads((root/'public/data/permits.json').read_text())['permits']
            self.assertEqual((status['status'],status['cached_records']),('degraded',1))
            self.assertEqual([(p['permit_number'],p['issued_date']) for p in retained],[('B2601234','2026-11-13')])


if __name__ == '__main__':
    unittest.main()
