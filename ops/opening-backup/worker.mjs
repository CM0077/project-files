// Cloudflare Cron-only fallback for the Project Workspace. No public HTTP handler.
function target(env) {
  const id = Number(env.SCAN_REPOSITORY_ID);
  const name = env.SCAN_REPOSITORY || "";
  const previous = env.SCAN_PREVIOUS_REPOSITORY || "";
  const valid = value => /^[a-zA-Z0-9-]+\/[a-zA-Z0-9_-]+$/.test(value);
  if (!Number.isSafeInteger(id) || id <= 0 || !valid(name) || (previous && !valid(previous)))
    throw new Error("Scanner repository is not configured");
  return {id,name,names:new Set(previous ? [name,previous] : [name])};
}
const REF = "main";
const CRON = "42 3 * * MON-FRI"; // 09:12 IST; primary at 08:49.
const UPSTOX_WORKFLOW = "/workflows/private-run.yml";
const UPSTOX_PRIMARY_TITLE = "Private process (intraday)";
const UPSTOX_BACKUP_TITLE = "Private process (intraday backup)";
const UPSTOX_NOT_OPENING = new Set([
  "Private process (delivery)",
  "Private process (close)",
  "Private process (intraday manual)",
]);
const offset = 330 * 60 * 1000;
const failed = new Set(["failure", "startup_failure", "timed_out", "cancelled", "action_required", "stale"]);

function session(date) {
  const local = new Date(+date + offset);
  return {
    day: local.toISOString().slice(0, 10),
    week: local.getUTCDay(),
    minute: local.getUTCHours() * 60 + local.getUTCMinutes(),
  };
}

async function request(fetcher, url, label, init = {}) {
  // Never follow a redirect while sending a credential.
  const res = await fetcher(url, { ...init, redirect: "manual", signal: AbortSignal.timeout(7500) });
  if (!res.ok) throw new Error(label + " returned HTTP " + res.status);
  return res;
}

export async function decideOwner(event, env, fetcher = fetch, clock = () => new Date()) {
  const cron = event.cron?.trim().toUpperCase();
  if (![CRON, "42 3 * * 2-6"].includes(cron)) return { result: "unexpected_trigger" };
  const workflow = UPSTOX_WORKFLOW;
  const scheduled = session(new Date(event.scheduledTime));
  const current = session(clock());
  const goodWindow = () => {
    const now = session(clock());
    return now.day === scheduled.day && now.minute >= 552 && now.minute < 560;
  };
  if (scheduled.week === 0 || scheduled.week === 6 || (scheduled.minute !== 552) || !goodWindow()) return { result: "outside_opening_window", day: current.day };

  const day = scheduled.day;
  if (!env.PROJECT_GITHUB_TOKEN) throw new Error("Missing PROJECT_GITHUB_TOKEN Worker secret");
  const {id: REPO_ID, names: REPO_NAMES} = target(env);
  const headers = { "User-Agent": "workspace-backup/1.0", Accept: "application/vnd.github+json", Authorization: "Bearer " + env.PROJECT_GITHUB_TOKEN };
  const repo = await (await request(fetcher, "https://api.github.com/repositories/" + REPO_ID, "Resolve scanner repository", { headers, cache: "no-store" })).json();
  if (repo.id !== REPO_ID || !REPO_NAMES.has(repo.full_name)) throw new Error("Unexpected scanner repository identity");
  const API = "https://api.github.com/repos/" + repo.full_name + "/actions";
  const HOLIDAYS = "https://api.github.com/repos/" + repo.full_name + "/contents/calendar_dates.json?ref=" + REF;
  if (!goodWindow()) return { result: "outside_opening_window", day };
  const holidays = await (await request(fetcher, HOLIDAYS, "NSE calendar", { headers: {...headers, Accept:"application/vnd.github.raw+json"}, cache: "no-store" })).json();
  if (!holidays || typeof holidays !== "object" || Array.isArray(holidays) ||
      !Object.keys(holidays).some(k => k.startsWith(day.slice(0, 4) + "-"))) return { result: "unverified_calendar", day };
  if (Object.hasOwn(holidays, day)) return { result: "market_holiday", day };
  const since = new Date(day + "T08:45:00+05:30").toISOString();
  const query = new URLSearchParams({ branch: REF, created: ">=" + since, per_page: "50" });
  const options = { headers, cache: "no-store" };
  if (!goodWindow()) return { result: "outside_opening_window", day };
  const listing = await (await request(fetcher, API + workflow + "/runs?" + query, "List workflow runs", options)).json();
  if (!Array.isArray(listing.workflow_runs) || !Number.isInteger(listing.total_count) ||
      listing.total_count !== listing.workflow_runs.length) throw new Error("Cannot verify the complete run list");

  for (const run of listing.workflow_runs) {
    if (run.head_branch !== REF || !["schedule", "workflow_dispatch"].includes(run.event) ||
        session(new Date(run.created_at)).day !== day) continue;
    {
      if (UPSTOX_NOT_OPENING.has(run.display_title)) continue;
      if (run.display_title !== UPSTOX_PRIMARY_TITLE && run.display_title !== UPSTOX_BACKUP_TITLE)
        return { result: "unverified_upstox_run_mode", day };
      if (!Number.isSafeInteger(run.id)) throw new Error("Invalid workflow run ID");
      // A repeated invocation never tries a second backup even if the first
      // became visible and then failed. A known failed primary may be replaced.
      if (run.display_title === UPSTOX_BACKUP_TITLE && run.status === "completed" && failed.has(run.conclusion))
        return { result: "backup_already_attempted", day, run_id: run.id };
    }
    if (run.status !== "completed") return { result: "run_already_active", day, run_id: run.id };
    if (failed.has(run.conclusion)) continue;
    if (run.conclusion !== "success") return { result: "run_already_exists", day, run_id: run.id };
    if (!Number.isSafeInteger(run.id)) throw new Error("Invalid workflow run ID");
    if (!goodWindow()) return { result: "outside_opening_window", day };
    const jobs = await (await request(fetcher, API + "/runs/" + run.id + "/jobs?per_page=50", "List workflow jobs", options)).json();
    if (!Array.isArray(jobs.jobs) || !Number.isInteger(jobs.total_count) ||
        jobs.total_count !== jobs.jobs.length) throw new Error("Cannot verify the complete job list");
    if (!jobs.jobs.some(j => j.name === "Scan privately with Upstox only"))
      return { result: "unverified_upstox_opening_job", day, run_id: run.id };
    if (jobs.jobs.some(j => j.name === "Scan privately with Upstox only" && j.conclusion === "success"))
      return { result: "opening_scan_already_ran", day, run_id: run.id };
  }
  if (!goodWindow()) return { result: "outside_opening_window", day };
  // No retry after POST: an ambiguous network failure could mean GitHub already accepted it.
  const dispatched = await request(fetcher, API + workflow + "/dispatches", "Dispatch workflow", {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ ref: REF, inputs: { mode: "intraday", opening_backup: true } }),
  });
  const info = dispatched.status === 200 ? (await dispatched.json()) : {};
  return { result: "backup_dispatched", day, ...(Number.isSafeInteger(info.workflow_run_id) ? { run_id: info.workflow_run_id } : {}) };
}

export async function openingChecks(event, env, fetcher = fetch, clock = () => new Date()) {
  const results = await Promise.allSettled([
    decideOwner(event, env, fetcher, clock),
  ]);
  return results.map(r => {
    const scanner = "upstox";
    if (r.status === "fulfilled") return { scanner, ...r.value };
    const reason = r.reason?.message ?? "";
    // Log only known internal status messages. A rejected fetch may contain
    // sensitive details and an ambiguous POST must not trigger a retry.
    const safe = /^(?:(?:Resolve scanner repository|NSE calendar|List workflow runs|List workflow jobs|Dispatch workflow) returned HTTP \d{3}|Cannot verify the complete (?:run|job) list|Unexpected scanner repository identity|Invalid workflow run ID|Missing PROJECT_GITHUB_TOKEN Worker secret)$/.test(reason);
    return { scanner, result: "check_failed", reason: safe ? reason : "GitHub or network verification failed" };
  });
}

export default {
  async scheduled(event, env) {
    const cron = event.cron?.trim().toUpperCase();
    if (["12,48 10 * * MON-FRI", "12,48 10 * * 2-6"].includes(cron)) {
      const at = session(new Date(event.scheduledTime));
      const now = session(new Date());
      if (at.day !== now.day || at.week === 0 || at.week === 6 ||
          ![942,978].includes(at.minute) || now.minute < at.minute || now.minute > at.minute + 10) return;
      const mode = at.minute === 942 ? "close" : "delivery";
      if (!env.PROJECT_GITHUB_TOKEN) throw new Error("Missing owner backup credential");
      const url = "https://api.github.com/repos/" + target(env).name + "/actions/workflows/private-run.yml/dispatches";
      await request(fetch, url, "Dispatch workflow", {
        method: "POST",
        headers: { "User-Agent": "upstox-report-backup", "Content-Type": "application/json",
          Authorization: "Bearer " + env.PROJECT_GITHUB_TOKEN },
        body: JSON.stringify({ ref: REF, inputs: { mode, report_backup: at.day } })
      });
      console.log("Owner report check submitted", mode);
      return;
    }
    for (const result of await openingChecks(event, env)) {
      const log = result.result === "check_failed" ? console.error : console.log;
      log(JSON.stringify(result));
    }
  }
};
