# Ozonetel CDR to Google Sheets: Handoff

**Owner:** StayVista Ops / Data  |  **Repo:** `sujaluttekar-hash/new-oz-automated`  |  **Current version:** v3.0 (2026-12-08)  |  **Business deadline:** data in the sheet before **10:30 AM IST**

Status key: 🟢 working / done  ·  🟡 needs attention or a decision  ·  🔴 broken or blocked

---

## 1. What this does, in plain words

Every morning a small robot on GitHub asks Ozonetel for **yesterday's** call records, keeps only the campaigns listed in `campaigns.txt`, and adds any calls the sheet does not already have to the **`ozontel dump`** tab of our Google Sheet. Each run also writes one line to the **`logs`** tab so anyone can see when it last ran and how many calls it added.

Nobody downloads anything by hand.

---

## 2. Version history

| Version | Date | What changed | Why |
|---|---|---|---|
| **v3.0** | 2026-12-08 | Slots moved to just after midnight IST (T-1 needs a finished day). `ozonetel-cdr-t1-automation.yml` stays the one scheduled workflow; `daily-t1-cdr.yml` is now a manual shortcut to it. Missed days heal themselves (look-back of 5 days). Today is never loaded. Google and Ozonetel calls retry on temporary failures. After every upload the sheet is read back (by date + Call ID) to prove the rows landed. DNS check retries and never aborts early. Optional on-time starter added (`scheduler/`). 37 offline tests added. | Data stopped arriving before 10:30 AM in December (see section 3). |
| pre-v3 | 2026-12-08 | Dedupe key changed from Call ID to **Call Date + Call ID**; schedule edited to 09:00/09:30/10:00 IST (commits `19862de`, `8ce7f70`, by the team). | Safer matching of calls. The schedule edit could not help: GitHub delays morning slots by 9 to 12 h. |
| pre-v3 | 2026-12-04 to 12-06 | Schedule cut from twice a day (`30 4,16`) to once (`30 4`), then three slots at 04:30/05:00/05:30 UTC. | Intended to simplify; it removed the slot that was accidentally delivering data overnight. |
| pre-v3 | 2026-11-12 | Dedicated "T-1 Automation" workflow, twice a day (10 AM and 10 PM IST). Uploader: 19-column layout, `logs` tab. Pull script v2.1: one row per call, campaign filter. | Replaced the manual CloudAgent CDR export. |
| pre-v3 | Oct to Nov 2026 | Earlier generations ("T-2 through today", 15-day refresh). | Superseded. |

Rows before v3.0 are reconstructed from the commit and Actions history. Add a row here every time the automation changes.

---

## 3. Audit findings (2026-12-08)

| # | Finding | Severity | Evidence | Fixed in v3.0 |
|---|---|---|---|---|
| 1 | **Why November worked and December did not.** In November the schedule had two slots (10 AM and 10 PM IST). GitHub starts slots 6 to 12 hours late, so the 10 PM slot landed around 4 to 6 AM IST, which loaded yesterday's data before the morning. The 10 AM slot landed in the evening and added 0 rows. On 4 Dec the 10 PM slot was removed, leaving only morning slots that GitHub delays into the evening. | 🔴 | Run history, 13 Nov to 8 Dec: November loads started 03:00 to 06:30 IST; December loads started 12:39 to 23:50 IST. Slots for 10:00/10:30/11:00 IST on 7 Dec started at 21:24/22:05/22:51 IST. | Yes (slots after midnight IST + on-time starter) |
| 2 | `daily-t1-cdr.yml`, which the brief named as the main workflow, **has no schedule**. All scheduled runs come from `ozonetel-cdr-t1-automation.yml`. GitHub also skips some slots entirely (nothing on 4 Dec). | 🔴 | Its last run was a manual one on 2 Dec. | Clarified: it is now an explicit manual shortcut |
| 3 | Two active workflows with separate "do not overlap" groups could write to the sheet at once and double-add rows. | 🟡 | Two files, different `concurrency` names. | Yes (one shared group) |
| 4 | A day with no run was never recovered unless someone noticed and ran it by hand (Ozonetel only keeps 15 days). | 🔴 | Manual rescue runs on 12-04 and 12-06. | Yes |
| 5 | The upload could say "success" without checking the rows were really in the sheet. | 🟡 | No read-back in v2.x. | Yes |
| 6 | Only some network errors were retried. A read timeout or a 502 from Ozonetel ended the run. | 🟡 | Code review of `fetch_day`. | Yes |
| 7 | If DNS lookup *and* the backup DNS failed, the job stopped before the pull's own retries could run. | 🟡 | Old inline DNS step. | Yes |
| 8 | README said "10:30 AM"; `campaigns.txt` says 57 campaigns, holds **58**; the brief said 48. | 🟡 | Counted: 58 unique lines. | README fixed; list left as is, **please confirm 58 is right** |
| 9 | Repo is **public**. GitHub switches off timers on public repos with no activity for 60 days. | 🟡 | `visibility: public`. | Documented (section 6) |
| 10 | Caller phone numbers are stored unmasked in the sheet (deliberate per the pull script). | 🟡 | `ozonetel_cdr_pull.py` header. | Not changed; keep sheet access restricted |

What was already fine (and the dedupe change on 8 Dec did not drop rows: the first run of each day always added every pulled row): Ozonetel login, the campaign filter, the date maths in India time, Google Sheets login, Call ID de-duplication. The last scheduled run before this audit pulled 160 calls for 06-Dec and correctly added 0 because they were already there.

---

## 4. How it works now

| Step | File | What it does |
|---|---|---|
| 1 | `.github/workflows/ozonetel-cdr-t1-automation.yml` | The scheduled workflow. Starts at the scheduled times, when someone presses **Run workflow**, or from the Apps Script. Only one run at a time. (`daily-t1-cdr.yml` = manual shortcut to this.) |
| 2 | `scripts/ensure_dns.py` | Checks it can find Ozonetel's server. Retries, then falls back to public DNS. |
| 3 | `plan_dates.py` | Works out which days to pull: yesterday, plus any of the 5 days before it that have **no rows** in the sheet. Never today. |
| 4 | `ozonetel_cdr_pull.py` | Pulls those days from Ozonetel (waits 31 s between days: Ozonetel allows 2 requests a minute). Retries on network problems. |
| 5 | `upload_to_google_sheets.py` | Adds only calls whose Call ID is new, writes a `logs` row, then **reads the sheet back** and fails the run if any pulled call is missing. |
| 6 | `common.py` | Shared date and retry helpers. |

Run times (IST): Apps Script at about **06:00** and **08:30** (on time, needs the starter installed); GitHub backup slots at **00:07, 02:37, 05:07, 07:37** (arrive whenever GitHub delivers them). Extra runs add 0 rows and are harmless.

**Catch-up switch:** the earlier README said "never pull anything but yesterday". v3.0 relaxes that to "yesterday, plus complete earlier days that are missing", because the strict rule is what turned each dropped run into a permanent gap. To go back to strict, run manually with `catchup_days = 0`, or change `'5'` to `'0'` in the workflow.

---

## 5. Required settings (GitHub: Settings, Secrets and variables, Actions)

| Name | Type | Purpose |
|---|---|---|
| `OZONETEL_API_KEY` | Secret | Ozonetel login |
| `OZONETEL_USER_NAME` | Secret | Ozonetel login |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Secret | Lets the robot edit the sheet |
| `GOOGLE_SHEET_ID` | Secret | Which spreadsheet |
| `OZONETEL_HOST` | Variable (optional) | Defaults to `in1-ccaas-api.ozonetel.com` |

The Google service account's email must have **Editor** access on the sheet.

---

## 6. Reliability: what to know

- **GitHub timers are not exact, and cannot meet a 10:30 AM deadline.** Slots arrive 6 to 12 hours late or not at all. v3.0 stops data going missing (backups plus self-healing), but only the Apps Script starter makes the data arrive **on time**. Treat it as required if the 10:30 AM deadline matters.
- `scheduler/trigger_github_workflow.gs` (Google Apps Script, step-by-step inside the file) needs one GitHub token, which expires, so put its expiry in a calendar.
- **60-day rule:** if nobody commits to the repo for 60 days, GitHub may pause timers on a public repo. If runs stop, open **Actions** and press **Enable workflow**. Making the repo private removes this rule.
- **Ozonetel keeps only 15 days.** A gap older than 14 days cannot be recovered from the API; it needs a manual CloudAgent export.

---

## 7. Daily health check (2 minutes, or nominate an owner)

- [ ] **Actions** tab: latest "Ozonetel CDR - T-1 Daily" run is green 🟢
- [ ] **`logs`** tab: a SUCCESS row today, "Total Data Rows" has grown
- [ ] **`ozontel dump`** tab: yesterday's date is present
- [ ] A green run that says *0 new rows* is normal on backup runs

## 8. If something breaks

| Symptom | Likely cause | What to do |
|---|---|---|
| 🔴 "Missing GitHub Actions secrets" | A secret was deleted or renamed | Re-add it (section 5) |
| 🔴 Ozonetel "API error 401" | API key changed or expired | Get a new key from Ozonetel, update `OZONETEL_API_KEY` |
| 🔴 "Could not reach Ozonetel host" after 6 attempts | Ozonetel outage or network problem | Re-run later; backups and catch-up recover it automatically |
| 🔴 "Upload verification FAILED" | Rows did not land in the sheet | Check the sheet is not full or locked, and the service account is Editor; re-run |
| 🔴 "headers cannot be safely mapped" | Someone edited the header row of `ozontel dump` | Restore the 19 headers listed in `README.md` |
| 🟡 "Sheet is missing complete day(s)... backfilling" | A past run did not happen | Nothing to do; it is fixing itself |
| 🟡 No run before 10:30 AM | GitHub delivered the slot late or skipped it (section 6) | Press **Run workflow**; install the Apps Script starter |
| 🟡 Run is green but a campaign has no rows | Campaign missing from `campaigns.txt` | Add it (exact name), commit |

---

## 9. Open items

- [ ] Merge branch `fix/reliable-daily-t1` (or apply `new-oz-automated-v3.0.patch`) to `main`
- [ ] Press **Run workflow** once with `catchup_days = 5` (also try the "T-1 Daily" shortcut once), then check the `logs` tab and the sheet
- [ ] Install the Apps Script starter (**needed for the 10:30 AM deadline**)
- [ ] Confirm the 58 campaigns in `campaigns.txt` are the right list
- [ ] Name an owner for the daily health check
- [ ] Old workflow "Ozonetel CDR - Daily T-1" (`main-oz.yml`) is switched off but still in the repo; delete it when comfortable
- [ ] `sem_ozontel` (separate repo, different campaigns) is **not** touched by any of this

---

## 10. Tests

`python -m unittest discover -s tests -v` runs 37 checks with no internet and no passwords: reruns never duplicate, today's data is refused, a write that silently fails is caught, temporary Google/Ozonetel errors are retried, and missed days are found. They test the logic against a stand-in Google Sheet. They do **not** replace one real run (section 9).
