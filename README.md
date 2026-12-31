# Ozonetel CDR to Google Sheets

Automates Ozonetel CDR retrieval and appends only the previous day's (T-1) CDRs to the configured Google Sheets tab.

## ⚠️ Currently broken (since 29 Dec 2026) — needs Ozonetel support, not more code changes

`fetchCDRDetails` on `in1-ccaas-api.ozonetel.com` (the host in `OZONETEL_HOST`/`config.ini`) returns a route-level
**HTTP 404** from Ozonetel's own load balancer on every request — confirmed across all 3 backend IPs, multiple
HTTP clients, and both API-key and bearer-token auth. That means the route no longer exists on this host; it is
not a transient network/DNS issue and more retries will not fix it.

The likely replacement host, `api.ccaas.ozonetel.com`, **does** serve this route, but returns:

```json
{"status":"false","message":"userName or apiKey is Invalid"}
```

i.e. the current `OZONETEL_API_KEY`/`OZONETEL_USER_NAME` secrets are not valid credentials for that host — this
is Ozonetel's own explicit error, not a header-format guess. **Next step: ask Ozonetel support (a) whether
`fetchCDRDetails` moved from `in1-ccaas-api.ozonetel.com` to `api.ccaas.ozonetel.com`, and (b) for a valid
API key/username for whichever host is correct.**

The daily cron schedule in `daily-t1-cdr.yml` is **disabled** (workflow_dispatch only) until this is resolved, so
it stops burning ~2 hours of Actions time failing the same way every day. Re-enable it per the instructions at
the top of that file once Ozonetel confirms the fix. The "ozontel dump" sheet has a data gap starting 29 Dec 2026
that will need a manual backfill (`ozonetel_cdr_pull.py --from/--to`) once access is restored — Call ID dedup
means replays are safe.

## Automation
- Scheduled daily at **10:30 AM Asia/Kolkata** (05:00 UTC).
- Each scheduled run pulls **yesterday only**; it must not pull T-2, today, or a multi-day range.
- Output worksheet: `ozontel dump`.
- Exact output columns, in order: `Call ID, Call Type, Campaign, Caller No, Caller_E164, Skill, Call Date, Start Time, Time to Answer, End Time, Talk Time, Duration, Agent, Disposition, Status, Comments, Agent ID, DID, Dial Count`.
- Call ID is the primary deduplication key. If a record has no Call ID, the uploader falls back to stable call fields.
- A `logs` worksheet records successful uploads.
- The uploader recognizes the previous 18-column layout and the old 19-column layout with Call ID at the end. It migrates the header/order while retaining existing cell values.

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
1. Install dependencies: `pip install gspread google-auth`
2. Enter Ozonetel credentials privately in `config.ini`.
3. Run `python ozonetel_cdr_pull.py --date DD-MM-YYYY` for a specific day.

Do not commit API credentials, service-account JSON, logs, or exported call data.
