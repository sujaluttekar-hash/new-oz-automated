/**
 * StayVista | Ozonetel CDR - on-time starter (needed for the 10:30 AM IST deadline)
 *
 * WHY THIS EXISTS
 * GitHub's own timer is "best effort": in this repo's history it started runs
 * 6 to 12 HOURS late, or not at all. That is why December data arrived in the
 * evening instead of before 10:30 AM. Google Apps Script timers are far more
 * dependable, so this script simply presses the "Run workflow" button on GitHub
 * at about 06:00 AM IST, and again at about 08:30 AM IST as a second chance.
 * The workflow is safe to run more than once a day (it never writes the same
 * call twice), so the second press does nothing harmful if the first one worked.
 *
 * ONE-TIME SETUP (about 10 minutes, needs a GitHub admin for step 1)
 * 1. GitHub -> Settings -> Developer settings -> Personal access tokens ->
 *    Fine-grained tokens -> Generate new token.
 *      - Repository access: Only select repositories -> new-oz-automated
 *      - Permissions -> Repository permissions -> Actions: Read and write
 *      - Expiration: pick the longest allowed and put the expiry date in your calendar.
 * 2. Go to script.google.com -> New project -> paste this whole file.
 * 3. Project Settings (gear icon) -> Script properties -> Add property:
 *      Name: GITHUB_TOKEN     Value: (the token from step 1)
 * 4. In the editor choose the function "installDailyTrigger" and press Run.
 *    Approve the permissions when asked. Do this ONCE only. (It creates two daily timers.)
 * 5. Choose "triggerCdrWorkflow" and press Run to test. Then open the repo's
 *    Actions tab: a new "Ozonetel CDR - T-1 Automation" run should appear within seconds.
 * 6. Left menu -> Triggers -> the clock icon row -> Failure notification settings ->
 *    "Notify me immediately", so an expired token never fails silently.
 *
 * Never paste the token into this file or share it in chat.
 */

const OWNER = 'sujaluttekar-hash';
const REPO = 'new-oz-automated';
const WORKFLOW_FILE = 'ozonetel-cdr-t1-automation.yml';
const BRANCH = 'main';
const TIMEZONE = 'Asia/Kolkata';
// Runs must start AFTER midnight IST (so 'yesterday' is a finished day) and well before the 10:30 AM deadline.
const TRIGGER_TIMES_IST = [{ hour: 6, minute: 0 }, { hour: 8, minute: 30 }];

/** Starts the GitHub workflow. This is what the daily trigger calls. */
function triggerCdrWorkflow() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) {
    throw new Error('Script property GITHUB_TOKEN is not set (Project Settings -> Script properties).');
  }
  const url = 'https://api.github.com/repos/' + OWNER + '/' + REPO +
      '/actions/workflows/' + WORKFLOW_FILE + '/dispatches';

  let lastError = '';
  for (let attempt = 1; attempt <= 3; attempt++) {
    const res = UrlFetchApp.fetch(url, {
      method: 'post',
      contentType: 'application/json',
      headers: {
        Authorization: 'Bearer ' + token,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
      },
      payload: JSON.stringify({ ref: BRANCH }),
      muteHttpExceptions: true,
    });
    const code = res.getResponseCode();
    if (code === 204) {
      console.log('GitHub accepted the request. Workflow started at ' +
          Utilities.formatDate(new Date(), TIMEZONE, 'dd-MMM-yyyy HH:mm:ss') + ' IST.');
      return;
    }
    lastError = 'HTTP ' + code + ': ' + res.getContentText().substring(0, 300);
    if (code === 401 || code === 403 || code === 404 || code === 422) break;  // retrying will not help
    Utilities.sleep(attempt * 5000);
  }
  // Throwing makes Apps Script send the failure email configured in step 6.
  throw new Error('Could not start the CDR workflow. ' + lastError +
      ' (401/403 usually means the token expired or lacks Actions: Read and write.)');
}

/** Run ONCE. Replaces any older copy of the daily timers, then creates fresh ones. */
function installDailyTrigger() {
  ScriptApp.getProjectTriggers()
      .filter(function (t) { return t.getHandlerFunction() === 'triggerCdrWorkflow'; })
      .forEach(function (t) { ScriptApp.deleteTrigger(t); });
  TRIGGER_TIMES_IST.forEach(function (slot) {
    ScriptApp.newTrigger('triggerCdrWorkflow')
        .timeBased()
        .inTimezone(TIMEZONE)
        .everyDays(1)
        .atHour(slot.hour)
        .nearMinute(slot.minute)   // Apps Script fires within ~15 minutes of this minute
        .create();
  });
  console.log('Daily timers installed: about 06:00 and 08:30 IST every day.');
}
