# Ozonetel CDR to Google Sheets

Automates Ozonetel CDR retrieval and appends only the previous day's (T-1) CDRs to the configured Google Sheets tab.

## Automation
- Workflow: `.github/workflows/ozonetel-cdr-t1-automation.yml` ("Ozonetel CDR - T-1 Automation") is the only workflow that runs on a schedule. "Ozonetel CDR - T-1 Daily" (`daily-t1-cdr.yml`) is a manual shortcut that runs the same thing.
- **Deadline: data in the sheet before 10:30 AM IST.** GitHub's timer cannot guarantee that (it starts runs 6 to 12 hours late or skips them), so install `scheduler/trigger_github_workflow.gs`, which starts the workflow at about 06:00 and 08:30 IST. The GitHub slots (00:07, 02:37, 05:07, 07:37 IST) are extra backups.
- Every run pulls **yesterday (T-1, India time)**. If any of the 5 days before it has no rows in the sheet, those complete days are pulled too, so a missed run heals itself. Today is never loaded. Set `catchup_days` to `0` for strict T-1 only.
- Output worksheet: `ozontel dump`.
- Exact output columns, in order: `Call ID, Call Type, Campaign, Caller No, Caller_E164, Skill, Call Date, Start Time, Time to Answer, End Time, Talk Time, Duration, Agent, Disposition, Status, Comments, Agent ID, DID, Dial Count`.
- Call Date + Call ID is the deduplication key. If a record has no Call ID, the uploader falls back to stable call fields. Re-running is always safe.
- After each upload the sheet is read back; the run fails if any pulled call (date + Call ID) is missing.
- A `logs` worksheet records successful uploads.
- The uploader recognizes the previous 18-column layout and the old 19-column layout with Call ID at the end. It migrates the header/order while retaining existing cell values.
- See `HANDOFF.md` for the version history, runbook and troubleshooting table.

## Required GitHub Actions secrets
Configure these under **Settings → Secrets and variables → Actions**:
- `OZONETEL_API_KEY`
- `OZONETEL_USER_NAME`
- `GOOGLE_SERVICE_ACCOUNT_JSON`
- `GOOGLE_SHEET_ID`

Optional repository variable:
- `OZONETEL_HOST` (defaults to `in1-ccaas-api.ozonetel.com`)

The Google Sheets service account must have edit access to the target spreadsheet.

## Local use
1. Install dependencies: `pip install -r requirements.txt`
2. Enter Ozonetel credentials privately in `config.ini`.
3. Run `python ozonetel_cdr_pull.py --date DD-MM-YYYY` for a specific day.

Do not commit API credentials, service-account JSON, logs, or exported call data.

## Tests
`python -m unittest discover -s tests -v` (offline; no credentials needed).
