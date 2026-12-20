import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

test("install the tarball contents in Pi, exchange local mail and end only Pi's session", { timeout: 180000 }, async t => {
  const home = mkdtempSync(`${process.cwd()}/.smoke-`);
  const cwd = `${home}/pilot`;
  const pkg = `${home}/package`;
  mkdirSync(cwd);
  const env = { HOME: home, USER: "tester", PATH: process.env.PATH, PI_SKIP_VERSION_CHECK: "1",
    GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: "user.name", GIT_CONFIG_VALUE_0: "tester" };
  const options = { cwd, env, encoding: "utf8", timeout: 20000 };
  const call = (file, ...args) => execFileSync(file, args, options).trim();
  const biff = (...args) => JSON.parse(call("biff", "--no-telemetry", "--json", ...args));
  const children = [];
  t.after(async () => {
    for (const child of children.reverse()) {
      if (child.exitCode === null && child.signalCode === null) {
        child.kill("SIGKILL");
        await once(child, "exit");
      }
    }
    rmSync(home, { recursive: true });
  });
  const tar = call("npm", "pack", process.cwd(), "--silent", "--ignore-scripts");
  const files = call("tar", "tzf", tar).split("\n").sort();
  assert.deepEqual(files, ["package/LICENSE", "package/README.md", "package/index.ts", "package/package.json"]);
  call("tar", "xzf", tar, "-C", home);
  call("git", "init", "-q");
  t.diagnostic(`Pi ${call("pi", "--version")}, ${call("biff", "--version")}, ${tar}`);
  call("pi", "install", pkg);
  assert.ok(call("pi", "list").includes("package"));
  const daemon = spawn("biff", ["--no-telemetry", "daemon", "serve", "--port", "0"], { cwd, env, stdio: "inherit" });
  children.push(daemon);
  const port = `${home}/.punt-labs/biff/run/serve.port`;
  for (let i = 0; i < 100 && !existsSync(port); i++) await delay(100);
  assert.ok(existsSync(port));
  const peer = biff("session", "new");
  // Drop one successful CLI response after the real daemon creates the session.
  const bin = `${home}/bin`;
  mkdirSync(bin);
  writeFileSync(`${bin}/biff`, `#!/usr/bin/env node
const { spawnSync } = require('node:child_process');
const { unlinkSync } = require('node:fs');
const args = process.argv.slice(2);
if (args[2] !== 'new') process.exit(2);
unlinkSync(process.argv[1]);
const result = spawnSync('biff', args, { stdio: 'ignore' });
process.exit(result.status || 1);
`, { mode: 0o700 });
  writeFileSync(`${bin}/package.json`, '{"type":"commonjs"}');
  const piEnv = { ...env, PATH: `${bin}:${env.PATH}` };
  const pi = spawn("pi", ["--mode", "rpc", "--no-session"], { cwd, env: piEnv, stdio: ["pipe", "pipe", "inherit"] });
  children.push(pi);
  const lines = createInterface({ input: pi.stdout })[Symbol.asyncIterator]();
  async function request(type, message, expectError = false) {
    pi.stdin.write(JSON.stringify({ type, message }) + "\n");
    while (true) {
      const { value, done } = await lines.next();
      assert.ok(!done, "Pi exited early");
      const event = JSON.parse(value);
      if (event.type === "response") {
        assert.ok(event.success, JSON.stringify(event));
        if (event.command === type && type !== "prompt") return event.data;
      }
      if (event.method === "notify") {
        assert.equal(event.notifyType === "error", expectError, event.message);
        return event.message;
      }
    }
  }
  const command = args => request("prompt", `/biff ${args}`);
  assert.ok((await request("get_commands")).commands.some(c => c.name === "biff"));
  const warning = await request("prompt", "/biff connect", true);
  const created = biff("session", "ls");
  assert.equal(created.length, 2);
  const orphan = created.find(s => s.id !== peer.id);
  assert.ok(warning.includes(orphan.name));
  assert.equal(await request("prompt", "/biff connect", true), warning);
  assert.equal(await request("prompt", "/biff retry", true), warning);
  assert.deepEqual(biff("session", "ls").map(s => s.id).sort(), [peer.id, orphan.id].sort());
  biff("--session", peer.id, "session", "end", orphan.id);
  const connected = await command("retry");
  assert.match(connected, /Connected: cli-/);
  const sessions = biff("session", "ls");
  assert.equal(sessions.length, 2);
  const own = sessions.find(s => s.id !== peer.id);
  assert.equal(own.name, orphan.name);
  assert.notEqual(own.id, orphan.id);
  assert.ok(connected.includes(own.id));
  assert.ok((await command("status")).includes(own.name));
  assert.ok((await command("who")).includes(`${peer.user}:${peer.name}`));
  await command("plan pilot-plan");
  assert.match(JSON.stringify(biff("--session", peer.id, "finger", `${own.user}:${own.name}`)), /pilot-plan/);
  await command(`write ${peer.user}:${peer.name} --hello peer`);
  assert.match(JSON.stringify(biff("--session", peer.id, "read")), /--hello peer/);
  biff("--session", peer.id, "write", `${own.user}:${own.name}`, "hello Pi");
  assert.match(await command("read"), /hello Pi/);
  await request("new_session");
  assert.deepEqual(biff("session", "ls").map(s => s.id), [peer.id]);
  const fresh = await command("connect");
  assert.match(fresh, /Connected: cli-/);
  assert.ok(!fresh.includes(own.id));
  pi.stdin.end();
  assert.equal((await once(pi, "exit"))[0], 0);
  assert.deepEqual(biff("session", "ls").map(s => s.id), [peer.id]);
  daemon.kill();
  await once(daemon, "exit");
});
