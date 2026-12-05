from datetime import date
import csv
from io import StringIO
import unittest
from unittest.mock import patch
from html import escape

from colorado_permits.classify import classify_permit
from colorado_permits.collectors.arvada import ArvadaCollector


PREFIX = "ctl00$cplMain$"


def form_html(selected="Permit_Main.SITE_ADDR", count=None, challenge=False):
    count_message = f'<span role="alert">Your search returned {count} total record(s).</span>' if count is not None else ""
    challenge_message = '<div class="g-recaptcha"></div>' if challenge else ""
    return (
        '<form><input name="__VIEWSTATE" type="hidden" value="fixture">'
        f'<select name="{PREFIX}ddSearchBy"><option value="{escape(selected)}" selected>Field</option></select>'
        f'<select name="{PREFIX}ddSearchOper"><option value="AT LEAST" selected>At Least</option></select>'
        f'<input name="{PREFIX}txtSearchString" type="text" value="11/22/2026">'
        f'{count_message}{challenge_message}</form>'
    )


def permit_row(number, issued, permit_type, subtype, status="ISSUED"):
    return {
        "Permit Number": number, "Applied": "10/31/2026", "Approved": "11/19/2026",
        "Issued Date": issued, "Permit Type": permit_type, "Permit Sub Type": subtype,
        "Status": status, "Address": "100 TEST ROAD", "Job Value": "350000",
        "Contractor Name": "Test Contractor LLC", "Subdivision": "Test Subdivision",
    }


def export(rows):
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


class ArvadaTests(unittest.TestCase):
    def test_official_issue_date_new_scope_and_future_exclusion(self):
        collector = ArvadaCollector()
        rows = [
            permit_row("RES26-01288", "11/24/2026", "NEW SINGLE FAMILY", "NEW SF DETACHED"),
            permit_row("COMM25-00065", "12/03/2026", "COMMERCIAL", "NEW MULTI-FAMILY", "FINALED"),
            permit_row("FP26-00089", "12/03/2026", "FLOODPL DEV", "NEW CONSTRUCTION"),
            permit_row("RES26-01500", "12/03/2026", "NEW SINGLE FAMILY", "NEW SF ATTACHED"),
            permit_row("RES26-01600", "07/24/2056", "NEW SINGLE FAMILY", "NEW SF DETACHED"),
        ]
        with patch.object(collector, "_read", side_effect=[
            form_html(), form_html("Permit_Main.ISSUED"), form_html("Permit_Main.ISSUED", 5), export(rows),
        ]) as read:
            result = collector.collect(object(), date(2026, 12, 5))
        selected = {permit.permit_number: classify_permit(permit) for permit in result.permits}
        self.assertEqual(set(selected), {"RES26-01288", "COMM25-00065"})
        home, building = selected["RES26-01288"], selected["COMM25-00065"]
        self.assertEqual((home.key, home.issued_date, home.classification, home.units),
                         ("CO|arvada|res26-01288", "2026-11-24", "SINGLE_FAMILY", 1))
        self.assertEqual((building.issued_date, building.status, building.classification, building.units),
                         ("2026-12-03", "FINALED", "MULTIFAMILY", None))
        self.assertIn("after the collection date", result.note)
        self.assertEqual(read.call_args_list[1].args[1][f"{PREFIX}ddSearchBy"], "Permit_Main.ISSUED")
        self.assertEqual(read.call_args_list[2].args[1][f"{PREFIX}txtSearchString"], "11/22/2026")
        self.assertEqual(read.call_args_list[3].args[1]["__EVENTTARGET"], f"{PREFIX}btnExportToExcel")

    def test_stops_on_verification_or_export_truncation(self):
        collector = ArvadaCollector()
        today = date(2026, 12, 5)
        normal = form_html("Permit_Main.ISSUED")
        row = permit_row("RES26-01288", "11/24/2026", "NEW SINGLE FAMILY", "NEW SF DETACHED")
        for responses, error in (
            ([form_html(challenge=True)], "requires verification"),
            ([form_html(), normal, form_html("Permit_Main.ISSUED", "1,000")], "1,000-row cap"),
            ([form_html(), normal, form_html("Permit_Main.ISSUED", 2), export([row])], "did not reconcile"),
            ([form_html(), normal, form_html("Permit_Main.ISSUED", 2), export([row, row])], "duplicate permit"),
        ):
            with self.subTest(error=error), patch.object(collector, "_read", side_effect=responses) as read:
                with self.assertRaisesRegex(RuntimeError, error):
                    collector.collect(object(), today)
                self.assertEqual(read.call_count, len(responses))
