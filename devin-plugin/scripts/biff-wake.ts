// Wake a Devin session when biff mail arrives for it.
//
// Spawned detached by the SessionStart hook when the checkout opts in
// (.punt-labs/biff/wake). Polls the session's unread status file — the
// same JSON the unread-nudge hook reads — and on a nonzero count injects
// a nudge prompt through `devin -r`:
//
//   detached local session  devin -p -r <name> -- <nudge>
//   cloud session           devin --cloud -p -r <id> -- <nudge>
//   live local session      resume answers session_locked; do nothing,
//                           the prompt-time unread-nudge hook covers it
//
// The unread file is read-only here: going through the unread-nudge hook
// endpoint would stamp a .nudged marker and suppress the live nudge.
//
// After a successful injection the watcher keeps polling: a drained
// inbox resets the nudge state, so a later arrival earns another
// injection. A count that stays put does not — the agent has been told.
//
// Usage: biff-wake.ts <session_id> <repo_root>
//   Exits after MAX_AGE_MS or when the unread file reports the session
//   cleaned up.

import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import process from "node:process";

const env = process.env;
const POLL_MS = Number(env.BIFF_WAKE_POLL_MS) || 30_000;
const MAX_AGE_MS = Number(env.BIFF_WAKE_MAX_AGE_MS) || 8 * 60 * 60 * 1000;
const LOCKED_COOLDOWN_MS = Number(env.BIFF_WAKE_LOCKED_MS) || 60_000;
const DEVIN_BIN = env.BIFF_WAKE_DEVIN_BIN ?? "devin";

const [sessionId, repoRoot] = process.argv.slice(2);
if (!sessionId || !repoRoot) process.exit(0);

const dataDir = env.BIFF_WAKE_DATA_DIR ?? join(homedir(), ".punt-labs", "biff");
const unreadPath =
  env.BIFF_WAKE_UNREAD_FILE ?? join(dataDir, "unread", `${sessionId}.json`);
const pidDir = join(dataDir, "wake");

// One watcher per session: a stale or live pid file decides.
mkdirSync(pidDir, { recursive: true, mode: 0o700 });
const pidPath = join(pidDir, `${sessionId}.pid`);
if (existsSync(pidPath)) {
  const pid = Number(readFileSync(pidPath, "utf8").trim());
  try {
    process.kill(pid, 0);
    process.exit(0);
  } catch {
    // stale pid file — take over
  }
}
writeFileSync(pidPath, String(process.pid));

function unreadCount(): number | null {
  try {
    const state = JSON.parse(readFileSync(unreadPath, "utf8"));
    if (state.biff_enabled === false) return 0;
    const count = state.count;
    return typeof count === "number" && count > 0 ? count : 0;
  } catch {
    return null; // file gone or unreadable: session cleaned up
  }
}

function inject(count: number): boolean {
  const nudge =
    `Biff: you have ${count} unread message${count === 1 ? "" : "s"}. ` +
    "Call the biff read_messages tool now and reply where a response is due.";
  const cloud = sessionId.startsWith("devin-");
  const args = cloud
    ? ["--cloud", "-p", "-r", sessionId, "--", nudge]
    : ["-p", "-r", sessionId, "--", nudge];
  try {
    execFileSync(DEVIN_BIN, args, {
      cwd: repoRoot,
      stdio: ["ignore", "ignore", "pipe"],
      timeout: 120_000,
    });
    return true;
  } catch (err) {
    const stderr = (err as { stderr?: Buffer }).stderr?.toString() ?? "";
    // session_locked means live: the prompt-time nudge already covers it.
    // Any other failure gets the same cooldown and retry.
    if (!stderr.includes("session_locked")) {
      process.stderr.write(`biff-wake: inject failed for ${sessionId}: ${stderr}\n`);
    }
    return false;
  }
}

const deadline = Date.now() + MAX_AGE_MS;
let lastLocked = 0;
let lastInjected = 0;
const timer = setInterval(() => {
  if (Date.now() > deadline) process.exit(0);
  const count = unreadCount();
  if (count === null) process.exit(0);
  if (count === 0) {
    lastInjected = 0;
    return;
  }
  if (count === lastInjected) return;
  if (Date.now() - lastLocked < LOCKED_COOLDOWN_MS) return;
  if (inject(count)) lastInjected = count;
  else lastLocked = Date.now();
}, POLL_MS);
