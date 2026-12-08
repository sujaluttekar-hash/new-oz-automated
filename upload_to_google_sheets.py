"""Append yesterday's Ozonetel CDR rows using the required 19-column schema."""
import csv
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import gspread
from google.oauth2.service_account import Credentials

from common import catchup_days_from_env, parse_date, today_ist, with_retry

CSV_PATH = Path(__file__).with_name("ozonetel_cdr.csv")
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
LOG_WORKSHEET_NAME = "logs"
EXPECTED_HEADERS = [
    "Call ID", "Call Type", "Campaign", "Caller No", "Caller_E164", "Skill",
    "Call Date", "Start Time", "Time to Answer", "End Time", "Talk Time",
    "Duration", "Agent", "Disposition", "Status", "Comments", "Agent ID",
    "DID", "Dial Count",
]
LOG_HEADERS = [
    "Run Time (IST)", "Status", "Refresh Start Date", "Refresh End Date",
    "Rows Added (New Dates)", "Rows Refreshed/Replaced", "Historical Rows Retained",
    "Total Data Rows After Refresh", "Columns Written", "Data Tab", "Trigger",
    "GitHub Run Number", "GitHub Run ID",
]


def get_or_create_worksheet(spreadsheet, title, rows=1000, cols=20):
    try:
        return spreadsheet.worksheet(title)
    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)


def main():
    if not CSV_PATH.exists():
        raise SystemExit("Upload stopped: ozonetel_cdr.csv was not created by the API pull.")

    with CSV_PATH.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows or rows[0] != EXPECTED_HEADERS:
        raise SystemExit(
            f"Upload stopped: CSV headers do not match the required {len(EXPECTED_HEADERS)} columns."
        )

    from_text = os.environ.get("CDR_FROM_DATE", "").strip()
    to_text = os.environ.get("CDR_TO_DATE", "").strip()
    start_date, end_date = parse_date(from_text), parse_date(to_text)
    if not start_date or not end_date or start_date > end_date:
        raise SystemExit("Upload stopped: CDR_FROM_DATE/CDR_TO_DATE are missing or invalid.")

    incoming = [row + [""] * (len(EXPECTED_HEADERS) - len(row)) for row in rows[1:] if any(c.strip() for c in row)]
    if not incoming:
        raise SystemExit("Upload stopped: CSV contains no data rows; existing sheet was left unchanged.")
    date_idx = EXPECTED_HEADERS.index("Call Date")
    invalid_dates = [r[date_idx] for r in incoming if not parse_date(r[date_idx])]
    if invalid_dates:
        raise SystemExit(f"Upload stopped: found an unparseable Call Date: {invalid_dates[0]!r}")

    # Date guard (India time): the range must end at T-1, may reach back at most
    # CATCHUP_DAYS earlier (to heal missed days), and can never include today,
    # because today's call log is still incomplete.
    yesterday = today_ist() - timedelta(days=1)
    catchup_days = catchup_days_from_env(os.environ.get("CATCHUP_DAYS", ""))
    earliest_allowed = yesterday - timedelta(days=catchup_days)
    if end_date != yesterday or start_date < earliest_allowed:
        raise SystemExit(
            f"Upload stopped: allowed range is {earliest_allowed:%d-%m-%Y} to {yesterday:%d-%m-%Y} "
            f"(must end at T-1); requested {start_date:%d-%m-%Y} to {end_date:%d-%m-%Y}."
        )
    incoming_dates = [parse_date(r[date_idx]) for r in incoming]
    out_of_range = [d for d in incoming_dates if not (start_date <= d <= end_date)]
    if out_of_range:
        raise SystemExit(
            f"Upload stopped: CSV contains Call Date {out_of_range[0]:%d-%m-%Y}, outside the "
            f"requested {start_date:%d-%m-%Y} to {end_date:%d-%m-%Y} (today and future dates are never allowed)."
        )

    credentials_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
    worksheet_name = os.environ.get("GOOGLE_WORKSHEET_NAME", "ozontel dump").strip()
    if not credentials_json or not sheet_id:
        raise SystemExit("Upload stopped: required Google Sheets secrets/configuration are missing.")
    try:
        service_account_info = json.loads(credentials_json)
    except json.JSONDecodeError:
        raise SystemExit("Upload stopped: GOOGLE_SERVICE_ACCOUNT_JSON must contain valid service-account JSON.")

    credentials = Credentials.from_service_account_info(service_account_info, scopes=SCOPES)
    spreadsheet = with_retry(lambda: gspread.authorize(credentials).open_by_key(sheet_id), "open spreadsheet")
    worksheet = with_retry(lambda: get_or_create_worksheet(
        spreadsheet, worksheet_name, rows=max(len(incoming) + 1000, 1000), cols=len(EXPECTED_HEADERS)
    ), "open data tab")

    old_values = with_retry(worksheet.get_all_values, "read existing rows")
    if old_values:
        old_headers = [str(h).strip() for h in old_values[0]]
        old_data = [r for r in old_values[1:] if any(str(cell).strip() for cell in r)]

        def normalize_header(value):
            return " ".join(str(value or "").strip().lower().replace("_", " ").split())

        expected_by_normalized = {normalize_header(h): i for i, h in enumerate(EXPECTED_HEADERS)}
        old_positions = {}
        for i, header in enumerate(old_headers):
            normalized = normalize_header(header)
            if normalized in expected_by_normalized and normalized not in old_positions:
                old_positions[normalized] = i

        required_legacy = {normalize_header(h) for h in EXPECTED_HEADERS[1:]}
        present = set(old_positions)
        # Support the new schema in any column order and older layouts that lacked
        # Call ID. Refuse unknown/missing fields rather than risking silent misalignment.
        if present == set(expected_by_normalized):
            pass
        elif required_legacy.issubset(present) and present.issubset(set(expected_by_normalized)):
            pass
        else:
            raise SystemExit(
                f"Upload stopped: existing '{worksheet_name}' headers cannot be safely mapped "
                "to the required 19-column schema; sheet was left unchanged."
            )

        old_rows = []
        for source_row in old_data:
            target_row = [""] * len(EXPECTED_HEADERS)
            for normalized, target_index in expected_by_normalized.items():
                source_index = old_positions.get(normalized)
                if source_index is not None and source_index < len(source_row):
                    target_row[target_index] = source_row[source_index]
            old_rows.append(target_row)

        # If header names/order differ or Call ID is absent, rewrite the tab in the
        # requested order while preserving all mapped cell values.
        if old_headers != EXPECTED_HEADERS:
            worksheet.clear()
            worksheet.update(range_name="A1", values=[EXPECTED_HEADERS] + old_rows, value_input_option="RAW")
    else:
        old_rows = []
        worksheet.update(range_name="A1", values=[EXPECTED_HEADERS], value_input_option="RAW")

    # Append-only: never clear, rewrite, sort, or replace existing sheet rows.
    # Deduplicate by call identity, not the entire row: call disposition/comments can
    # change between scheduled pulls, which otherwise makes the same call append twice.
    def clean_cell(value):
        value = str(value or "").strip()
        # Sheets strips the leading apostrophe used to force phone/ID values to text.
        return value[1:] if value.startswith("'") else value

    def phone_key(value):
        return "".join(ch for ch in clean_cell(value) if ch.isdigit())

    def call_key(row):
        row = [clean_cell(c) for c in (row + [""] * len(EXPECTED_HEADERS))[:len(EXPECTED_HEADERS)]]
        call_date = parse_date(row[date_idx])
        call_date_key = call_date.isoformat() if call_date else row[date_idx]
        call_id = clean_cell(row[0])
        if call_id:
            return ("CALL_ID", call_date_key, call_id)
        # Legacy records without Call ID: use stable fields, excluding mutable fields.
        phone = phone_key(row[4]) or phone_key(row[3])  # Caller_E164, fallback Caller No
        return (
            call_date_key,
            row[7].strip(),       # Start Time
            row[2].strip(),       # Campaign
            phone,
            row[12].strip(),      # Agent
            row[1].strip(),       # Call Type
            row[16].strip(),      # Agent ID
        )

    existing_call_keys = {call_key(r) for r in old_rows}
    new_rows = []
    seen_call_keys = set()
    for row in incoming:
        padded_row = (row + [""] * len(EXPECTED_HEADERS))[:len(EXPECTED_HEADERS)]
        key = call_key(padded_row)
        if key not in existing_call_keys and key not in seen_call_keys:
            new_rows.append(list(padded_row))
            seen_call_keys.add(key)

    if new_rows:
        # append_rows is a single API call, so a retry after a transient failure cannot
        # double-write unless the first attempt actually landed; the read-back below and
        # Call Date + Call ID de-duplication on the next run keep that case safe.
        with_retry(lambda: worksheet.append_rows(new_rows, value_input_option="USER_ENTERED", table_range="A1"),
                   "append rows")

    # Read back and prove every pulled call (Call Date + Call ID, the same identity the
    # de-duplication uses) is now in the sheet. A "success" that did not actually land
    # the rows must fail the run.
    def pair(call_id, call_date):
        parsed = parse_date(call_date)
        return (parsed.isoformat() if parsed else str(call_date).strip(), clean_cell(call_id))

    incoming_pairs = {pair(r[0], r[date_idx]) for r in incoming if clean_cell(r[0])}
    id_col = with_retry(lambda: worksheet.col_values(1), "verify write (Call ID)")
    date_col = with_retry(lambda: worksheet.col_values(date_idx + 1), "verify write (Call Date)")
    sheet_pairs = {pair(cid, date_col[i] if i < len(date_col) else "")
                   for i, cid in enumerate(id_col) if i > 0 and clean_cell(cid)}
    missing_pairs = incoming_pairs - sheet_pairs
    if missing_pairs:
        example_date, example_id = sorted(missing_pairs)[0]
        raise SystemExit(
            f"Upload verification FAILED: {len(missing_pairs)} of {len(incoming_pairs)} pulled calls "
            f"are not in '{worksheet_name}' after the write (e.g. Call ID {example_id} on {example_date})."
        )
    print(f"Verified: all {len(incoming_pairs)} pulled calls are present in '{worksheet_name}'.", flush=True)

    rows_added = len(new_rows)
    rows_refreshed = 0
    historical_rows_count = len(old_rows)
    total_rows = len(old_rows) + rows_added

    log_ws = with_retry(lambda: get_or_create_worksheet(
        spreadsheet, LOG_WORKSHEET_NAME, rows=1000, cols=len(LOG_HEADERS)), "open logs tab")
    current_headers = with_retry(lambda: log_ws.row_values(1), "read logs header")
    if current_headers != LOG_HEADERS:
        with_retry(lambda: log_ws.update(range_name="A1", values=[LOG_HEADERS], value_input_option="RAW"),
                   "write logs header")

    timestamp = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d-%b-%Y %I:%M:%S %p")
    log_row = [
        timestamp, "SUCCESS", start_date.strftime("%d-%m-%Y"), end_date.strftime("%d-%m-%Y"),
        rows_added, rows_refreshed, historical_rows_count, total_rows, len(EXPECTED_HEADERS),
        worksheet_name, os.environ.get("GITHUB_EVENT_NAME", "manual/local"),
        os.environ.get("GITHUB_RUN_NUMBER", ""), os.environ.get("GITHUB_RUN_ID", ""),
    ]
    with_retry(lambda: log_ws.append_row(log_row, value_input_option="USER_ENTERED"), "write log row")
    print(
        f"Append successful: {rows_added} new rows appended; no existing rows changed; "
        f"{total_rows} total data rows; {len(EXPECTED_HEADERS)} columns. "
        f"Date range {start_date:%d-%m-%Y} to {end_date:%d-%m-%Y}. Logged in '{LOG_WORKSHEET_NAME}'."
    )


if __name__ == "__main__":
    main()
