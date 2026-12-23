import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { WakeSession } from "../../devin-plugin/scripts/biff-wake.ts";

/** @import { Host, Snapshot } from "../../devin-plugin/scripts/biff-wake.ts" */

const executable = process.argv[2];
assert.ok(executable, "expected the Devin stub executable path");
const owner = Object.freeze({ id: "one", run: "r1", mailbox: "devin:tty1" });
const sibling = { ...owner, id: "two", mailbox: "devin:tty2" };
/** @type {Snapshot & { body: string }} */
const mail = {
  ...owner, mark: 1, unread: 1, mesg: true, permitted: true,
  enabled: true, state: "idle", body: "sender-controlled",
};
let now = 0;
Date.now = () => now;
let attempts = 0;
/** @type {Awaited<ReturnType<Host["submit"]>>} */
let result = "locked";
/** @type {Host} */
const host = {
  async pending() { return mail; },
  async submit(target, reminder) {
    assert.deepEqual(target, owner);
    execFileSync(executable, [target.id, reminder]);
    attempts++;
    return result;
  },
};
const session = new WakeSession(owner, host);
const other = new WakeSession(sibling, host);
const lifetime = new AbortController();
session.enable(sibling, lifetime.signal);
session.enable({ ...owner }, lifetime.signal);
assert.match(session.status, /^Wake off/, "copied names do not grant consent");
other.enable(owner, lifetime.signal);
assert.match(other.status, /^Wake off/);
await session.check();
session.enable(owner, lifetime.signal);
assert.match(session.status, /Spends turns/);
const checking = session.check();
session.revoke();
session.enable(owner, lifetime.signal);
await checking;
assert.equal(attempts, 0, "revocation invalidates an in-flight lookup");

const cancelled = new WakeSession(owner, {
  ...host,
  pending(signal) {
    return new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  },
});
cancelled.enable(owner, lifetime.signal);
const lookup = cancelled.check();
cancelled.revoke();
await lookup;
assert.equal(attempts, 0, "a cancelled lookup cannot submit a reminder");

const failed = new WakeSession(owner, {
  ...host, async pending() { throw Error("lookup failed"); },
});
failed.enable(owner, lifetime.signal);
await assert.rejects(failed.check(), /lookup failed/);

await session.check();
assert.equal(attempts, 1);
now += 60_000;
const retry = session.check();
lifetime.abort();
await retry;
await session.check();
assert.equal(attempts, 1, "revoked during retry");
assert.match(session.status, /^Wake off/);

/** @type {Partial<Snapshot>[]} */
const changes = [
  { enabled: false }, { permitted: false }, { run: "replaced" }, sibling,
  { mailbox: "claude:tty1" }, { state: "ended" }, { state: "approval" },
  { state: "busy" }, { mesg: false }, { permitted: undefined }, { unread: 0 },
];
for (const change of changes) {
  const guarded = new WakeSession(owner, {
    ...host, async pending() { return { ...mail, ...change }; },
  });
  guarded.enable(owner, new AbortController().signal);
  await guarded.check();
  if ("permitted" in change) {
    assert.match(guarded.status, /^Wake off/, "denied or unknown permission revokes wake");
  }
}
assert.equal(attempts, 1);

session.enable(owner, new AbortController().signal);
mail.mark++;
await Promise.all([session.check(), session.check()]);
await session.check();
assert.equal(attempts, 2, "single flight and cooldown");
now += 60_000;
await session.check();
now += 60_000;
await session.check();
assert.equal(attempts, 3, "at most one retry on a definite lock");
result = "sent";
mail.mark++;
await session.check();
now += 60_000;
await session.check();
assert.equal(attempts, 4, "same count, new delivery, no duplicates");
mail.unread = 0;
await session.check();
mail.unread = 1;
mail.mark++;
result = "unknown";
await session.check();
now += 60_000;
await session.check();
assert.equal(attempts, 5, "no retry on ambiguous submission");
