# Testing

This guide applies Punt Kit's [Testing standard][standard] and
[Python rules][python-rules]. Run `make check` before opening a PR.

Biff has a nine-tier testing pyramid. Each tier tests a different
boundary, at a different transport, with different infrastructure
requirements. Run `uv run pytest --collect-only` for current test
counts per tier — this file doesn't print them, because they drift
with every PR and a stale number in a doc is worse than no number.

Every tier above unit/integration has its own pytest marker, and no
marker is shared between two different tiers — `pytest -m <marker>`
always selects exactly one tier, never a superset.

## TypeScript and JavaScript adapters

Run `make check-plugins` from the checkout. `make check` runs it too.
It installs the locked development tools and adapters with `npm ci
--ignore-scripts`. CI runs the same three targets on the minimum versions
in `plugins/catalog.json`. The required `test` job checks the entire matrix.

| Target | Node | Inputs and runtime evidence |
| --- | --- | --- |
| `check-plugin-opencode` | 22.23.0 | OpenCode 2.6.4 server, terminal, RPC, stdio bridge, renderer and test fixtures |
| `check-plugin-pi` | 22.19.0 | Pi 1.9.0 extension, CLI fixtures and installed test |
| `check-plugin-devin` | 22.23.2 | Standalone wake helper, its host fixture and the shared gate tooling |

Each target enumerates the checkout independently of the compiler. A new
JavaScript or TypeScript file needs an owner, compiler input and lint result.
No generated source is excluded. The package check compares the tarball with
the runtime inventory, checks every declared entry and compares shipped bytes.
Python catalog tests also check the version, archive layout and host metadata.

The tools are pinned in `tools/plugin-quality`. Run its Prettier binary with
`--config tools/plugin-quality/prettier.json --write` and the changed paths
to format. CI only checks formatting. Type-aware ESLint rejects warnings.
The SDK checks use real declarations. Pi uses bundler resolution for its SDK's
JSON imports. OpenCode uses the host's OpenTUI at runtime; Node tests use its
declarations and a renderer fixture. The installed terminal uses the real peer.

Coverage runs `npm test` under c8. Each runtime file must execute. Statements,
branches and functions must meet the per-adapter floors in
`tools/plugin-quality/coverage.json`. Review changes to those floors with the
reports in `tools/plugin-quality/coverage`. Negative tests exercise each gate.

Run the installed suites before shipping and when changing an entry point,
host SDK, packaging or transport. Use `npm run test:installed` in each native
package after `make check-plugins`. Pi uses the local CLI without a model.
OpenCode uses a scripted provider. For terminal and peer changes enable the
[OpenCode terminal and private relay tests](plugins/opencode/README.md).
The Devin wake fixture uses a simulated host. Signed-in host tests remain
separate from package checks.

## Devin host probe

Use a signed-in disposable account home, a short data directory for the
daemon socket, and an empty Git checkout. Check that `devin plugins list`
shows no Biff registration. Run from the Biff repository:

```sh
python3 -I tests/fixtures/devin_probe.py install "$HOME/probe"
devin plugins install --local "$HOME/probe"
devin plugins info biffprobe
```

In the empty checkout run `devin --process-model=in-process`. Trust only
that checkout. Ask for `/biffprobe:marker`, the rule and hook markers,
and one `biffprobe` echo of `before` through `mcp_call_tool`. Confirm
only that call. Run `/compact`, exit and resume with the same process
model. Repeat with `--process-model=daemon` and a fresh session. Deny a
call before repeating with approval. Do not enable broad permissions.

Compare `~/.biff-probe.jsonl` with the displayed reply, not just the hook
exit status. The recorder stores opaque path, session and trace digests,
event names and synthetic markers. Keep it private. Remove the fixture
with `devin plugins remove biffprobe --local`. Do not sync the fixture.

Linux CLI 3000.17.20, machine-local probe 0.1.0:

| Client | Observation | Limit |
| --- | --- | --- |
| In-process | Trust refusal before startup. After trust: rule, skill, start, prompt and post-tool markers reached the reply. The receiver got `after`. | A headless confirmation request stopped before the receiver. |
| Shared daemon | Rule, skill, start and prompt markers, tool listing, permission request, stop and end recorded. | Headless echo denied. No successful receiver call tested here. |
| Desktop | Linux executable reports 1.126.0 (`9e593c73`). | No signed-in plugin run. Sharing a daemon does not test the Desktop client. |
| Cloud | Biff installer blocked by policy. | Worker access untested. No `SessionTitle` or `SessionEnd` per the [hook reference](https://docs.devin.ai/cli/extensibility/hooks/lifecycle-hooks). |

The in-process request appeared as `mcp__biffprobe__echo` at `PreToolUse`.
`PermissionRequest` displayed the rewritten input before the receiver
recorded it. `PostToolUse` and `Stop` followed. Compaction emitted
`PreCompact` and `PostCompaction`. Exit emitted `SessionEnd`. Resume kept
the session identifier and changed the trace segment. Hooks received
`DEVIN_PLUGIN_ROOT`; the stdio launcher expanded `${CLAUDE_PLUGIN_ROOT}`
but not `${DEVIN_PLUGIN_ROOT}`. Recheck on each build. These observations
do not verify installed Biff access, identity or delivery.

For a fresh local session, check for `SessionTitle` separately. The
probe records the event, not the title or the originating prompt. A
resume does not create a new title. For a wrapped call, count only
`mcp_call_tool` records targeting the probe's echo. Compare the receiver
marker with the permission dialog and the visible result. A `POST-29`
marker in agent context alone does not verify the operator display.

Probe 0.2.0 adds two checks. Run each separately, with no other client
using the disposable home. Test both direct and wrapped calls when
available. Record which name the hook actually receives.

- Ask for one echo of `block`. The hook requests a veto. Check the
  displayed refusal and the absence of a `tools/call` row for `block`.
  A receiver row means the veto did not prevent execution. Separately
  deny `before` at the permission dialog. A failed tool result alone
  does not identify who denied the call.
- Ask for one echo of `table` and a verbatim reply. Compare the tool
  card and the reply separately against `ROW  VALUE`, a blank line,
  rows `001` through `128` with two spaces and 64 `x` characters each,
  then `END-128`. The hook records `exact-table` only for a byte-for-byte
  match. `multiline` may mean wrapping or truncation. `failed` and
  `unknown` do not produce the post-tool marker.

The observations for 0.1.0 do not cover these two checks.

For Cloud, use only an approved worker with its own authorized Biff
connection. Do not forward laptop loopback, tokens or browser state.
Check asynchronous start and `source: resume` after sleep. Observe the
roster and pending mail from an independent client after the worker is
lost; neither `Stop` nor a local `SessionEnd` proves Cloud cleanup.

### Devin delivery and installation evidence

Keep host probes, transport fixtures and release acceptance separate.
Neither a successful proxy connection nor a passing registrar check
proves which mailbox a signed-in agent owns.

| Pair or scope | Observed on Linux | Not established |
| --- | --- | --- |
| Devin and OpenCode | Packaged hooks and stdio exchanged mail with installed OpenCode. The four-account fixture also checks replies through a native OpenCode attachment. | Two signed-in hosts; automatic Devin turns. |
| Devin and Claude | Two simulated Devin sessions left Claude mail untouched. Claude could not read their directed or returned mail. | Native Claude Code and Devin running together without fixture attachments. |
| Devin and human CLI | `biff --user kai read` retrieved its own mail after both Devin reads returned empty. It left Devin mail unread. | Cross-machine delivery or remote authorization. |
| Devin and Devin | Both addresses showed the expected manager. Only the recipient read a directed item. Its unread mail returned on exit. The sibling did not see the pending shared batch before confirmation. | Duplicate delivery after an abandoned read remains possible. |
| Devin and Pi | Pi's installed `/biff` command sent directed mail to a simulated Devin session. The prompt notice left it unread. Pi read the reply once. | A signed-in Devin host or automated wake. |
| Machine-local CLI | Signed-out `devin auth status` exited zero. Plugin listing and the explicit Biff install preview refused until login. No profile or checkout activation appeared. | Released signed-in Biff installation, repair and rollback. |
| Personal sync, managed policy, Desktop and Cloud | No installation or delivery result. | Each needs independent evidence. Keep Cloud installation blocked. |

For a clean Linux checkout use Python 3.13, `uv sync --locked --extra dev`,
Node 22.23.2 with type stripping and npm. The peer targets install their
locked OpenCode dependencies. Put Git, MCP Proxy 0.7.0 or newer, `nats-server` and
OpenCode on PATH. Use an approved package cache for offline installs.

- `make test-devin` runs `test-devin-hooks`, `test-devin-mail`,
  `test-devin-talk` and `test-devin-opencode`. The last uses installed
  OpenCode with a local test model, not a paid Devin turn.
- `make test-devin-wheel` checks for uncommitted inputs and builds the
  candidate wheels offline. It runs local and NATS checks using plugin
  sources archived from the same commit, not bundled in the wheels.
  Warm the uv build and npm caches first. Repeat from a clean checkout.
- `make prob-devin` requires fuzz and ProB. The controls remove the
  shutdown guards separately in scratch copies and exercise alias reuse.
- `make test-installer-acceptance test-installer-core` requires Linux,
  `strace`, a sibling Punt Kit checkout and the offline build cache.

The [four-account fixture](plugins/opencode/README.md) uses a private
daemon, the real proxy, a human CLI and simulated Claude and OpenCode
clients. Each packaged Devin hook requests its own session. The observer
joins only after `status`, `who` and `finger` identify the agent. It is
not a Devin event subscription. The manager in `who` is separate from
the OS user in `finger`.

On both relays the sibling sees a manual plan, its removal, and the
mute state through `finger`. Only NATS records `last` history. A muted
prompt leaves mail unread. Both sessions can see a shared notice, but
only one retrieves the message. Exit without confirming a directed read:
the surviving session must recover that message and an unopened one,
then see an empty inbox after confirmation.

With two sessions on the same `devin` account, wait
for the receiving session to report a pending Talk line before submitting
a prompt. The sender's return does not establish receipt. In a private
NATS run at `4fcaf906`, both directions produced a body-free notice,
an empty repeat prompt and one explicit read. The invitation and wall
post also produced one notice each. The private test checks that a caller
can withdraw an unanswered invite. It checks team broadcasts, clearing
and wall notices after unmute. The packaged skill must decline a request
for one repository without sending anything. The text check does not
prove that a signed-in host follows the instruction.

`test_lost_worker_returns_only_its_mail_at_retention` disconnects one
client without an end hook. It checks a pending read and another message
sent after disconnect. The sibling receives both once after forced
expiry. The test uses a local relay and a second relay that consumes
messages on fetch. It does not measure Cloud cleanup time.

The Pi run used commit `0e4e2927`, Pi 1.9.0 in RPC mode without a model,
and the unpacked `@punt-labs/biff-pi` 1.30.0 tarball in a disposable home.
Both clients saw each other in `who`. Devin retrieved Pi's plan with
`finger`. Disconnecting Pi left the Devin session on the roster.

For release acceptance, record the commit and compare installed files
with that tag, not just the version string. The signed `v1.30.0` commit
`febea621` contains the shell hook, not the isolated Python launcher.
The signed-out dry run used wheels from `b490463e` with Devin CLI
3000.17.20. Do not label a candidate wheel as a released installation.

### Checking a linked Devin installation

Run `make check-devin-install DEVIN_CHECKOUT=/absolute/path/to/repo` from
the candidate checkout with its locked development environment. Use a
fresh shell with the installed Biff on PATH, not the project environment.
The target only uses the project interpreter to run the diagnostic.
It compares the signed-in inventory, folder, startup command, effective
MCP command, profile, Python sources, service PID and configured executable.
It runs `biff install --plugins devin --devin-scope local --dry-run`.
A nonzero result means unverified. Preserve the registration. Check login,
duplicate sources, overrides, checkout enablement and the agent declaration.
Do not adopt a personal, managed, disabled or ambiguous registration.

The installed client at `76fc6948` rejected `expected_session_key` before
connecting. The candidate wheels at `4c51e800` accepted the same request.
Both reported 1.31.0. Check that the Devin startup hook identifies the
incompatible client without invoking the proxy, even for cleanup.

`make test-devin-install` checks the inventory and installer without login.
On Linux, `make test-devin-rollback` needs `strace` and the offline wheel
cache. It uses an isolated home, simulated Devin manager and proxy, wheel
CLI and private daemon. The simulated manager fails after registering.
Biff removes the partial installation; the simulated operator restores
the old link. The test repeats install, edits the profile, removes only
Devin, restores the link and checks daemon health. It does not switch a
live installation, verify the signed-in manager or test service restart.

For an approved signed-in test, keep the prior folder and installer
artifacts. Record the previous source privately; never copy credentials.
Check other connected clients before scheduling a shared service change.
Only for a confirmed manual local link, run `devin plugins remove biff
--local` and `devin plugins install --local "$candidate/plugins/devin"`
with a permanent checkout. Pair the tested Biff packages and proxy with
that build. After an approved restart rerun the check and open a fresh
Devin process. Compare `/biff:status` and `/biff:who` with the expected
`devin:ttyN`, manager, checkout and other clients. Use only private test
mail to check sibling isolation, a body-free prompt, explicit read and exit.

On failure, verify the selected link is still the candidate before
removing it locally. Restore the prior folder with `devin plugins install
--local "$prior"`, restore matching packages and repeat the health and
identity checks. Retain redacted before, after and rollback results with
commit, scope, host mode, versions and commands. A disk match does not
prove what an already running process loaded.

## Trigger map (TST-1, TST-3)

| Trigger | Entry point and runner | Budget target | Result |
| --- | --- | --- | --- |
| Pre-commit | `make test-changed` on the developer machine | <30 s for a typical change | Blocks commit when the hook is installed |
| Pre-push | `make test-push` (default suite) on the developer machine | <3 min | Blocks push when the hook is installed |
| PR | [Test workflow][test-ci]: default suite with coverage, `make test-wheel` on Linux and macOS; [Subprocess workflow][subprocess-ci]: tiers 3a and 3b | <10 min wall time | Required `test` gate; `subprocess` and `relay-image` checks |
| Merge to main | The same workflows on the main SHA | <10 min wall time | Repeat the PR gate; keep SHA-keyed coverage |
| Nightly | [Nightly QA][nightly-ci] on upstream main, Ubuntu | 30 min local job; 15 min hosted and agent jobs; 5 min alert | Advisory for PRs; red run and a biff `wall` on failure |
| Release candidate | [Release workflow][release-ci]: `bash scripts/smoke-release.sh candidate VERSION WHEEL`, tier 3b on the candidate image digest | 10 min smoke job; 20 min image tests | Blocks PyPI upload and the image retag |
| Post-release | [Release workflow][release-ci]: `bash scripts/smoke-release.sh published VERSION`, tier 3b on the pulled image | <2 min target; 10 min job timeout | Red release run; yank or ship a fix |

Install the versioned hooks with `make hooks`. This refuses to change an
existing custom hook path; chain the biff test hooks from those hooks
instead. The hooks run any hook already in `.git/hooks`, and preserve the
default `commit-msg` hook, including Ethos trailers, unless Ethos already
handles trailers in the active hook.

Pre-commit selects tests from staged path names and runs them against the
working tree, so stage and test the same changes. A changed test runs
itself; a changed module runs the tests that import it. Shared fixtures,
configuration, tooling, scripts and unmapped source fall back to the whole
default suite. A warm one-file change (`src/biff/tty.py`) took 5 s in the
rollout Linux VM. The default suite took about 75 s warm there, so pre-push
fits its budget; the shared-file fallback can exceed the pre-commit target.

## Select a suite (TST-2)

| Suite | Selector | Prerequisites and scope |
| --- | --- | --- |
| Default | `make test` | Dev extra; tiers 1 and 2 |
| Unit | `make test-unit` | Tier 1: everything outside `tests/test_integration` |
| Integration | `make test-integration` | Tier 2: in-process FastMCP client and `LocalRelay` |
| Subprocess | `make test-subprocess` | Tier 3a: real `biff mcp` children over stdio |
| Relay image | `make test-docker` | Tier 3b: Docker; builds the image unless `BIFF_RELAY_IMAGE` is set |
| Local NATS | `make test-nats-local` | Tier 3c: `nats-server` on `PATH` |
| E2E | `make test-e2e` | Installed wheel plus tier 3c |
| Live | `make test-live`; `make test-stress` | Tier 3d: `BIFF_TEST_NATS_URL` plus `BIFF_TEST_NATS_CREDS`, `_TOKEN` or `_NKEYS_SEED`; never a PR test |
| Agent | `make test-agent` | Tier 4: scoped `ANTHROPIC_API_KEY` and the Claude Agent SDK |
| Channels | `make test-channels` | Tier 5: `tmux`, `nats-server` and a logged-in `claude` on `PATH` |
| Nightly | `make test-nightly` | Tiers 3a and 3c; `nats-server` on `PATH` |
| Quarantine | `make test-quarantine`; `uv run pytest -m quarantine` | List marks, or run them with their own prerequisites |

The suites that need `nats-server` or Docker skip themselves when it is
missing. Nightly installs a pinned, checksum-verified `nats-server`. Add
`and not quarantine` to any hand-written marker expression.

## Trusted tests and quarantines (TST-6, TST-9)

Nightly runs the hosted tier against the public demo relay, whose
credentials ship in the package, and caps each SDK query at three turns and
$0.05 (`tests/test_sdk/_client.py`). The provider key reaches only the
agent step; the biff MCP child gets none. The relay token reaches only the
failure alert. Do not run trusted tests on a PR or pass personal
credentials to them. The [Hosted NATS workflow][hosted-ci] reruns the
hosted tier, and optionally the stress subset, on demand.

Quarantine a confirmed flaky test, not an entire optional tier. Register
`@pytest.mark.quarantine(issue="PL-1234", owner="Name", expires="YYYY-MM-DD")`.
The expiry must be within 14 days; review the list on Nightly and fix or
remove the case by expiry. An expired or malformed mark fails collection.

## Open deviations (TST-5, TST-7, TST-8, TST-10)

- **Candidate scope.** The candidate and published checks exercise the CLI,
  the MCP server over stdio and the relay image, but not the hosted relay
  or a real Claude session against the exact candidate, nor the published
  plugin through a supported harness.
- **Coverage scope.** Coverage does not count child `biff mcp` processes or
  installed wheels (see [Coverage](#coverage)).
- **Not applicable.** Biff has no browser UI; CLI, MCP and the relay apply.

The [tracking issue][deviations] records those deviations. Owner: biff
maintainers. Review by 2026-12-07.

## Pyramid

```text
                    ┌───────────┐
                    │  Tier 5   │  Channels — a real claude TUI in tmux
                    ├───────────┤
                    │  Tier 4   │  SDK — Claude picks the tools
                    ├───────────┤
                 ┌──┤  Tier 3d  │  Hosted NATS — real remote relay
                 │  │           │  (Synadia demo, or your own deploy)
                 │  ├───────────┤
              ┌──┤  │  Tier 3c  │  Local NATS — bare nats-server binary
              │  │  │           │
              │  │  ├───────────┤
           ┌──┤  │  │  Tier 3b  │  Docker relay image — the real
           │  │  │  │           │  ghcr.io/punt-labs/biff-relay
           │  │  │  │           │  container, built fresh per run
           │  │  │  ├───────────┤
        ┌──┤  │  │  │  Tier 3a  │  Subprocess — stdio pipes
        │  │  │  │  │           │
        │  │  │  │  ├───────────┤
        │  │  │  │  │  Tier 2   │  Integration — FastMCPTransport
        │  │  │  │  │           │
        │  │  │  │  ├───────────┤
        │  │  │  │  │  Tier 1   │  Unit — direct function calls
        │  │  │  │  │           │
        └──┴──┴──┴──┴───────────┘
```

Tiers 3b, 3c, and 3d all exercise real NATS protocol, but against three
different deployments — a locally-built Docker image, a bare local
binary, and a real remote server — because those are three genuinely
different things to get wrong, and a bug in one doesn't imply a bug in
another. The Docker-image tier (biff-kmv) shipped alongside this doc update.

## Markers

| Tier | Marker | What it requires |
|------|--------|-------------------|
| 1, 2 | *(none — default collection)* | Nothing |
| 3a | `subprocess` | Nothing (each test starts its own `biffd` on the `LocalRelay`) |
| 3b | `nats_docker` | Docker running locally |
| 3c | `nats_local` | Local `nats-server` binary on `PATH` |
| 3d | `nats_hosted` | `BIFF_TEST_NATS_URL` / `BIFF_TEST_NATS_CREDS` (or `_TOKEN` / `_NKEYS_SEED`) pointed at a real relay |
| 3d (subset) | `stress` | Same as `nats_hosted` — scale stress tests specifically (`tests/test_hosted_nats/test_stress.py`) |
| 4 | `sdk` | `ANTHROPIC_API_KEY` |
| 5 | `claude_channels` | `tmux`, `nats-server` and a logged-in interactive `claude` |
| Manual | `systemd_user` | Linux with a running systemd user manager (`systemctl --user show-environment` exits 0). The test registers a uniquely named throwaway unit for biffd in `~/.config/systemd/user`, runs the real daemon under it, and removes both. Run with `make test-systemd`; no default run selects it |
| Manual | `keychain` | macOS and a person at the screen: the tests use the real keychain and raise a dialog. Run by hand with `pytest -m keychain`; no default run selects them |

## Tiers

### Tier 1: Unit tests

Direct function calls. No transport, no server, no relay.

| Directory | What it covers |
|-----------|----------------|
| `tests/test_main.py` | CLI arg parsing, flag handling, command wiring, REPL launch |
| `tests/test_commands/` | Command logic via `LocalRelay` — formatting, edge cases, multi-user |
| `tests/test_server/` | MCP tool handlers, storage, data models |
| `tests/test_dispatch.py` | REPL command parser — the call each line becomes, and usage errors |
| `tests/test_repl_talk.py` | Talk subsystem — drain, handshake, accept, publish (Z spec coverage) |
| `tests/test_repl_loop.py` | REPL loop — prompt gate, dispatch, mode transitions, sync |
| `tests/test_repl_notify.py` | NotifyState — unread count, wall change, sync, boundaries |
| `tests/test_repl_readline.py` | Readline — completer, history |
| `tests/test_config.py` | Config loading, git root detection, identity resolution |
| `tests/test_statusline.py` | Status bar rendering, formatting |
| `tests/test_relay.py` | `LocalRelay` operations |
| `tests/test_tty.py` | TTY name generation, hostname detection |
| Other unit files | Models, formatting, hooks, dormant relay, doctor, etc. |

**Mock strategy varies by what's under test:**

- `test_main.py` mocks `commands.*` functions (no relay) to test CLI
  wiring in isolation. Verifies Typer parsed args correctly and
  forwarded them to the right command function.
- `test_commands/` uses `LocalRelay` backed by `tmp_path` — no mocking,
  no NATS. Tests command logic (formatting, multi-user state, edge
  cases) against real filesystem state.
- `test_server/` calls MCP tool handlers directly with constructed
  `ServerState`. Tests the tool layer without transport.
- `test_repl_loop.py` mocks `dispatch` and `_handle_repl_talk`, feeds
  lines via asyncio queue, and verifies prompt gate state and loop
  termination. No stdin thread, no NATS.
- `test_repl_talk.py` uses pre-loaded asyncio queues to test drain
  functions, handshake detection, and accept checking. Tests derived
  from Z specification partition analysis (docs/specs/talk.tex).

Mocks in this repo are scoped to external dependencies (`gh`, `vox`,
`shutil.which`) or to isolate one unit from another within tier 1 —
never a substitute for exercising the relay layer. `LocalRelay` is a
real, filesystem-backed implementation, not a mock; it's what "no
infrastructure" tiers run against.

### Tier 2: Integration tests

Full MCP server connected via `FastMCPTransport` (in-memory). Two users
(kai, eric) share a `tmp_path` data directory. Tests MCP protocol
compliance, tool discovery, cross-user state interactions.

```text
tests/test_integration/
├── conftest.py              # kai/eric fixtures via FastMCPTransport
├── test_e2e_presence.py     # Presence: who, finger, plan across users
├── test_last.py             # Session history
├── test_protocol.py         # MCP protocol: tool listing, error handling
├── test_talk.py             # Real-time talk sessions
├── test_tty_sessions.py     # Multi-session TTY management
├── test_tty.py              # TTY naming
├── test_wall.py             # Broadcast: post, read, clear, duration
└── test_workflows.py        # Multi-step workflows across commands
```

**Transport**: `FastMCPTransport` — in-process, no serialization overhead.
Same MCP protocol as production but without stdio or HTTP.
**Relay backend**: `LocalRelay`.

### Tier 3a: Subprocess tests

Spawns real `biff mcp` subprocesses connected via
`StdioTransport`. Tests wire protocol, CLI argument parsing, process
lifecycle, and graceful shutdown.

```bash
uv run pytest -m subprocess
```

**Transport**: `StdioTransport` — real process, real stdio pipes. Uses
a real `biffd` per test (the `biffd` fixture) on the `LocalRelay` (no NATS
dependency).

### Tier 3b: Docker relay image tests

Builds `ghcr.io/punt-labs/biff-relay` fresh from this checkout's
`docker/` directory, runs the real container, and exercises it the
same way an operator would: presence/write/read round trips, JetStream
persistence across a container restart, and the entrypoint's
auth-refusal guard (a mounted `nats.conf` without `authorization` /
`accounts` / `nkeys` must make the container refuse to start, not
silently run unauthenticated).

This is the one tier that validates the *packaged* image rather than a
bare `nats-server` binary — config-file layering (`base.conf` vs
`base-with-user.conf`), the loopback-only monitoring bind, and the
auth guard added after PR #376's review cycle are only real for this
tier; tier 3c and 3d never touch `docker/` at all.

```bash
uv run pytest -m nats_docker
```

Requires Docker running locally (or in the CI runner).

**Push-vs-poll demo** (`tests/test_relay_image/test_push_demo.py`,
biff-5ex/DES-062): the same push-vs-poll comparison as tier 3c's
`test_push_vs_poll_latency.py`, run end to end against the real
container instead of a bare `nats-server`. Marked
`@pytest.mark.transcript`, so it also saves a human-readable transcript
to `tests/transcripts/`. It waits for the relay to report the inbox-notify
subscriber (`DockerRelay.wait_subscribed`, via the container's `/subsz`
monitor) before publishing, because core NATS does not replay a poke sent
before the subscription registers; a `late-sub` parameter delays the
subscriptions to keep that ordering covered. Run it directly, or via the
one-command wrapper:

```bash
./scripts/demo-push-vs-poll.sh
```

### Tier 3c: Local NATS E2E

Full MCP servers backed by `NatsRelay`, connected via
`FastMCPTransport`. Requires a local `nats-server` binary. Two
directories share this tier: `tests/test_nats_e2e/` (MCP-level
scenarios — presence, messaging, wall, talk, KV watch survival,
notification latency) and `tests/test_nats/` (`NatsRelay` unit-level
tests against real NATS KV/JetStream — mirrors `tests/test_relay.py`
but exercises the NATS backend instead of the filesystem).

```bash
uv run pytest -m nats_local
```

**Cleanup**: An autouse fixture deletes NATS streams after each test
for full isolation.

**Push-vs-poll comparison** (`test_push_vs_poll_latency.py`,
biff-5ex/DES-062): demonstrates the measurable push-detection claim
with an A/B lever on the sender side only — one arm publishes a
broadcast message straight to JetStream (bypassing `deliver()`'s wake
poke, the pre-biff-5ex shape), the other goes through the real
`deliver()`. The receiving MCP server is identical and honest in both
arms; the test prints a side-by-side latency comparison table and
separately demonstrates the companion load claim (steady-state
`get_unread_summary` call volume with no arrivals).

### Tier 3d: Hosted NATS E2E

Same as 3c but against a real remote relay — the shared demo relay on
Synadia Cloud by default, or any hosted/self-hosted NATS server you
point it at. Nightly QA runs it against the demo relay; run it locally
before merging relay changes (see [Trigger map](#trigger-map-tst-1-tst-3)).

```bash
BIFF_TEST_NATS_URL=tls://connect.ngs.global \
BIFF_TEST_NATS_CREDS=packages/punt-biff-wire/src/biff/wire/data/demo.creds \
uv run pytest -m nats_hosted -v
```

**Connection budget**: Hosted accounts have low connection limits (e.g. 5
on Synadia starter). Fixtures use session-scoped relays — two NATS
connections total, reused across all tests.

**Cleanup**: Purges KV keys and stream messages but keeps infrastructure
intact. Avoids propagation delays from rapid create/delete cycles on
hosted servers.

**Stress subset**: `tests/test_hosted_nats/test_stress.py` carries its
own `stress` marker on top of `nats_hosted` — scale/load scenarios
against the same hosted relay, run separately (`uv run pytest -m
stress`) since they're deliberately heavier than the rest of the tier.

Run tier 3d locally before merging any relay code changes.

### Tier 4: SDK tests

Drives real Claude Code sessions via the Claude Agent SDK. Claude
discovers biff's MCP tools, decides which to call, and results flow
back through the full stack.

```bash
uv run pytest -m sdk
```

**Transport**: Claude Agent SDK → `biff mcp` subprocess.
Claude is the caller — tests validate that tool descriptions are clear
enough for the model to use correctly.

**Cost**: Real money per test, tens of seconds each. Requires
`ANTHROPIC_API_KEY`.

### Tier 5: Claude channels

`tests/test_claude_channels/`, marker `claude_channels`. Channel events
reach only an interactive Claude Code session, never the Agent SDK or a raw
stdio client, so this tier starts a real `claude` in a detached tmux session
and reads its screen.

```bash
make test-channels
```

The rig (`tests/test_claude_channels/rig.py`) builds, under `/tmp` and outside
the checkout (Claude Code imports every `CLAUDE.md` above its working
directory), a git repo with biff enabled, a private `HOME` that holds
`biff.log` and the relay state, and a copy of `plugin/` whose server command
points at this checkout's `biff`. The `biff` and `biff-hook` shims set that home, the environment drops ambient `BIFF_*`, `CLAUDECODE` and `GIT_*` variables, and git reads no global config, so the tier can run inside Claude Code and never touches the operator's biff home (the fixture fails if a file there names the rig). Claude Code runs with
`--setting-sources project,local`, so the operator's installed plugins start no
second biff server. A second user, `bob`, writes mail and posts a wall through
the `biff` CLI and publishes a talk invite as a NATS frame (no CLI verb sends
one). The test polls `tmux capture-pane` until the event text shows, fails with
the captured pane and the `biff.log` tail on timeout, and then checks that
`biff.log` recorded the event as queued (the log cannot say the client displayed it; the pane is the proof).

`BIFF_CHANNEL_LAUNCHES` (comma-separated names from `LAUNCHES` in
`launches.py`; a blank or unknown value is an error) selects which channel-flag spellings run; the default is
the verified one. The verified launch and the variants that do not display
events are in [design-channels.md](docs/design/design-channels.md#verified-launch).

**Cost**: about a minute per launch, no model tokens beyond what Claude Code
spends reacting to each event. It needs a logged-in `claude`.

## Release checks

A `v*` tag runs `.github/workflows/release.yml`. Nothing is promoted until
the exact artifact that ships has done real work installed outside the
checkout:

| Stage | Job | What it proves |
|-------|-----|----------------|
| Candidate wheel | `test-install` | `tools/verify_testpypi.py` matches TestPyPI's bytes to this run's build, then `scripts/smoke-release.sh candidate` installs that wheel (dependencies from PyPI only) into a fresh venv, `HOME` and git repo and sends and reads a message through the installed CLI and the installed `biff mcp` server over stdio. |
| Candidate relay image | `relay-image-candidate`, `relay-image-test` | The image is built once and pushed as `biff-relay:<version>-candidate`; tier 3b runs against that digest (`BIFF_RELAY_IMAGE`) on amd64 and arm64 runners. |
| Promotion | `pypi`, `docker` | PyPI upload waits on both candidate checks; the release image tag is a retag of the tested digest, never a rebuild. |
| Published package | `published-smoke` | `scripts/smoke-release.sh published` installs `punt-biff==<version>` from production PyPI on Linux and macOS and repeats the CLI and MCP round trip. |
| Published relay image | `published-image-smoke` | Pulls `biff-relay:<version>`, checks it is the candidate digest, and runs tier 3b's presence and messaging tests against it (the full tier ran on that digest before promotion). |

Run the candidate check locally with `make smoke-release`. When a
post-release check fails, read the failing step first. A `pip install` or
`docker pull` that fails before the artifact runs can be registry
propagation or an outage, not the release: rerun the job. A failed check
against the installed package or the pulled image means the published
version is broken: yank or ship a fix, never retag.

## Fixture model

Every tier above unit provides `kai` and `eric` fixtures — two users
sharing state through whatever transport that tier exercises.

| Tier | Fixture type | Key method |
|------|-------------|------------|
| Commands | `CliContext` + `LocalRelay` | `await commands.who(ctx)` |
| Integration | `RecordingClient` | `await kai.call("who")` |
| Subprocess | `RecordingClient` | `await kai.call("who")` |
| Local NATS E2E | `RecordingClient` | `await kai.call("who")` |
| Hosted NATS | `RecordingClient` | `await kai.call("who")` |
| SDK | `SDKClient` | `await kai.prompt('Call the "who" tool.')` |

`RecordingClient` wraps a FastMCP `Client` with transcript capture.
`SDKClient` wraps the Claude Agent SDK `query()` with structured result
parsing. Both record tool interactions into a shared `Transcript`.

Tests marked `@pytest.mark.transcript` auto-save human-readable
transcripts to `tests/transcripts/`.

## Z Specifications

Two formal Z specifications drive test generation via TTF partition
analysis: `docs/specs/talk.tex` (talk handshake, conversation, hangup) and
`docs/specs/repl.tex` (session lifecycle, dispatch, prompt gate,
notifications). Run `/z-spec:audit docs/specs/talk.tex --test-dir=tests` (and
the same for `repl.tex`) for current partition coverage — a printed
percentage here would go stale the same way the old test counts did.

Both specs are type-checked with `fuzz` and model-checked with
`probcli` (no counter-examples, no deadlocks). Use `make fuzz`
and `make prob` to verify.

Remaining uncovered partitions are integration-level — they require a
full REPL loop and NATS subscription running together, which is what
tier 3c covers; run the audit to see what's actually left.

## Coverage

Coverage has two structural floors, not incidental gaps: `nats_relay.py`
needs a live NATS server (tier 3c+) to exercise at all, and
`__main__.py` contains interactive REPL/talk loops that can't be fully
driven from unit tests. Everything else is expected to be near-total —
`commands/*` in particular has no legitimate excuse for a gap, since
`LocalRelay` makes it fully unit-testable with zero infrastructure.

### Measuring coverage

`make coverage` writes an HTML report to `htmlcov/`; `make coverage-ci`
writes `coverage.xml`. Both measure line and branch coverage of `src/biff`
executed in the default pytest process (coverage.py directly, because
pytest-cov conflicts with beartype's import hooks). They do not count code
running in `biff mcp` children, the installed wheel, shell scripts, or the
opt-in marker tiers.

The Tests workflow runs `make coverage-ci` on every PR and on main and
uploads `coverage.xml` as the `coverage-<sha>` artifact. Run `make coverage`
yourself for current numbers per module — a frozen table here is exactly
the kind of thing this file no longer does.

### Installed wheel

`make test-wheel` builds a wheel and runs `scripts/smoke-release.sh
candidate` against it: a clean virtual environment and HOME, the installed
CLI writing and reading a message, and the installed `biff mcp` server
returning it over stdio. The Tests workflow runs it on Ubuntu and macOS for
every PR; the required `test` check fails if it or the coverage job fails.

[standard]: https://github.com/punt-labs/punt-kit/blob/main/standards/testing.md
[python-rules]: https://github.com/punt-labs/punt-kit/blob/main/lang-rules/python/python-testing.md
[test-ci]: .github/workflows/test.yml
[subprocess-ci]: .github/workflows/subprocess-tests.yml
[nightly-ci]: .github/workflows/nightly.yml
[release-ci]: .github/workflows/release.yml
[hosted-ci]: .github/workflows/hosted-nats.yml
[deviations]: https://linear.app/punt-labs/issue/PL-1428/close-biff-testing-standard-deviations
