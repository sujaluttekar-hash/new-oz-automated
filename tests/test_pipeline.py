"""Offline tests for the CDR automation. No network, no credentials.

Run:  python -m unittest discover -s tests -v
"""
import csv
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gspread  # noqa: E402
import requests  # noqa: E402

import common  # noqa: E402
import ozonetel_cdr_pull as pull  # noqa: E402
import plan_dates  # noqa: E402
import upload_to_google_sheets as up  # noqa: E402

TODAY = date(2026, 12, 8)          # pretend "today" in India
YESTERDAY = date(2026, 12, 7)


def api_error(status):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps({"error": {"code": status, "message": "boom", "status": "X"}}).encode()
    return gspread.exceptions.APIError(resp)


class FakeWorksheet:
    """Just enough of gspread.Worksheet; strips a leading ' like Sheets does for USER_ENTERED."""
    def __init__(self, rows=None, drop_appends=False, fail_appends=0):
        self.rows = [list(r) for r in (rows or [])]
        self.drop_appends = drop_appends
        self.fail_appends = fail_appends
        self.append_calls = 0

    def get_all_values(self): return [list(r) for r in self.rows]
    def row_values(self, n): return list(self.rows[n - 1]) if len(self.rows) >= n else []
    def col_values(self, n):
        out = [r[n - 1] if len(r) >= n else "" for r in self.rows]
        while out and out[-1] == "": out.pop()
        return out
    def clear(self): self.rows = []
    def update(self, range_name=None, values=None, value_input_option=None):
        self.rows = [list(r) for r in values]
    def append_rows(self, values, value_input_option=None, table_range=None):
        self.append_calls += 1
        if self.fail_appends:
            self.fail_appends -= 1
            raise api_error(503)
        if self.drop_appends: return
        for v in values:
            self.rows.append([c[1:] if isinstance(c, str) and c.startswith("'") else c for c in v])
    def append_row(self, row, value_input_option=None): self.rows.append(list(row))


class FakeSpreadsheet:
    def __init__(self, tabs): self.tabs = tabs
    def worksheet(self, title):
        if title not in self.tabs: raise gspread.WorksheetNotFound(title)
        return self.tabs[title]
    def add_worksheet(self, title, rows, cols):
        self.tabs[title] = FakeWorksheet(); return self.tabs[title]


def cdr_row(call_id, d=YESTERDAY, campaign="FB_and_Events_IB"):
    r = [""] * 19
    r[0] = "'" + call_id            # the pull script prefixes IDs with ' to force text
    r[1], r[2], r[3], r[4] = "IB", campaign, "'9000000001", "'9000000001"
    r[6], r[7] = d.strftime("%d-%m-%Y"), "10:00:00"
    r[12], r[16] = "Agent A", "'a1"
    return r


class UploaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmp.name) / "ozonetel_cdr.csv"
        self.addCleanup(self.tmp.cleanup)
        self.dump = FakeWorksheet([up.EXPECTED_HEADERS])
        self.sheet = FakeSpreadsheet({"ozontel dump": self.dump})
        self.env = {"GOOGLE_SERVICE_ACCOUNT_JSON": "{}", "GOOGLE_SHEET_ID": "sid",
                    "GOOGLE_WORKSHEET_NAME": "ozontel dump", "CATCHUP_DAYS": "5"}
        patches = [
            mock.patch.object(up, "CSV_PATH", self.csv_path),
            mock.patch.object(up, "today_ist", lambda: TODAY),
            mock.patch.object(up.Credentials, "from_service_account_info", lambda *a, **k: object()),
            mock.patch.object(up.gspread, "authorize", lambda c: mock.Mock(open_by_key=lambda k: self.sheet)),
            mock.patch.object(common.time, "sleep", lambda s: None),
            mock.patch.dict(os.environ, self.env, clear=False),
        ]
        for p in patches:
            p.start(); self.addCleanup(p.stop)

    def write_csv(self, rows):
        with self.csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f); w.writerow(up.EXPECTED_HEADERS); w.writerows(rows)

    def run_upload(self, frm=YESTERDAY, to=YESTERDAY):
        env = {"CDR_FROM_DATE": frm.strftime("%d-%m-%Y"), "CDR_TO_DATE": to.strftime("%d-%m-%Y")}
        with mock.patch.dict(os.environ, env), redirect_stdout(io.StringIO()) as out:
            up.main()
        return out.getvalue()

    def data_rows(self): return self.dump.rows[1:]

    def test_appends_new_rows_and_logs(self):
        self.write_csv([cdr_row("100"), cdr_row("101")])
        out = self.run_upload()
        self.assertEqual(len(self.data_rows()), 2)
        self.assertIn("Verified: all 2 pulled calls", out)
        self.assertEqual(self.sheet.tabs["logs"].rows[1][1], "SUCCESS")
        self.assertEqual(self.data_rows()[0][0], "100")        # apostrophe stripped by Sheets

    def test_rerun_is_idempotent_no_duplicates(self):
        self.write_csv([cdr_row("100"), cdr_row("101")])
        self.run_upload(); self.run_upload(); self.run_upload()
        ids = [r[0] for r in self.data_rows()]
        self.assertEqual(sorted(ids), ["100", "101"])

    def test_only_new_ids_are_appended_on_partial_overlap(self):
        self.write_csv([cdr_row("100")]); self.run_upload()
        self.write_csv([cdr_row("100"), cdr_row("102")]); self.run_upload()
        self.assertEqual(sorted(r[0] for r in self.data_rows()), ["100", "102"])

    def test_same_call_id_on_two_different_dates_is_kept_for_both(self):
        # Dedupe identity is Call Date + Call ID (change made 2026-12-08), not Call ID alone.
        d2 = date(2026, 12, 6)
        self.write_csv([cdr_row("100", d2)]); self.run_upload(frm=d2, to=YESTERDAY)
        self.write_csv([cdr_row("100", YESTERDAY)]); out = self.run_upload()
        self.assertEqual(len(self.data_rows()), 2)
        self.assertIn("1 new rows appended", out)

    def test_verification_is_per_date_not_just_per_id(self):
        # An ID that exists on ANOTHER date must not make a dropped write look verified.
        d2 = date(2026, 12, 6)
        self.write_csv([cdr_row("100", d2)]); self.run_upload(frm=d2, to=YESTERDAY)
        self.dump.drop_appends = True
        self.write_csv([cdr_row("100", YESTERDAY)])
        with self.assertRaises(SystemExit) as cm: self.run_upload()
        self.assertIn("verification FAILED", str(cm.exception))

    def test_catchup_range_with_older_missed_day(self):
        d3 = date(2026, 12, 4)
        self.write_csv([cdr_row("1", d3), cdr_row("2", YESTERDAY)])
        self.run_upload(frm=d3, to=YESTERDAY)
        self.assertEqual(len(self.data_rows()), 2)

    def test_refuses_today_rows(self):
        self.write_csv([cdr_row("1", TODAY)])
        with self.assertRaises(SystemExit) as cm: self.run_upload(frm=TODAY, to=TODAY)
        self.assertIn("allowed range", str(cm.exception))
        self.assertEqual(len(self.data_rows()), 0)

    def test_refuses_today_row_hidden_in_valid_range(self):
        self.write_csv([cdr_row("1", YESTERDAY), cdr_row("2", TODAY)])
        with self.assertRaises(SystemExit) as cm: self.run_upload()
        self.assertIn("outside", str(cm.exception))
        self.assertEqual(len(self.data_rows()), 0)

    def test_refuses_range_older_than_lookback(self):
        old = date(2026, 11, 20)
        self.write_csv([cdr_row("1", old)])
        with self.assertRaises(SystemExit): self.run_upload(frm=old, to=YESTERDAY)

    def test_strict_mode_catchup_zero(self):
        self.write_csv([cdr_row("1", date(2026, 12, 6)), cdr_row("2", YESTERDAY)])
        with mock.patch.dict(os.environ, {"CATCHUP_DAYS": "0"}):
            with self.assertRaises(SystemExit): self.run_upload(frm=date(2026, 12, 6), to=YESTERDAY)

    def test_empty_csv_fails_loudly_and_leaves_sheet_alone(self):
        self.write_csv([])
        with self.assertRaises(SystemExit): self.run_upload()
        self.assertEqual(len(self.data_rows()), 0)

    def test_silently_dropped_write_is_caught_by_verification(self):
        self.dump.drop_appends = True
        self.write_csv([cdr_row("100")])
        with self.assertRaises(SystemExit) as cm: self.run_upload()
        self.assertIn("verification FAILED", str(cm.exception))

    def test_verification_also_covers_already_present_rows(self):
        # rows exist, so 0 are appended; verification must still pass (and not crash)
        self.write_csv([cdr_row("100")]); self.run_upload()
        out = self.run_upload()
        self.assertIn("0 new rows appended", out)
        self.assertIn("Verified: all 1 pulled calls", out)

    def test_transient_503_on_append_is_retried_once_then_succeeds(self):
        self.dump.fail_appends = 1
        self.write_csv([cdr_row("100")])
        out = self.run_upload()
        self.assertEqual(self.dump.append_calls, 2)
        self.assertEqual(len(self.data_rows()), 1)
        self.assertIn("retry 1/5", out)

    def test_non_transient_error_is_not_retried(self):
        self.dump.fail_appends = 1
        orig = self.dump.append_rows
        def forbidden(*a, **k): self.dump.append_calls += 1; raise api_error(403)
        self.dump.append_rows = forbidden
        self.write_csv([cdr_row("100")])
        with self.assertRaises(gspread.exceptions.APIError): self.run_upload()
        self.assertEqual(self.dump.append_calls, 1)

    def test_old_18_column_layout_without_call_id_is_migrated_not_broken(self):
        legacy_headers = up.EXPECTED_HEADERS[1:]
        legacy_row = cdr_row("999")[1:]
        legacy_row[5] = "01-12-2026"          # Call Date is now at index 5
        self.dump.rows = [legacy_headers, [c.lstrip("'") for c in legacy_row]]
        self.write_csv([cdr_row("100")])
        self.run_upload()
        self.assertEqual(self.dump.rows[0], up.EXPECTED_HEADERS)
        self.assertEqual(len(self.data_rows()), 2)      # legacy row kept + 1 new


class PlannerTests(unittest.TestCase):
    def days(self, *offsets):
        from datetime import timedelta
        return {YESTERDAY - timedelta(days=o) for o in offsets}

    def test_no_gap_means_t1_only(self):
        self.assertEqual(plan_dates.compute_window(TODAY, self.days(0, 1, 2, 3, 4, 5), 5), (YESTERDAY, YESTERDAY))

    def test_gap_three_days_back_pulls_from_gap_to_t1(self):
        present = self.days(0, 1, 2, 4, 5)              # T-4 (offset 3) missing
        self.assertEqual(plan_dates.compute_window(TODAY, present, 5), (date(2026, 12, 4), YESTERDAY))

    def test_t1_itself_missing_is_still_just_t1(self):
        self.assertEqual(plan_dates.compute_window(TODAY, self.days(1, 2, 3, 4, 5), 5), (YESTERDAY, YESTERDAY))

    def test_picks_oldest_gap(self):
        present = self.days(0, 1, 2, 3, 4)              # offset 5 missing
        self.assertEqual(plan_dates.compute_window(TODAY, present, 5)[0], date(2026, 12, 2))

    def test_unknown_sheet_state_falls_back_to_t1(self):
        self.assertEqual(plan_dates.compute_window(TODAY, None, 5), (YESTERDAY, YESTERDAY))

    def test_zero_lookback_is_strict_t1(self):
        self.assertEqual(plan_dates.compute_window(TODAY, set(), 0), (YESTERDAY, YESTERDAY))

    def test_never_asks_for_days_ozonetel_no_longer_has(self):
        start, _ = plan_dates.compute_window(TODAY, set(), 13)
        self.assertLessEqual((TODAY - start).days, common.MAX_API_DAYS_BACK)

    def test_end_is_never_today(self):
        for present in (set(), self.days(0, 1, 2)):
            self.assertLess(plan_dates.compute_window(TODAY, present, 5)[1], TODAY)

    def test_catchup_env_parsing(self):
        self.assertEqual(common.catchup_days_from_env(""), 5)
        self.assertEqual(common.catchup_days_from_env("abc"), 5)
        self.assertEqual(common.catchup_days_from_env("0"), 0)
        self.assertEqual(common.catchup_days_from_env("99"), 13)
        self.assertEqual(common.catchup_days_from_env("-3"), 0)

    def test_read_present_dates_uses_header_position(self):
        headers = ["x", "Call Date", "y"]
        ws = FakeWorksheet([headers, ["a", "07-12-2026", "b"], ["a", "05-12-2026", "b"], ["a", "", "b"]])
        got = plan_dates.read_present_dates(FakeSpreadsheet({"ozontel dump": ws}), "ozontel dump")
        self.assertEqual(got, {date(2026, 12, 7), date(2026, 12, 5)})

    def test_missing_tab_means_no_dates_present(self):
        self.assertEqual(plan_dates.read_present_dates(FakeSpreadsheet({}), "ozontel dump"), set())

    def test_main_falls_back_when_sheet_unreadable_and_writes_output(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "out.txt"
            env = {"GOOGLE_SERVICE_ACCOUNT_JSON": "not json", "GOOGLE_SHEET_ID": "x", "GITHUB_OUTPUT": str(out)}
            with mock.patch.dict(os.environ, env), mock.patch.object(plan_dates, "today_ist", lambda: TODAY), \
                    redirect_stdout(io.StringIO()) as log:
                plan_dates.main()
            txt = out.read_text()
            self.assertIn("CDR_FROM_DATE=07-12-2026", txt)
            self.assertIn("CDR_TO_DATE=07-12-2026", txt)
            self.assertIn("::warning::", log.getvalue())


class FakeResponse(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


class PullRetryTests(unittest.TestCase):
    DAY = pull.datetime(2026, 12, 7)

    def setUp(self):
        p = mock.patch.object(pull.time, "sleep", lambda s: None); p.start(); self.addCleanup(p.stop)
        p2 = mock.patch.object(pull, "step", lambda m: None); p2.start(); self.addCleanup(p2.stop)

    def ok(self, payload): return FakeResponse(json.dumps(payload).encode())

    def fetch(self, side_effects):
        with mock.patch.object(pull.urllib.request, "urlopen", side_effect=side_effects) as m:
            res = pull.fetch_day("h", "k", "u", self.DAY)
        return res, m.call_count

    def test_success_first_try(self):
        res, n = self.fetch([self.ok({"details": [{"CallID": "1"}]})])
        self.assertEqual((len(res), n), (1, 1))

    def test_dns_failure_then_success(self):
        err = urllib.error.URLError(OSError("Temporary failure in name resolution"))
        res, n = self.fetch([err, err, self.ok({"details": [{"CallID": "1"}]})])
        self.assertEqual((len(res), n), (1, 3))

    def test_read_timeout_is_retried(self):
        res, n = self.fetch([TimeoutError("timed out"), self.ok([{"CallID": "1"}])])
        self.assertEqual((len(res), n), (1, 2))

    def test_connection_reset_and_truncated_body_are_retried(self):
        res, n = self.fetch([ConnectionResetError(), http.client.IncompleteRead(b"x"),
                             FakeResponse(b"<html>gateway</html>"), self.ok([{"CallID": "1"}])])
        self.assertEqual((len(res), n), (1, 4))

    def test_http_503_is_retried(self):
        e = urllib.error.HTTPError("u", 503, "bad gateway", {}, io.BytesIO(b"x"))
        res, n = self.fetch([e, self.ok([{"CallID": "1"}])])
        self.assertEqual((len(res), n), (1, 2))

    def test_http_429_is_retried(self):
        e = urllib.error.HTTPError("u", 429, "slow down", {}, io.BytesIO(b"x"))
        res, n = self.fetch([e, self.ok([{"CallID": "1"}])])
        self.assertEqual(n, 2)

    def test_http_401_fails_immediately(self):
        e = urllib.error.HTTPError("u", 401, "nope", {}, io.BytesIO(b"bad key"))
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            self.fetch([e])

    def test_gives_up_after_six_attempts_and_fails_loudly(self):
        err = urllib.error.URLError(OSError("dns"))
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            with mock.patch.object(pull.urllib.request, "urlopen", side_effect=[err] * 6) as m:
                pull.fetch_day("h", "k", "u", self.DAY)
        self.assertEqual(m.call_count, 6)
        self.assertIn("[STOPPED]", out.getvalue())

    def test_merge_legs_one_row_per_call_id(self):
        recs = [{"CallID": "1", "CampaignName": "A", "CallDate": "2026-12-07", "StartTime": "10:00:00", "EndTime": "10:01:00"},
                {"CallID": "1", "CampaignName": "A", "CallDate": "2026-12-07", "StartTime": "10:01:00", "EndTime": "10:03:00"},
                {"CallID": "2", "CampaignName": "B", "CallDate": "2026-12-07", "StartTime": "11:00:00", "EndTime": "11:01:00"}]
        rows, total, kept = pull.build_rows(recs, {"A"})
        self.assertEqual((len(rows), total, kept), (1, 2, 1))
        self.assertEqual(rows[0][6], "07-12-2026")


if __name__ == "__main__":
    unittest.main()
