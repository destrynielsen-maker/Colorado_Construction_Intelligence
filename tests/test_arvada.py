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


def result_form(day, count, operator="EQUALS"):
    return (form_html("Permit_Main.ISSUED", count)
            .replace("11/22/2026", f"12/{day:02}/2026")
            .replace("AT LEAST", operator)
            .replace("total record(s)", "total records" if " of " in str(count) else "total record(s)"))


def split_responses(recent_partial=False):
    early = permit_row("RES25-00938", "12/10/2026", "NEW SINGLE FAMILY", "NEW SF ATTACHED")
    late = permit_row("RES26-01315", "12/15/2026", "NEW SINGLE FAMILY", "NEW SF DETACHED")
    future = permit_row("RES26-01890", "07/24/2056", "NEW SINGLE FAMILY", "NEW SF DETACHED")
    responses = [form_html(), form_html("Permit_Main.ISSUED"), result_form(4, "4 of 5", "AT LEAST")]
    if recent_partial:
        responses.append(result_form(11, "3 of 4", "AT LEAST"))
    else:
        responses.extend([result_form(11, 2, "AT LEAST"), export([late, future])])
    for day in range(4, 18 if recent_partial else 11):
        if day == (12 if recent_partial else 9):
            responses.append(result_form(day, "1 of 2"))
        elif day == 10:
            responses.extend([result_form(day, 1), export([early])])
        elif day == 15:
            responses.extend([result_form(day, 1), export([late])])
        elif day == 17:
            responses.extend([result_form(day, 1, "AT LEAST"), export([future])])
        else:
            responses.append(result_form(day, 0))
    return responses


class ArvadaTests(unittest.TestCase):
    def test_official_issue_date_new_scope_and_future_exclusion(self):
        collector = ArvadaCollector()
        rows = [
            permit_row("RES26-01288", "11/24/2026", "NEW SINGLE FAMILY", "NEW SF DETACHED"),
            permit_row("COMM25-00065", "12/03/2026", "COMMERCIAL", "NEW MULTI-FAMILY", "FINALED"),
            permit_row("FP26-00089", "12/03/2026", "FLOODPL DEV", "NEW CONSTRUCTION"),
            permit_row("RES26-01500", "12/03/2026", "NEW SINGLE FAMILY", "NEW SF ATTACHED"),
            permit_row("RES26-01501", "12/03/2026", "NEW SINGLE FAMILY", "NEW SF ATTACHED", "APPROVED"),
            permit_row("RES26-01502", "12/03/2026", "NEW SINGLE FAMILY", "MASTER"),
            permit_row("RES26-01600", "07/24/2056", "NEW SINGLE FAMILY", "NEW SF DETACHED"),
        ]
        with patch.object(collector, "_read", side_effect=[
            form_html(), form_html("Permit_Main.ISSUED"), form_html("Permit_Main.ISSUED", len(rows)), export(rows),
        ]) as read:
            result = collector.collect(object(), date(2026, 12, 5))
        selected = {permit.permit_number: classify_permit(permit) for permit in result.permits}
        self.assertFalse(result.completeness_limited)
        self.assertEqual(set(selected), {"RES26-01288", "COMM25-00065", "RES26-01500"})
        attached = selected["RES26-01500"]
        self.assertEqual((attached.classification, attached.units), ("SINGLE_FAMILY", None))
        self.assertEqual(attached.source_url, collector.source_url + "?ActivityNo=RES26-01500")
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

    def test_withholds_partial_day_and_reconciles_all_counts_including_excluded_future_row(self):
        for recent_partial in (False, True):
            responses = split_responses(recent_partial)
            collector = ArvadaCollector()
            with self.subTest(recent_partial=recent_partial), patch.object(collector, "_read", side_effect=responses) as read:
                result = collector.collect(object(), date(2026, 12, 17))
                self.assertEqual(read.call_count, len(responses))
                self.assertTrue(result.completeness_limited)
                self.assertEqual([p.permit_number for p in result.permits], ["RES26-01315", "RES25-00938"])
                self.assertIn("4 of 5", result.note)
                self.assertIn("2026-12-12 (1 of 2)" if recent_partial else "2026-12-09 (1 of 2)", result.note)
                self.assertIn("across all types: 2026-12-15", result.note)
                self.assertIn("1 source issue date", result.note)

    def test_complete_split_recovers_all_rows_without_a_partial_flag(self):
        responses = split_responses()
        responses[2] = result_form(4, "2 of 3", "AT LEAST")
        responses[-3] = result_form(9, 0)
        collector = ArvadaCollector()
        with patch.object(collector, "_read", side_effect=responses):
            result = collector.collect(object(), date(2026, 12, 17))
        self.assertFalse(result.completeness_limited)
        self.assertIn("verified all 3 records", result.note)
        self.assertEqual(len(result.permits), 2)

    def test_stops_on_conflicts_wrong_days_missing_sites_or_duplicate_ids(self):
        cases = [
            (2, result_form(4, "4 of 6", "AT LEAST"), "did not reconcile"),
            (2, result_form(4, "4 of 5", "AT LEAST") + "Your search returned 4 total record(s).", "conflicting"),
            (3, result_form(11, 2, "EQUALS"), "did not match"),
            (4, split_responses()[4].replace("12/15", "12/10"), "crossed"),
            (5, form_html(challenge=True), "requires verification"),
            (5, result_form(4, None), "did not report"),
            (-1, split_responses()[-1].replace("12/10", "12/11"), "crossed"),
            (-1, split_responses()[-1].replace("RES25-00938", "RES26-01315"), "repeated"),
            (-1, split_responses()[-1].replace("100 TEST ROAD", ""), "jobsite"),
            (-1, split_responses()[-1].replace("RES25-00938", "COMM25-00938"), "building ID"),
        ]
        for index, replacement, error in cases:
            responses = split_responses()
            responses[index] = replacement
            collector = ArvadaCollector()
            with self.subTest(error=error), patch.object(collector, "_read", side_effect=responses):
                with self.assertRaisesRegex(RuntimeError, error):
                    collector.collect(object(), date(2026, 12, 17))
