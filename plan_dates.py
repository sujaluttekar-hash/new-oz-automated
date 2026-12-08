"""Decide which COMPLETE past days to pull.

Always T-1 (yesterday, India time). In addition, if any of the previous
CATCHUP_DAYS days has no rows in the sheet (for example because GitHub never
delivered that day's scheduled run), the range starts at the oldest such day
so the gap heals itself. Today is never included - it is incomplete.

Set CATCHUP_DAYS=0 to restore strict "yesterday only" behaviour.

Writes CDR_FROM_DATE / CDR_TO_DATE (dd-mm-YYYY) to $GITHUB_OUTPUT.
If the sheet cannot be read, falls back to T-1 only and says so loudly.
"""
import json
import os
import sys
from datetime import timedelta

import gspread
from google.oauth2.service_account import Credentials

from common import (MAX_API_DAYS_BACK, catchup_days_from_env, parse_date,
                    today_ist, with_retry)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
DATE_HEADER = "call date"
FALLBACK_DATE_COLUMN = 7  # "Call Date" in the 19-column layout


def compute_window(today, present_dates, catchup_days):
    """Return (from_date, to_date). present_dates=None means 'unknown' -> T-1 only."""
    yesterday = today - timedelta(days=1)
    if present_dates is None or catchup_days <= 0:
        return yesterday, yesterday
    for offset in range(catchup_days, 0, -1):  # oldest first
        day = yesterday - timedelta(days=offset)
        if (today - day).days > MAX_API_DAYS_BACK:
            continue  # Ozonetel no longer has it
        if day not in present_dates:
            return day, yesterday
    return yesterday, yesterday


def read_present_dates(spreadsheet, worksheet_name):
    """Set of dates that already have at least one row in the data tab."""
    try:
        ws = with_retry(lambda: spreadsheet.worksheet(worksheet_name), "open worksheet")
    except gspread.WorksheetNotFound:
        return set()
    header = with_retry(lambda: ws.row_values(1), "read header")
    col = FALLBACK_DATE_COLUMN
    for i, name in enumerate(header, start=1):
        if " ".join(str(name).strip().lower().replace("_", " ").split()) == DATE_HEADER:
            col = i
            break
    values = with_retry(lambda: ws.col_values(col), "read Call Date column")
    return {d for d in (parse_date(v) for v in values[1:]) if d}


def main():
    today = today_ist()
    catchup = catchup_days_from_env(os.environ.get("CATCHUP_DAYS", ""))
    present = None
    try:
        info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        sheet_id = os.environ["GOOGLE_SHEET_ID"].strip()
        creds = Credentials.from_service_account_info(info, scopes=SCOPES)
        spreadsheet = with_retry(lambda: gspread.authorize(creds).open_by_key(sheet_id), "open spreadsheet")
        present = read_present_dates(spreadsheet, os.environ.get("GOOGLE_WORKSHEET_NAME", "ozontel dump"))
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::Could not read the sheet to look for missed days ({type(exc).__name__}: {exc}). "
              "Falling back to T-1 only.", flush=True)

    start, end = compute_window(today, present, catchup)
    print(f"Today (IST): {today:%d-%m-%Y}", flush=True)
    print(f"Catch-up lookback: {catchup} day(s)", flush=True)
    if start != end:
        gaps = [start + timedelta(days=i) for i in range((end - start).days)]
        print(f"::warning::Sheet is missing complete day(s) before T-1; backfilling from {start:%d-%m-%Y}.", flush=True)
        print("Days to pull: " + ", ".join(f"{d:%d-%m-%Y}" for d in gaps + [end]), flush=True)
    else:
        print(f"Days to pull: {end:%d-%m-%Y} (T-1 only)", flush=True)

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"CDR_FROM_DATE={start:%d-%m-%Y}\nCDR_TO_DATE={end:%d-%m-%Y}\n")
    else:
        print(f"CDR_FROM_DATE={start:%d-%m-%Y}\nCDR_TO_DATE={end:%d-%m-%Y}")


if __name__ == "__main__":
    sys.exit(main())
