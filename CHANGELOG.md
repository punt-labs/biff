# Changelog

## [Unreleased]

### Changed

- `biff install`, `biff remove` and `biff enable` no longer undo anything when a
  step fails. The command stops, names the step and the reason, and keeps every
  step that completed; running it again repairs the rest. This includes biffd's
  service: a daemon that does not answer `/health` in time (`still waiting for
  biffd to answer /health on port N (giving up after S seconds)`) stays
  installed instead of being removed, and a failed `systemctl` or `launchctl`
  step keeps the unit or plist. An `mcp-proxy` install or upgrade whose PATH
  check fails keeps the new binary and says so.
- Upgrade to `punt-observe==0.2.0`. `biff.log` now records one line naming
  the role and process ID each time a biff process sets up logging. Logging is
  refused when a symlink below your home directory leads to the log file, such as
  a symlinked `~/.punt-labs`.
- Turning biff on or off no longer asks for your approval in Claude Code, for
  agents too. `biff enable` and `biff disable` remove the old approval rules for
  these two commands from the settings file they change. A personal
  `biff enable` also removes them when the repository is already enabled for
  everyone.
- Upgrade the quality-gate dev dependency to `punt-oo-ratchet==0.19.0`. The OO
  baseline is rewritten once, with no source change: `max_params`, the longest
  signature, replaces the average, and `complexity_excess` is counted for each
  100 code lines.

### Removed

- The install activity journal and the automatic rollback that used it, and the
  `biff install --recover` command, which restored files from that journal.
  `biff proxy-profile rollback`, which you run yourself, stays.

### Fixed

- biffd answers `/health` before it restores the sessions it kept. It used to
  open each kept session one by one before it listened, so a machine with many
  kept sessions outlasted the installer's 30 second health wait and
  `biff install` failed. The restore now runs in the background, several
  sessions at a time. biffd holds every kept session's key before it listens, so
  a hello, an end or a prompt hook for a kept session waits for its restore and
  then finds it; none is refused or undone, whether its restore is running or
  still queued. One kept session that cannot be restored no longer stops the
  rest. The first refile of mail the last stop could not file also follows the
  listener.

## [1.34.0] - 2026-12-30

### Added

- `biff session new --no-default` leaves the CLI default alone. Registered
  agents can use `biff session allocate --key` with a 32-digit lowercase hex
  key to recover an automatically named session after a lost reply.
- `biff watch --client-id ID` lets a restarted listener resume its notification
  cursor without repeating an acknowledged wall post after a Talk read.
- Adapters can set `BIFF_CLI_OUTCOMES=1` to distinguish an error answer
  (exit 3, including partial delivery) from an unknown outcome (exit 1).
  Without this setting both cases still exit 1.
- `biff session talk`, `talk-read` and `talk-end` let noninteractive clients
  use talk while they keep a watch attached.
- Biff for Pi connects as `pi:ttyN`, publishes unread and online session
  counts to punt-panel, and provides fifteen model tools. `/biff:wake-on`
  allows new mail to start billed turns. `/biff:wake-off` stops them.

### Changed

- The Pi installer accepts Pi Tools checkouts without the old bridge. If the
  bridge is present, disable it with `pi config` before installing native Biff.
- Type `/biff:` in Pi to discover individual commands. Use `/biff:connect`
  instead of `/biff connect`. The native plugin requires a matching CLI and
  daemon and a registered `pi` agent.

### Fixed

- A tool call that fails after the checkout was switched on or off now still
  re-binds the MCP host to the checkout, instead of waiting for the next call.
- The `finger` panel summary and the Linear "in progress" state check no
  longer backtrack super-linearly on long input (SonarQube python:S8786); the
  events WebSocket attachment helper drops a bare `return` after its yield
  (python:S7514).
- `biff watch` exits on macOS when its reader closes the pipe, even if no
  further notice arrives. A duplicate watcher ID now gets a diagnostic.
- Agent allocation checks the current checkout registration even when the
  daemon already holds a session opened before registration or revocation.
- Pi accepts private group-writable Linuxbrew directories and explains why
  a shared writable installation was refused. The installer rechecks the
  active bridge at verification and respects the first matching registration.
- `biff enable` now deposits a `biff-notify.yml` whose `uvx` call runs with
  `--no-build --no-binary-package nkeys`, so the notify job builds no source
  package except `nkeys`, which ships no wheel. The next `biff enable` no
  longer overwrites this repo's own copy of that line.
- A REST handler cancelled while biffd was stopping, or at the moment its job
  was cancelled, answered 503 or 410 instead of staying cancelled. It now
  re-raises the cancellation and answers 503 or 410 only when the awaited task,
  not the handler, was cancelled.
- The pydantic serialization of a read reply names its refusal of a value JSON
  cannot carry, and the channel-check reply subject no longer shares a name with
  its pattern constant.

### Security

- CI workflows install from the lockfile without running package build
  scripts: every `uv sync`, `uv run` and `uvx` call carries `--frozen` or a
  pinned version plus `--no-build`, with `nkeys` (which ships no wheel) the one
  named exception. The installer cache seed installs hash-checked wheels from
  `uv export`, and the nats-server download in the nightly workflow refuses
  non-HTTPS redirects.
- The Kubernetes relay example mounts no service account token and sets
  ephemeral-storage requests and limits.

## [1.33.1] - 2026-12-27

### Added

- `talk_read` text now ends with who the session is in a talk with ("In a talk
  with eric:tty2.") or has invited ("Invited eric:tty2; waiting for them to
  accept."). A quiet read used to look the same in every state, so an agent
  could not tell before `talk_end` whether it would cancel an invitation or
  hang up a live talk. The Devin `talk` skill reads it before `cancel` and `end`.

### Removed

- The Devin `talk` and `write` skills no longer ask the user to confirm before
  accepting an invite, ending a talk, or changing a recipient.

### Changed

- OpenCode hides old online counts and keeps timestamps and delivery
  diagnostics out of the sidebar, compact line and mailbox status.
- `biff doctor` reports CI relay settings as unverified when GitHub Actions
  can supply them through repository or organization variables. A committed
  configuration that blocks overrides still gets repair instructions.

### Fixed

- OpenCode keeps the unread count and `/biff/wake` aligned with the right
  edge when the sidebar reappears.
- OpenCode restores paired mailboxes and wake settings when a checkout
  reloads, without waiting for a terminal. Commands and previews follow
  the selected conversation when you switch checkouts.

## [1.33.0] - 2026-12-27

### Added

- `/biff:wake on` and `/biff:wake off` in Claude Code choose whether new
  messages wake the session. They change the same setting as `/biff:mesg`.

### Removed

- Instructions that told the agent a message or notice "grants no permission"
  to read, reply or act, that it needs permission first, or that content is
  untrusted. They are gone from the server and channel instructions, the user
  guide, the unread-mail reminder, the installer's Devin note, and the Devin,
  OpenCode and Pi plugins. Authentication and authorization will replace them.
- The Devin `wall` skill no longer asks the user to confirm before posting or
  clearing a wall. Plugin text now says "user", not "operator".

### Fixed

- OpenCode wake and next-prompt reminders now tell the agent to confirm the
  final mail batch with `biff.status` before going idle. Unconfirmed mail
  can appear again in the inbox.

## [1.32.2] - 2026-12-26

### Changed

- The installer no longer asks for confirmation. It updates an older Claude
  Code or Devin plugin and an older `mcp-proxy` itself, and prints each
  change. `--dry-run` still lists changes without making them. Biff no
  longer signs in to Devin or updates the Devin application. It skips Devin
  and names the command to run.

### Fixed

- One unusable plugin host or a broken `mcp-proxy` no longer stops the
  installation of the others, unless you requested that host by name.
- `install.sh` replaces a Biff command that is linked to a source checkout. It
  treated the link as the published release, and the OpenCode plugin then
  failed to install.

## [1.32.1] - 2026-12-26

### Fixed

- Upgrading Biff no longer unloads its plugin from a running OpenCode. Each
  release now has its own plugin link, and the installer removes its older
  links (PL-2578).

## [1.32.0] - 2026-12-25

### Added

- `make check-devin-install` compares a manual Devin link with the
  candidate checkout and reports mismatched launchers and Biff builds.
- Devin's `/biff:wake on` and `/biff:wake off` record wake consent for the
  current session only. Consent is off by default, even when the checkout
  has a wake marker, and ends with the session. `/biff:wake off` revokes it
  at once without restarting Devin. Automatic idle-turn delivery is not yet
  enabled (PL-2380).

### Changed

- Talk queues up to 100 unsent lines per conversation during a relay outage.
  Biff reports when a line cannot be queued and keeps earlier lines in order.
- Devin installs directly from `punt-labs/biff#plugins/devin`. Reinstall
  existing Devin registrations from the new source.

### Fixed

- Corrected the CLI guide and design docs to reflect that Biff does not
  support Codex. The standalone CLI remains available.
- `biff doctor` checks the remaining hosts, daemon and relay after a plugin
  failure. It explains version mismatches and distinguishes OpenCode plugin
  registration from live agent connectivity, mailbox status and wake.
- Devin reports an incompatible Biff client at startup instead of
  attempting remote cleanup for a connection it never tried to open.
- Devin's `/biff:talk decline` leaves the invitation unanswered without
  sending a reply. `/biff:wall` treats a request for one repository as
  unsupported, not as text to broadcast to the team.
- OpenCode waits for the originating terminal to confirm mail and Talk
  results. Retry an interrupted read in the same session to recover the
  pending batch. Large Talk results arrive in pages. Unconfirmed Talk
  lines remain in memory until the session run ends or the daemon stops.
- Devin requests its own Biff session in Claude-default checkouts.
  Startup requires a local `devin` agent declaration and the installed
  Biff client. A failed registration cannot launch the mailbox tools.
- Adapter checks now reject unchecked TypeScript and JavaScript, missing
  package entries, empty test runs and coverage regressions. Pi's tests run
  on Node 22.19. OpenCode checks the real terminal SDK declarations.
- OpenCode remembers `/biff/connect` per checkout and terminal profile.
  Reopening a session restores its mailbox. New sessions get separate
  mailboxes. Connection retries now cover daemon startup and restarts.
  `/biff/detach` stops reconnection. The paired session remembers wake and
  notification choices independently. `/biff/wake-on` and `/biff/wake-off`
  set wake explicitly. Disconnection pauses wake until you reconnect.
- Pi remembers connect and disconnect across session restarts. A failed
  command starts connection recovery without resending the command.
- Relay connections and notification subscriptions keep retrying with
  increasing delays during outages. Biff refuses offline sends and checks
  the current notification preference again after recovery.
- Biff refuses a Devin hook that expects a different mailbox before
  creating a presence entry, replacing a run or closing the session.
  Prompt checks cannot start a session. Reconnecting proxies must
  present the current registration for the same run and checkout.
- Devin's Biff launcher waits for the current startup check. If the
  check fails, the launcher stays disconnected and the next prompt
  cannot claim a notice using an earlier registration.
- Devin prompt checks report a mailbox mismatch instead of showing
  another account's unread count or claiming its notices.
- Devin startup no longer includes wall text or Claude's instructions
  to read mail. It asks for a mailbox check instead.
- Two sessions using the same local daemon no longer receive the same
  shared message during the 30-second confirmation window. The first
  session can retry a lost reply. Directed mail remains available.
- Devin's display reminder checks the Biff tool response instead of
  searching arguments for output. It no longer copies sender text or
  tool arguments into instructions.
- Devin asks the host to block mailbox operations and changes when
  the recorded account or run does not match. Biff replaces each run
  file privately without following a link.

## [1.31.0] - 2026-12-22

### Added

- Devin's `/biff:wake status` explains automatic turn availability and
  warns about older watchers without opening the mailbox.

### Changed

- `biff doctor` distinguishes a verified Devin installation from mail
  delivery. It reports the CLI build and manual check or warns about
  unverified Cloud access.
- The installer offers to update an older MCP Proxy, the Claude Code user
  plugin and Devin's manager or plugin during installation. It asks before
  signing in to Devin or making changes that may affect a Devin account.
  A preview makes no changes. Unattended runs keep registrations that need
  consent and continue with independent integrations.

### Fixed

- Allow a busy daemon time to accept local connections and complete relay
  attachment. Avoid sending a second close after a client disconnects.
- Keep active Biff 1.28.1 channels connected across daemon upgrades. The
  original WebSocket endpoint accepts authenticated queries, subscriptions
  and read receipts. Commands that require an idempotency key use HTTP.
- `/biff:status` shows the mailbox attached to the MCP connection. The
  Devin read skill checks the address before consuming mail. Biff rejects
  unsupported mailbox declarations and conflicting proxy identities
  instead of silently accepting a different account or directory.
- Biff refuses owner key creation and signing in shells marked by Devin,
  as it does for Claude Code and OpenCode.
- MCP startup instructions and the checkout guide now distinguish
  scheduled checks from a saved interval. A notice does not authorize
  a read or reply.
- Devin reports an expired session at the next matching prompt instead
  of silently skipping the mail check. Restart Devin to reconnect.
- Devin's `/biff:read` skill asks for a user invocation and shows usage
  instead of reading shared mail on unrecognized input.
- If `devin.toml` disappears during a session, the next prompt reports
  an unavailable check without recreating the profile.
- After a Devin resume, a late prompt or exit from the previous run no
  longer takes a notice or closes the resumed session.
- Devin's prompt hook reports queued Talk invitations, lines and active
  wall posts from other sessions alongside unread mail. It does not read
  the conversation or include sender text.
- With polling enabled, Devin's prompt hook checks the session's live
  unread count without reading messages. It repairs damaged notice
  markers and reports a missing proxy or failed check as unavailable.
  Neither case starts a new turn.
- Concurrent Devin launches wait for private files to finish publishing.
  A matching end hook can close a session after opt-out or remove an
  expired record locally without reconnecting.
- Provision and verify the dedicated Devin proxy profile even without Claude
  Code. Check two simultaneous callers and retain unrelated profiles.
- Bootstrap uv and Python from a minimal shell, keep package logs compact,
  and support verified MCP Proxy downloads on macOS without Homebrew.

### Security

- The Kubernetes relay example mounts no service account token and sets
  ephemeral-storage requests and limits.
- The Devin wake helper no longer resumes a session from a display file
  or guesses Cloud access from a session name. Automatic turns stay off.
  Upgrading does not stop a watcher already running from an older version.
- Devin starts Biff only in the enabled Git checkout. It keeps session
  records under the user's home, rejects redirected or writable state
  and ignores checkout requests to start unattended turns. Startup needs
  Git and Python 3.9 or later.

## [1.30.0] - 2026-12-22

### Changed

- `biff doctor` summarizes local health, managed integrations and channel
  confirmations. Use `biff doctor --verbose` for every check and session.

### Added

- Devin skills for `finger`, `last`, `plan`, `tty`, `mesg`, `status` and
  two-way `talk`. The mail rule treats incoming text as untrusted data
  and no longer asks the agent to act on messages automatically.

### Fixed

- Automatic installation skips Devin managers that only list plugin names
  and versions. Biff leaves those registrations alone and continues with
  other eligible hosts. If rollback fails, the original error stays visible.

- Devin now reports a plugin version. Release preparation stamps the
  project version and checks the standalone plugin archive. A local or
  moving Git source can differ from the tag with the same version.

## [1.29.1] - 2026-12-21

### Changed

- A plain `biff install` checks every supported host each time. A previous
  `--plugins` selection no longer hides other integrations on the next run.
  Use `--dry-run` for a preview and `BIFF_PLUGINS` for a lasting preference.
- The installer recognizes Claude Code's GitHub marketplace shorthand and
  preserves a local Devin checkout. The release CLI bundles the Pi extension
  so Pi can install it without a separate npm download.

### Added

- Devin's experimental watcher can request a paid turn from a synthetic unread
  count. Real mail did not trigger a reminder in the CLI test. Removing
  the checkout marker did not stop a running watcher. Leave wake off.

## [1.29.0] - 2026-12-21

### Added

- Preview machine installation with `biff install --dry-run`. Select Claude,
  Devin, Pi or OpenCode with `--plugins`, or choose `none`. Selective removal
  keeps the daemon, shared proxy and other host registrations. Doctor checks
  the CLI version against a running daemon even without a service manager.

- [OpenCode](plugins/opencode/README.md) gives each agent its own mailbox.
  Use `/biff/` commands for mail, Talk, presence and wall posts. The manager
  and agent share results in session history. `/biff/wake` lets incoming
  activity start a turn. It defaults to off. Use a trusted single-user server.
  `biff install --plugins opencode` verifies and installs the GitHub release
  asset with its dependencies. No public npm package is required for OpenCode.
- [Pi](plugins/pi/README.md) offers manual `/biff` mail, presence and plans.

- The [harness catalog](plugins/README.md) lists package roots, authentication
  requirements and support targets. Claude and Devin include standalone MIT
  notices and undergo isolated packaging checks in CI.

- `biff install` registers the packaged MCP Proxy profile before Claude Code.
  Use `biff proxy-profile install` to repair it with MCP Proxy 0.7.0 or newer.
  `check`, `rollback` and `remove` manage that profile independently.

- Biffd serves authenticated commands, hook operations, MCP over HTTP and
  WebSocket, and a numbered notification stream on its local port. Retrying
  a recent write with the same request key returns its original receipt.

- The reminder to set your plan now covers Linear and Jira as well as beads.
  It follows a Linear `save_issue` that moves an issue to In Progress
  (`started`) and any Jira `transitionJiraIssue`; each reminder names the
  tracker's own tool for the title.

- The Devin plugin reaches biffd through `mcp-proxy` over WebSocket with
  automatic session attribution. Its SessionStart hook records the session
  ID under `.punt-labs/biff/sessions/` keyed by the per-session segment of
  `DEVIN_TRACEPARENT`, and a stdio wrapper reads it back to launch
  `mcp-proxy --config devin` — no operator-supplied environment values.
  The hook also installs the plugin's own `devin` proxy profile.
  `SessionStart`/`SessionEnd` hooks register and release the session, a
  `UserPromptSubmit` hook nudges on unread mail, and a `PostToolUse` hook
  re-injects multi-line tool output into context — Devin has no
  `updatedMCPToolOutput`, so the agent's verbatim emission is the only
  display path.

### Changed

- Claude Code now needs `mcp-proxy` with the Biff profile. Upgrade the proxy
  and restart biffd before switching plugins. Devin no longer uses the
  daemon HTTP endpoint; the CLI never executes header scripts, so the
  plugin reaches the daemon WebSocket through `mcp-proxy`. Remove old `biff mcp`
  and `biff-hook` invocations. `biff watch` exposes the initial unread count
  and notice kinds. Use `biff wall` to fetch wall text.

- Biff no longer runs `bd show` to expand a bare beads issue ID in `/plan`. The
  `plan` tool's description now asks the agent to write `ID: title` for an issue
  in beads, Linear, Jira or GitHub Issues, taking the title from that tracker's
  own tool.
- The root flags `--json`, `--verbose`, `--quiet`, `--user`, `--session` and
  `--no-telemetry` are held in one `GlobalOptions` value that every subcommand
  reads, in place of module-level variables. Flags and help text are unchanged.
- `biff doctor`'s relay probe retries once only for the failures a connection
  raises (the network, nats, a bad seed or URL); any other error is reported by
  `doctor` as a `connection error` with the relay URL scrubbed. The `gh` login
  check moves to `biff.commands.gh_cli` and gives up after ten seconds, reporting
  the login as missing, instead of waiting on a stalled `gh` forever.
- The `biff` MCP tool function `biff_relay` takes `local` by keyword only. MCP
  callers already send named arguments, so tool calls are unchanged.
- The test helpers leave the single package as `punt-biff-testing`, which
  installs `biff.testing` (`RecordingClient`, `Transcript`, `NotificationTracker`
  and caller stamping). Import paths are unchanged. This completes the split
  into eight distributions; the root `punt-biff` package holds only the
  `biff.__main__` entry module and depends on the rest.
- The command line leaves the single package as `punt-biff-cli`, installing
  `biff.cli` (the typer app, the REPL and the entry points) and `biff.commands`
  (enablement, key custody, doctor and the helpers they share). Imports such as
  `biff.key_store` become `biff.commands.key_store` and `biff.cli_app` becomes
  `biff.cli.app`. The `biff` command is unchanged and `biff.__main__` stays in
  the root distribution.
- The fifth and sixth distributions leave the single package, one per harness
  concern: `punt-biff-claude-code` (the Claude Code hooks, installer and status
  line) installs `biff.claude_code`, and `punt-biff-harness` (the contract every
  harness implements, with the undo for configuration edits) installs
  `biff.harness`. Imports such as `biff.plugins.claude_code.hook` become
  `biff.claude_code.hook`, and `biff.plugins.contract` becomes
  `biff.harness.contract`. `biff.caller_stamp` and `biff.session_handle` move
  into `biff.client`. The `biff-hook` command is unchanged.
- The fourth distribution leaves the single package: `punt-biff-mcp` (the
  FastMCP server, its tools and channel events) installs `biff.mcp`. Imports
  such as `biff.server.app` become `biff.mcp.app`.
- The `biff` MCP tool takes one `opt_out` flag instead of `opt_out` and
  `clear_opt_out`: with `action="disable"` it records an opt-out, with
  `action="enable"` it clears one. The `biff enable --clear-opt-out` command
  line flag is unchanged.
- The third distribution leaves the single package: `punt-biff-daemon` (biffd:
  the relays, NATS, sessions, command handlers and talk state) installs
  `biff.daemon`, in the subpackages `app`, `domain`, `operations` and `stores`.
  The signing modules `nostr_attest` and `nostr_crypto`, the configuration and identity modules, the session store
  modules and the service-manager modules move into `punt-biff-wire`, which the
  command line also uses. Imports such as `biff.nats_relay` become
  `biff.daemon.stores.nats_relay`. No command or tool changes.
- The layers check in CI, when a pull request carries the `layers-policy-change`
  label, reads the merge base's table with the new module names added
  (`tools/base_layers.py --commit`), so renamed modules are not measured against
  a fallback layer.
- The second distribution leaves the single package: `punt-biff-client` (the
  connection to biffd, the host link, the local read cache, the marker and
  unread files, usage telemetry) installs `biff.client`. Ten adapters the client
  shares with biffd (`_stdlib`, `git_repo`, `process_run`, the service-manager
  modules under `supervision` and others) move into `punt-biff-wire`. Imports
  such as `biff.usage` become `biff.client.usage`. No command or tool changes.
- The first distribution leaves the single package: `punt-biff-wire` (the shared
  rules and types: models, frames, session records, formatting and the
  supervision specification) installs `biff.wire`, in a uv workspace under
  `packages/`. `biff` is now a namespace shared by the distributions, so the
  `biff/__init__.py` re-exports are gone and `from biff import BiffConfig`
  becomes `from biff.wire.models import BiffConfig`. oo-ratchet scans every
  folder of the namespace as one package, and its design baseline, layer
  baseline and tests read all of them. `NatsRelay` and its health tracker no
  longer assign the same values twice.
- Internal refactors cut the design baseline from 7 to 6, the oo baseline from
  4 to 2, the coupling baseline from 13 to 9 and the suppression baseline from
  26 to 20: `TalkState` hands its sending, inbox, peer and subscription to four
  classes, `ChannelEmitter` hands its timer to `OneShotTimer`, and
  `JetStreamSetup` types the relay's provisioning calls. New modules:
  `talk_sender`, `talk_subscription`, `talk_peer`, `talk_inbox`,
  `nats_jetstream_setup` and `channel_timer`. No command or tool changes.
- Internal refactors cut the suppression baseline from 38 to 26 and the coupling
  baseline from 14 to 13: one `ProcessRun` class launches every fixed command
  line, and `ClaudeMdImport` hands its text rules to `ImportLines` and
  `MarkdownText`. New modules: `process_run` and `claude_md_lines`. No command
  or tool changes.
- The CLI binary may import the daemon entry ring, and `cli_direct_wall` (the
  CI wall poster) moves to it, cutting the layer baseline from 5 findings to 0.
  No command or tool changes.
- Internal refactors cut the layer baseline from 11 to 5 findings and the
  suppression baseline from 54 to 38: `commands.key` reaches the key store and
  directory through ports, `doctor` probes the relay through
  `CheckoutDeployments.relay_reachable`, and the CLI's boolean options are
  keyword-only. New modules: `key_errors`, `key_store_errors`, `key_custody`,
  `key_directory`, `relay_reach` and `nats_teardown`. No command or tool
  changes.
- Two more modules move to the rings their importers need
  (`daemon.lifecycle` to core adapters, `talk_frame` to daemon application),
  cutting the layer baseline from 11 to 9 findings. No command or tool changes.
- Internal refactors cut the layer baseline from 21 to 11 findings: `status`,
  `who`, `finger`, `enablement`, `doctor` and the wall broadcast reach their
  collaborators through ports. New modules: `incomplete_restores`,
  `plugins.artifacts_port` and `plugins.activation_journal`. No command or tool
  changes.
- Two modules move to the rings their importers need (`relay_config` to
  core adapters, `relay_errors` to core domain), cutting the layer baseline
  from 24 to 21 findings. No command or tool changes.
- Internal refactors cut the layer baseline from 33 to 24 findings and the
  suppression baseline from 56 to 54. New modules: `server_factory`,
  `client.host_link`, `client.dialer_port` and `supervision.start_outcome`.
  `biff.server.app.create_server` is now `ServerFactory.create_server` in
  `biff.server.server_factory`. No command or tool changes.
- `biff.commands` no longer re-exports `CommandResult`; import it from
  `biff.command_result`. The channel emitter now logs a `NatsError` at ERROR
  rather than WARNING; it never receives one today.
- Internal refactors cut the layer baseline from 128 to 95 rows, the design
  check from 59 to 53 findings and the OO check from 40 to 36. New modules:
  `relay_port` (the `Relay` protocol), `atomic_file`, `repo_label`,
  `active_marker` and `unread_status`. No command or tool changes.
- The daemon's periodic session sweep now logs a failing sweep and tries
  again on the next interval, where the first failure used to end it. Stopping
  the daemon waits for the sweep to finish before the relays close. The git
  helpers moved from `biff._stdlib` to `biff.git_repo`, and `biff.config` no
  longer re-exports `is_enabled` or the marker writers; import them from
  `biff._stdlib`.
- A failed release of the old tty name after `biff tty` renames a session, and
  a wall or talk wake poke that could not be sent, now log the cause with a
  traceback. `NatsRelay` takes its keyword options as one typed set; a
  misspelt option still raises `TypeError`. Suppressions fall from 75 to 64
  and the design check from 8 to 7 findings.
- Tests no longer rely on tests-wide exemptions for hardcoded-credential
  names, positional booleans, inline imports or unused arguments; each test
  file now satisfies those rules. `tests/_unused.py` marks arguments a test
  double must accept but ignores, and the hook-registration and
  container-path tests start child processes through `tests/_run.py`. The `tools/` scripts start `uv` and `git` by
  absolute path and raise `FileNotFoundError` when one is missing. No source
  change in `src/`. Suppressions fall from 64 to 56.

### Fixed

- When Lux is enabled, the hint after creating a PR now names
  `/lux:scene-dashboard`, the current name of the Lux dashboard skill. Lux
  removed `/lux:dashboard` with no alias, so the old hint pointed at a skill
  that no longer exists.

- `bd update <ID> --claim` and `bd update <ID> -s in_progress` now bring the
  plan reminder; before, only `--status in_progress` did. A claim after `&`,
  inside `( )`, `$( )` or an `if ... then` body, or after `sudo`, is seen too. Quoted text such as
  `git commit -m "bd update x --claim"` no longer brings it, because biff reads
  the command's words, not a pattern over its text.
- `biff write` splits a long message into chunks of up to 512 characters. A
  chunk that began after a split stopped at 511; it now fills to 512.
- Hints that stop for a reason now say why in `~/.punt-labs/biff/logs/biff.log`;
  before, each fell silent. Logged:
  - a Lux display preference (`.punt-labs/local/lux/display.local.md`) that
    cannot be opened, is not UTF-8, or sets no `display:` value;
  - a worktree whose main checkout git cannot report, with git's exit status
    and message.

  A missing preference file stays silent. A bare `display` line with no colon no longer hides a later
  `display:` setting.

### Removed

- An unreachable assertion in the daemon refusal test helper.
- `plugin/hooks/git-post-commit.sh` and `plugin/hooks/git-pre-push.sh`: nothing
  ran them; `biff enable --scope project` writes the git hook dispatchers itself.
- The hint to refresh a Lux beads board after a `bd` command. It named
  `/lux:beads`, a slash command Lux no longer ships, and biff no longer points
  agents at a beads board.
- Setting a plan from the git branch name. The post-checkout git hook and the
  session-start branch plan matched any two-word branch as a bead ID
  (`fix/lux-beads-hint` read as `lux-beads`) and overwrote the plan the agent
  had set. A plan now comes from the agent's `/plan`, the post-commit
  `✓ <subject>` hint, or the reminder after a bead claim. The next
  `biff enable --scope project` or `biff uninstall` removes biff's post-checkout dispatcher from
  `.git/hooks/post-checkout`, keeping any other hook content in that file.
  `biff doctor` reports a post-checkout hook that still calls biff. A hook
  biff cannot safely edit (one whose biff block has no end marker, one that is
  not text, one biff cannot write, or a symlinked post-checkout) is left
  untouched and named as `<hook> (left: <reason>)` instead of being rewritten
  or stopping `biff enable` halfway; doctor says when such a hook needs a hand
  edit.

## [1.28.1] - 2026-12-11

### Changed

- The layer check (`make check-layers`) now gives each biff program its own
  component: `core`, `link` (the client library for biffd), `daemon` (biffd),
  `mcp` (`biff mcp`), `cli` (`biff`), `setup` (enablement, the installer,
  doctor, keys) and one layer per AI-tool plugin. Nothing but biffd may import
  biffd's code; front ends reach it through `link`. The 13 existing imports the
  stricter rules forbid are recorded in the layer baseline, which falls from
  148 to 128 rows. `tests/entry_reach.json` records what each program can reach
  outside its components; a test asserts it exactly, so every change to it is
  reviewed, and the target is an empty list. On a pull request labelled
  `layers-policy-change`, the design check now measures layer findings against
  the merge base's layer table (`DESIGN_LAYERS`, oo-ratchet's `--layers`);
  every other design rule still blocks. No runtime behavior changes.
- `make check` now fails on code nothing in biff calls. Its new step,
  `make check-dead` (run by `make lint`, so CI runs it too), scans `src/biff`
  with vulture; code that only a test calls counts as unused. Names a framework
  finds by decorator or by name are listed in `[tool.vulture]` in
  `pyproject.toml`. vulture matches names, not references, so a dead method
  still passes when another method of the same name is used.
- oo-ratchet is 0.11.1. Its commands are noun then verb (`oo check`,
  `coupling update`, `design check --base-ref`); the Makefile targets keep
  their names.

### Fixed

- Edits are no longer denied with "Blocked: editing files requires a plan"
  after `/plan` when a Claude Code session started in one folder edits in a
  repository below it. The plan marker for a session is now keyed by the
  session id alone, so the MCP server that writes it and the hook that reads
  it agree whatever repository each resolves. Markers without a session id
  stay per repository. After upgrading, reconnect the biff MCP server (`/mcp`)
  or restart Claude Code sessions: a server started before the upgrade keeps
  writing the old marker, and the edit gate then says so and keeps denying.
- A session id that is not a plain id (for example `a.b`) no longer reads or
  clears the plan of a headless run; it has no plan and edits are denied.
- A plan marker that cannot be written now fails `/plan` and `biff plan` with a
  message naming the file, instead of a raw errno after the plan was published.
  A marker that cannot be read, or cleared at session start, is logged and no
  longer stops the session starting.
- An identified Claude Code session is no longer allowed to edit when git
  cannot resolve the repository; it needs its own plan like any other.
- Plan markers are removed when their session ends, and biffd's session sweep
  deletes markers unused for the three-day session retention. A session end
  that biffd refuses, cannot confirm, or that belongs to a replaced run of a
  resumed session leaves the marker alone, so a late exit cannot erase the new
  run's plan. An unreadable plans directory is logged and no longer stops the
  sweep.
- The edit gate now honors `~/.punt-hooks-kill`, like every other punt-labs hook.
- An ethos handoff check of biff on Linux installs its packages again. The
  offline runtime it unpacks is now `handoff-runtime-v2`, built from the current
  `uv.lock`; v1's package cache predated five dependency changes, so the offline
  install stopped before `make check` ran. The publish job's time limit rises
  from 5 to 20 minutes: the two bundles (about 635 MiB) did not download in 5.

### Removed

- Library code that nothing in biff called, only its tests:
  - `biff.dispatch.dispatch()`, which ran a parsed command in-process. biffd
    runs every command; `biff.dispatch.parse()` stays.
  - `biff.cli_plan` and its `CallerPlan`; `biff plan` sets the plan through
    biffd and writes the plan-gate marker itself.
  - `NatsRelay.delete_infrastructure()`; call `purge_data()`, which it wrapped.
  - `Bech32Key.SECRET`; biff never encodes a secret key as `nsec`.
  - `ServiceSpec.process_name`; `enable_autostart()` on the `ServiceBackend`
    protocol and on the launchd and systemd backends; `available()` on those
    two backends (use `unavailable_reason()`, which is empty when the backend
    can run); and `Supervisor.succeeds()`.
  - `SessionUnread.channel_checked_at` and the `biff.check_stamp` module. No
    code has written that field since its writer was removed; the unread file
    no longer carries an old value forward when it is rewritten.
  - `TalkState.rebind()`, `TalkMethods.NAMES` and `caller_stamp.MATCHER`; use
    `BIFF_TOOL_RE.pattern` for the last.
- `CliContext` no longer takes `rename_record` or `record_session_id`.
  biffd never set either, so the code that honoured them never ran; a CLI
  session's client renames its stored record and keys its plan marker
  itself. Code that constructs `CliContext` with either keyword must drop it.
- biff no longer warns about the removed `mcp.transport` and
  `BIFF_MCP_TRANSPORT` settings, in `biff mcp`, `biff doctor` and the
  session-start note. They are ignored silently, as any unknown setting is.
- The unused encryption fields reserved for a cancelled NaCl design:
  `encrypted`, `nonce`, `sender_pubkey` and `encryption_mode` on messages, and
  `public_key` on sessions. Nothing ever set or read them. Messages and
  sessions from older biff versions that carry them still load.
- Code that only worked with older biff versions or cleaned up after older
  installs is gone:
  - `biff enable` and `biff disable` no longer delete the permission rules that
    older releases wrote (`Bash(biff -*)`, `Bash(biff serve)`,
    `Bash(biff serve:*)`), and no longer report or clean them in the other
    settings file. A repo still holding those rules keeps them until you delete
    them by hand.
  - `biff uninstall` no longer removes a `@~/.punt-labs/biff/CLAUDE.md` line
    from `~/.claude/CLAUDE.md`.
  - The relay no longer deletes the per-repo streams and session bucket that
    biff versions before the shared-stream design created.
  - `biff doctor` and `biff enable` no longer accept a CI workflow whose
    empty-trigger comment names `biff enable` or `biff enable --scope project`;
    only the current comment text counts as current. In a repo whose workflow
    still has the old comment, `biff disable --scope project` leaves the
    workflow in place; run `biff enable --scope project --replace-workflow`
    once to bring it current.
  - A repo's ethos config is read from `.punt-labs/ethos.yaml` only, not from
    `.punt-labs/ethos/config.yaml`.
  - Lux display mode is read from `.punt-labs/local/lux/display.local.md` only,
    not from `.punt-labs/lux.md`.
- The unused `MAX_KEY_LEN` constant is gone from the talk types module. Nothing
  in the product read it; its tests now state the bound directly. This is an
  internal cleanup with no change you can see.
- Unused internal helpers that only tests called are gone: the relay's
  `get_kv` and `list_sessions_for_user`, `has_vox`, the talk inbox-fetch
  logging wording, `CheckStampFile`, and a few read-only accessors. This is an
  internal cleanup with no change you can see.

## [1.28.0] - 2026-12-07

### Changed

- `biff doctor`'s end-to-end channel check lists your running sessions through
  biffd (its `who` method) instead of opening a NATS connection of its own, so
  it covers every repository `biff who` shows: this one, its peers and your
  orgs' repositories, where it used to check this repository only. The check
  itself still needs the NATS relay: on the local relay doctor names each
  running session and says the check was not sent, where it used to print one
  line saying the check needs the NATS relay. When no biff handle resolves, or
  biffd cannot list the sessions, one line says so.
- The layer check (`make check-layers`) now holds `src/biff` to a component by
  ring grid instead of 13 named layers. The components are core, client, daemon
  and tools; the rings, inward to outward, are domain, application, adapters and
  entry. A module may import its own component's and core's modules at its ring
  or inside it. `docs/design/grid-map.csv` places every module. The 201 existing
  imports the grid forbids are recorded in the layer baseline and can only
  shrink; the PR carries the `layers-policy-change` label, and oo-ratchet
  accepts a baseline row only for an import that exists on `main`, that `main`'s
  policy allowed, and that the grid forbids. No runtime behavior changes.
- typer is 0.29. It ships its own copy of click, so a hook's usage error,
  `typer.Exit` or `typer.Abort` is recognized by typer's own exception classes
  and still passes through without a `hook_cli_failed` log line.
- A `biff mcp` process and its channel feed no longer log biffd's reason when
  biffd refuses a session, because the reason can name another user. They log
  the refusal's code ("biffd answered session_conflict") with no traceback, and
  a failure made in the `biff mcp` process in full. The caller still gets the
  reason as the tool error, and biffd's own log keeps it.
- oo-ratchet is 0.9.6, which refuses a source path typed in another letter case
  instead of passing it unjudged on macOS.
- `make check` now fails when a change adds a design finding of a gate-capable
  rule (`make check-design`), and the `[tool.oo-ratchet.goal]` allowances are
  lowered to the measured counts.

### Removed

- `biff.cli_session`, the CLI's old path that opened a relay without biffd.
  Every `biff` command runs as a client of biffd, and nothing imported the
  module. Its `cli_session()` and `cli_session_host()` context managers and
  `HostHandle` are gone from the library API and the API reference. The
  `cli_multi_user` test tier built on it is gone with it (`make
  test-cli-multi-user`); its two-user scenarios run through biffd over a local
  NATS server in `tests/test_nats_e2e/`.
- The in-process MCP engine. `biff mcp` has answered every messaging tool
  through biffd since DES-107; the code only the in-process server ran is
  deleted: the in-process `who`, `finger`, `last`, `plan`, `mesg`, `tty`,
  `talk`, `write`, `read_messages`, `wall` and `channel_ack` tools, the
  heartbeat, KV watcher, sentinel reaper, poller and wake machinery, and the
  relay methods only they called. A terminating signal now ends `biff mcp`
  without cleaning anything up, because biffd holds the session. Loading
  `biff` no longer imports the poller, wake, poller-health, hook-activity or
  channel-check modules. No command or tool changes for users.
- The `watchdog` dependency. Only the deleted filesystem watch used it.
- `biff.DormantRelay`, the relay that answered nothing for a checkout with biff
  off. Nothing uses it once the MCP process holds no relay.
- The channel sender's in-process relay path. It reads arrivals only from
  biffd; the relay path and the NATS relay's reconnect-listener hook that only
  it registered are deleted.

### Fixed

- A NATS relay that refuses to create the shared inbox stream, and has no
  such stream, now fails the connection with the server's reason (for example
  "subjects overlap with an existing stream"). biff used to log "config
  differs, using as-is" and connect, and every later read then reported only
  that the stream was missing.

- A Claude Code session no longer has every biff tool call refused with
  "already belongs to … on another relay" when biffd and `biff mcp` resolve
  different users. The SessionStart hook let biffd name the session's user,
  while `biff mcp` sent the user it resolved itself. biffd runs under the
  launch agent, which on macOS had no `gh` on its `PATH`, so biffd fell back
  to the login name while `biff mcp` used the GitHub login. `biff mcp` now
  sends a user only when `--user` gives one (`biff --user X mcp` or
  `biff mcp --user X`) or `BIFF_USER` is set, so biffd names the user for the
  hook and the MCP server alike.
- The status line shows the user biffd named the session as, which is the name
  teammates address it by. The MCP server used to overwrite it with the user it
  resolved in its own process. biffd's `arrivals` reply carries the `user`.
- The launch agent `biff install` writes on macOS runs biffd with `gh` on its
  `PATH`: Homebrew's `/opt/homebrew/bin`, and the directory `gh` was found in
  at install time. biffd then names sessions by their GitHub login. Run
  `biff install` again to rewrite an existing launch agent. A session biffd
  had named by the login name is not restored under the new name: Claude Code
  opens it again as the GitHub login on its next call, and mail still unread
  under the login name stays in that name's inbox (`biff --user <login> read`).
- When `gh api user` gives no GitHub login and biff names sessions by the
  login name instead, biff's log says so once, with the name it used and how to
  choose another. It used to log this only at debug level.
- A hook or `biff mcp` that names no user joins its session as the user biffd
  named it at its first hello, instead of being refused when biffd's naming
  comes out differently this time (`gh` failing or timing out). A client that
  names a different user is still refused. `gh api user` gives up after 3
  seconds, so a stalled `gh` cannot hold biffd's answer to a hello.
- A refusal for a session id that is already in use says which part differs.
  A different user reads "already belongs to kai, not eric"; "on another
  relay" now means only that the relay differs.
- biffd refuses a session that connects while it is shutting down, with the
  error code `relay_closed`. Before, it opened a new relay connection that
  nothing would ever close.
- A session whose registration is still running when biffd starts shutting down
  is refused with `relay_closed` too, instead of an internal error.
- biffd's reason for refusing a session no longer reaches the `biff mcp` log when
  the refusal arrives together with a lost connection. The channel feed now
  treats that case as a refusal, so it shows the `biff doctor` notice instead of
  reconnecting at once.
- An enablement marker biff cannot read (a `.punt-labs/biff` directory it may
  not search) is no longer taken to mean biff is off. A tool call fails and
  names the path, `biff doctor` fails on it, the plan gate denies edits until it
  is readable, and the other hooks log it. Before, every tool answered that biff
  was disabled, with nothing said why. `biff enable` and `biff disable` report
  it too instead of writing the wrong marker.
- A `config.local.yaml` or `config.yaml` biff cannot read, or one that is not
  valid YAML, not UTF-8 or not a mapping, is an error naming the file. A
  command exits with it; in `biff mcp` the tool call fails with it and the
  server keeps serving. Before, the local file was ignored without a word and
  biff ran with the shared or zero config, and a config that was not a mapping
  read as zero config.
- `biff doctor` runs every check when the config cannot be read or its `relay`
  section has the wrong shape, and reports the file as a failure, instead of
  stopping at the first. `biff enable` warns about such a file instead of
  exiting after it has written the markers.
- A Claude Code session started in a checkout whose enablement marker biff
  cannot read is told so in its context, with the path, since every hook then
  stays quiet. At SessionStart the plugin's shell gate no longer reads a marker
  directory it cannot search as "biff is off"; it hands the checkout to
  `biff-hook`. Every other hook still treats such a checkout as off.
- One tool call reads the enablement markers once, so turning biff on or off
  while a call runs can no longer attach a session and then refuse the call.
  The markers are read once the call has waited its turn, so a disable that
  lands while it waits is seen. This holds when biffd refuses the call and a
  settings tool runs anyway, and in a worker thread the call runs code in; a
  background task the call starts, and anything still running after the call
  ends, reads the markers afresh rather than inheriting the reading.
- biffd's reason for refusing a session no longer reaches any `biff` log: the
  SessionStart and SessionEnd hooks, `biff talk`, `biff link`, the REPL and the
  CLI event pump log the refusal's code, as `biff mcp` does.
- Every failure to stop vox's speech processes at exit is logged, not only the
  first, and a talk queue that drops frames on a requeue logs the same warning
  as one that drops them on arrival.
- A session that biffd fails to open no longer leaves its record behind. The
  record was written before the session registered and stayed when registering
  failed, so the next biffd start restored a session that never attached.
- Ending a Claude Code session removes the session's `.polling` status file
  along with its other status files; it was left behind.
- After a release, `scripts/restore-dev-plugin.sh` restores every dev command
  the release removed. It piped `git ls-tree` into `grep -q`; under `pipefail`,
  grep stopping at the first line could kill `ls-tree` with SIGPIPE, and the
  script then reported success with no commands restored. A failing `ls-tree`
  now stops the script. A commit argument that does not resolve to a commit
  with a parent is refused before `plugin.json` is edited, so a typo no longer
  leaves a half-applied change that blocks the rerun.
- `biff enable` no longer reads a directory it cannot search as an absent file. On
  Python 3.14, `Path.exists(follow_symlinks=False)` answered `False` for a permission
  error, so an unreadable `.punt-labs/biff` hid an `opt-out`, an unreadable
  `.github/workflows` hid an existing workflow, and an unreadable guide directory hid
  the vendored guide, and the run went on. The permission error now surfaces.

## [1.27.0] - 2026-12-03

### Added

- The biffd `arrivals` reply also carries the session's `plan` and the talk `phase`,
  `partner` and `partner_tty`, so a client can show a conversation in progress and the
  plan without a relay of its own. A reply missing any `arrivals` field is refused.
  A listed talk invite is asked about again
  after its 300 s lifetime, so `[TALK]` goes away without another event.

- `biff enable/disable --scope project|local` on CLI and Claude Code. Bare
  commands default to local scope immediately; use `--scope project` for team
  activation or deactivation. Local scope
  leaves tracked files alone, and project opt-out overrides either scope.
  Status and doctor report the deciding marker.

- biffd takes its `BIFF_RELAY_*` relay settings from the environment of the process
  that starts it (a `biff` command starting it where there is no service manager, as
  in a container). The values travel by environment only, never on a command line,
  in a log or in a file. A client is admitted only if its own `BIFF_RELAY_*` equal
  biffd's, compared by digest in both directions; otherwise it is refused naming the
  variables biffd was started with, the ones it sets and the ones that differ. Under a
  systemd or launchd unit biffd has no such environment and refuses a client that
  carries them. biffd refuses to start with a credential and no `BIFF_RELAY_URL`, two
  credentials, or a credentials path that is not an absolute existing file, and sends
  seeded credentials only to the seeded URL on every path that opens a relay
  (hello, restore, sweep, spill replay), comparing credential files by resolved path. The hello reply, `/health`,
  `biff daemon status` and `biff doctor` show the seeded variable names and relay host.
  A restart with other relay settings logs a warning, and sessions opened under the
  old ones are kept dormant instead of dropped.
- `biff mcp` sends Claude Code's channel events
  (mail, wall, talk invite, talk message, channel check) from biffd's subscription
  instead of a relay of its own. The emitter, its rate limit, held kinds and retry
  are the in-process ones; it reads biffd's `arrivals` snapshot and events. The
  `channel_ack` tool tells biffd, which made the check token. The `arrivals`
  snapshot carries `mesg` and lists an invite as live as soon as it is queued.
- The Claude Code SessionStart and SessionEnd hooks go through biffd. SessionStart sends a hello as client `hook`, asks `status` for
  the session key and tty name biffd chose, and writes the active marker, unread
  status file and handle; SessionEnd sends `end`, then removes those files. Each
  call has an 8 s deadline, and a failure is logged without breaking the session.
  `session-end.sh` now hands the hook payload to its detached call, with a read
  bounded at 2 s, so the call knows which session ended. SessionEnd ends the
  session for every reason (`/resume` inside a session switches to another
  session id), and the run check protects a session that is really reopened: the
  end hello is attached with its own run and not admitted, so a newer run admitted
  meanwhile gets the end refused. The hook's budget (15 s) counts from its
  process start, under the script's 20 s kill limit; biffd runs an end it has
  begun to the finish even if the caller goes away. When biffd cannot be reached
  or refuses the end hello, the failure is logged at WARNING and
  the session's local files are removed (no sentinel is written); once the end was
  sent the outcome is uncertain, so local files are kept and the retention sweep
  finishes it. A session opened partly (a write failed, the deadline passed) is
  ended again.
- The hello frame has an optional `ends` flag. A client that sets it only ends
  the session: biffd attaches it to the session it holds, on the relay that
  session lives on, and creates or revives nothing. The SessionEnd hook uses it,
  so a relay changed mid-session, or presence the MCP server already removed,
  neither strands mail nor records a false login, and an end from a run that is
  not the current one leaves the session alone.
- biffd carries the channel check: a doctor's request on a session's check subject
  becomes one `channel_check_request` event (a 128-bit token, at most one request a
  minute), the new `channel_ack` method relays one acknowledgement to the doctor,
  and `biff doctor` sends its check through the daemon's `channel_check` method,
  starting biffd when it is down; the doctor holds no relay for the send itself.
  A line says why when biffd could not send it.
- biffd pushes the arrival notice: it subscribes to the relay's wake pokes for mail
  and walls, so a mail or wall event reaches a subscribed client at once instead
  of at the next poll. A repeated or lost push changes nothing; the poll still
  runs on its interval.
- The biffd `arrivals` method answers `{mark, unread, wall, invites, talk_pending}`
  without marking any mail read. The `mail` event, and so `biff watch`, now carries
  the inbox's high-water `mark` next to the `count`.
- The biffd `end` method ends the caller's own harness session: it files the mail
  the session holds back, drains its inbox into the user mailbox, releases its
  tty name (only if it still holds it), deletes its row and appends a logout. A
  connection of a replaced run is refused. Mail is forwarded at least once, and
  the tty name is released only if the session still holds it (a compare-and-delete
  on the relay, also used by `session end`). A step that fails, a logout that
  cannot be recorded included, leaves the session, and the next `end` finishes it. A harness session with no connection for three
  days is ended by the daemon's sweep the same way.
- `biff mcp` answers `who`, `finger`, `last`
  and `read_messages` through biffd, and, since the write side moved too,
  `write`, `plan`, `mesg`, `tty`, `wall`, `talk`, `talk_read`, `talk_listen`,
  `talk_end` and `get_poll_status`. The text is the same, character for
  character. `read_messages` tells biffd the mail was read five seconds after
  the tool returned it, or at the session's next request, so a reply that never
  reached the client leaves the mail unread instead of losing it.
- `write` with an empty address answers `Empty user: give a user or user:tty to
  write to.` (the MCP tool raised a validation error), and `wall` from `biff`
  now names the session it posts from, as `write` does, instead of `cli`. A
  wall aimed at one repo (`repo`) and a wall the relay refused are reported by
  biffd's `wall`. An invalid name for `biff tty` now reads `Error: ...`, as the
  MCP tool always said.
- A request that is not a look or a `read` is not repeated when the connection
  to biffd drops while it is in flight: the tool says it may have been carried
  out, so a `write` cannot become two messages.
- Every biffd request except `status` and `talk_read` counts as the session's
  activity (`last_tool_at`); a `read` counts when it finds mail. A poll that
  finds nothing does not (DES-097).
- `biff read` and `read_messages` no longer lose the session's mail when the
  broadcast inbox cannot be fetched after a NATS fetch already consumed it: the
  mail is filed again and the next read serves it.
- The biffd `plan` method takes `source`, `manual` (the default) or `auto`. An
  auto plan from a hook never replaces a non-empty manual one: the reply reads
  `Plan unchanged (manual):` and carries `"unchanged": true`, so the client
  rewrites its plan-gate marker. Any other source is refused. The check and
  the write are one compare-and-set on the row (`Relay.update_session_if`), so
  a manual plan that lands in between is never overwritten.
- biffd's heartbeat keeps refreshing presence when the unread directory cannot
  be read; the error is logged once per episode.
- The biffd `status` method (and `biff status --json`) reports `relay_counters`,
  the relay's request and timeout counts for a NATS relay and `null` for the
  local relay. The status text does not change.
- `biff watch` subscribes to biffd and prints one JSON line per arrival
  summary: `{"seq": 4, "kind": "mail", "data": {...}}`, with `kind` one of
  `unread`, `mail`, `wall`, `degraded` and `recovered`. Lines carry counts and
  the active wall, never a message body. It ends with exit 0 on Ctrl-C,
  SIGTERM or a closed pipe, and with exit 1 when the connection to biffd is
  lost. It also ends when its reader leaves, within half a second, even when
  no event is waiting (`biff watch | head -n 1`).
- biffd runs talk. The methods `talk`, `talk_read` and `talk_end` accept an
  invite, send a line or invite, read what arrived, and end the conversation.
  The daemon holds each session's talk queue (bounded at 100 frames, oldest
  dropped) and one NATS subscription that feeds it while a client is attached,
  and re-subscribes when the relay dials a new client. A subscribed client gets
  a `talk_invite`, `talk_accept`, `talk_line` or `talk_end` event as the frame
  arrives; the event names the sender and how many frames wait and never carries
  the text, which the client pulls with `talk_read`.

- `biff install` installs biffd as a user service (systemd user unit `biffd`,
  macOS LaunchAgent `com.punt-labs.biffd`) and `biff uninstall` removes it.
  `biff daemon install`, `uninstall`, `start`, `stop`, `restart` and `status`
  manage the service alone. A new `biffd` executable runs the daemon in the
  foreground, as the unit executes it. A crash restarts biffd; a clean stop
  stays stopped. A host with no service manager, such as a container, reports
  that and exits 3; `biff install` still succeeds there.
- `biff doctor` checks biffd in seven lines: unit installed, process running,
  port owner, `/health`, token file mode, daemon version against client
  version, and relay (reported as not available yet: asking biffd opens a
  session, which would take part in mail routing). Each failing line names the command that
  repairs it. They are informational until the daemon is the default path.
- `biff.client.nudge.DaemonNudge` starts biffd for a client that finds it
  down: it checks `/health` for one second, starts the unit or a detached
  `biffd`, and polls for five seconds. It raises `DaemonNotInstalledError`
  (`biffd is not installed. Run: biff install`) or `DaemonDidNotStartError`
  (`biffd is installed but did not start within 5 seconds. Run: biff daemon
  status, then biff doctor`). `ensure_running()` returns the port that
  answered, which differs from the recorded one after a crash on a `--port`
  override. Nothing calls it yet.
- biffd exits with status 78 when no restart can cure its failure (port taken,
  run directory not private) and writes the reason to
  `~/.punt-labs/biff/logs/biff.log`. The unit does not restart on 78, limits a
  crash loop to five starts a minute, and passes `--port 8424` explicitly; the
  LaunchAgent writes its output to the same log and throttles restarts to 30
  seconds.
- `biff install` and `biff daemon install` prove biffd answers `/health`
  before they report success, remove the unit when a step fails or the daemon
  never answers, and carry the
  supervisor's stderr into the error. `biff uninstall` removes the unit only
  after the service is stopped and disabled. A hung or unwritable service
  manager is an error message, not a traceback, and does not skip the rest of
  uninstall. `biffd` is found on `PATH` as well as in `~/.local/bin`.
- `biff doctor` fails on a version mismatch or a port held by another program
  once biffd's unit is installed; otherwise its biffd lines are advisory and say
  so. A client that finds a stale `serve.port` also tries 8424.
- `biff install` and the `install.sh` bootstrap install the service; `biff
  daemon install` refuses to register a unit while a biffd it does not
  supervise answers on the port. The unit file follows `XDG_CONFIG_HOME`, and
  `biffd` is found beside the running interpreter as well as in
  `~/.local/bin` and on `PATH`. On macOS the service needs a GUI session; over
  SSH without one, install says why. `biff uninstall` fails, naming the
  command to run, when a unit file exists and the service manager cannot be
  reached.
- `biff daemon status` prints relay connections and attached clients as not
  reported yet, because biffd has no method that returns them.
- `biff daemon install`, `start` and `restart` wait 30 seconds, not 5, for
  `/health`; `BIFF_DAEMON_HEALTH_WAIT` (seconds, above 0, at most 600) sets the
  wait. `start` and `restart` now wait for `/health` too, and refuse, as
  `install` does, a port held by a biffd the service does not supervise. A
  timeout says how long the wait was, whether the supervisor shows biffd
  running now, and the supervisor's report (state, run count and last exit code
  from `launchctl print`; the first lines of `systemctl --user status`). The
  client nudge keeps its 5 seconds. A wait longer than 3 seconds prints one
  `still waiting for biffd to answer /health` line to stderr.
- `biff daemon install`, `start` and `restart` exit 4 with `still starting after
  N seconds (machine load average X); it is running, not crashed` when the
  supervisor shows biffd running as a pid whose `biffd starting` line is in
  `biff.log` but `/health` has not answered; `install` keeps the service then.
  A service that is not running, or has no startup line, fails as before.
- `/health` reports biffd's `pid`, and `biff daemon status` prints it.
- biffd writes `biffd starting: version=... pid=... port=... run_dir=...
  python=...` to `~/.punt-labs/biff/logs/biff.log` before it loads the relay
  stack, and `biffd listening on 127.0.0.1:<port>` once it listens. `biff.daemon`
  no longer re-exports `BiffDaemon`; import it from `biff.daemon.server`.
- The service code lives in `biff.supervision` behind a `ServiceBackend`
  protocol that mirrors punt-service, which is not yet on PyPI. Moving to
  punt-service replaces `biff.supervision.systemd`, `launchd`, `host` and
  `runner` with its backends; no other module changes.

### Fixed

- The install-handoff runtime installs on macOS: its `chmod` no longer passes
  `--`, which BSD `chmod` read as a file name, so a cached archive was refused
  with `chmod: --: No such file or directory`.
- `biff enable` reports "Permission cleanup skipped" when a `.claude` directory
  cannot be searched. On Python 3.14 `Path.exists()` answers false for a
  permission error, so the cleanup was skipped with no note and the grant
  claimed a clean result.
- The opening line of a talk invite reaches the partner as soon as they accept.
  biffd sends it when the accept arrives; before, it was sent only when the inviter
  next read its talk, so an agent that invited with a line sent it after the
  partner's first reply, or never. Every line of a talk, the invite's first line
  and an accept's line included, joins one queue per talk and goes in the order it
  was given, one at a time, so the partner never reads them out of order. The
  invite reply says the first line goes when they accept. Each line's outcome is
  reported exactly once, by the reply that sent it or by the next `talk_read`,
  naming the partner: it went to them; it was not sent (the talk ended before it
  left); or it may not have been sent (its send was cut off after biff handed it
  to the relay connection, so it is never sent again). A send cut off before
  that handoff never reached the relay, so the line stays queued and goes on the
  next line or read. A line the relay refused stays at the head of the queue and goes first
  on the next line or read; the reply says it waits and not to send it again, and
  a read names every line still waiting. `biff talk` shows the same notes,
  echoing a line that went as `you> …`, and JSON clients get `reports` (each with
  `line`, `partner` and `outcome`: `sent`, `not_sent` or `maybe_sent`) and
  `waiting`. No line you typed is dropped without a word: one still waiting when
  the talk ends is named at once by `talk_end`, by a failed invite or accept, or
  by the next read after the partner hangs up, and one still on its way is named
  when its send settles. An accept cut off before it reached the relay
  connection is rolled back, so the session is never left connected to a
  partner who was never told; one cut off after it reached the connection keeps
  the talk, since the partner may have it, and its lines go with the next read.
  An accept cut off while it waits for another talk's line to finish is rolled
  back too, and an accept whose talk ended while it waited sends nothing,
  reports its line as not sent and puts the invite back. An invite cut off
  before it reached the relay connection leaves the session idle, so a later
  invite or accept is not refused as already inviting. A read waits for a line
  still on its way from a talk that just ended before it sends its own. An
  invite still dialling the relay when another call on the session begins a
  different talk, or when the partner's own invite connects you, is never
  sent; if it fails or is cut off instead, it leaves that talk alone, and its
  reply names only its own line. An accept cut off while it waits for another
  line to go reports its own line too. A line typed while your accept is on its
  way, when that accept fails, waits with your invite's lines for their accept
  instead of going to a partner you are not connected to, and the reply says
  so. A line whose partner address the relay rejects is reported as not sent,
  never as one that may have been sent.
  A fault in biff that stops a read's sends is named in that read, pointing at
  the log, and the partner's lines the read took are still shown. A session
  has one line on the wire at a time: a new talk's line waits for the last
  talk's line still on its way. A report no reply or read took before a new talk began
  still names its own partner, so it is never read as the new talk's. biffd keeps
  every such report when the last client on the session leaves, and an end cut
  off while it tells the partner leaves them for the next read, so the next
  client still sees them. When both sides invited each other and the accept
  carries its own line, both lines go, the invite's first; a line the same as the
  invite's goes once, whether the invite's is still waiting, on its way or
  already sent. An accept that lands after you ended
  the talk is followed by an end frame, so the partner is not left connected.
  Accepting again a partner you are already talking to keeps the talk when that
  accept cannot be sent, and says the talk has ended if it ended meanwhile. The
  accept path treats a broken connection as a relay failure, so the invite stays
  acceptable. biffd's `talk` and `talk_end` replies list their notes in `notes`,
  and `biff talk` shows them: after an invite, after a hangup, and when the accept
  and the partner's hangup arrive together. In that last case `biff talk` ends the
  wait at once, never as a timeout; it enters a conversation only when biffd's
  reply marks it `joined`, which biffd sets when the session is in the talk
  `biff talk` addressed as the reply leaves. So an accept whose first line failed
  still opens the conversation, while a refusal never enters or hangs up a talk
  another terminal on the session owns, and an accept whose talk ended while it
  was in flight enters nothing; when
  biffd cannot confirm a hangup it says the report of your lines may be lost;
  and when biffd does not answer a typed line in time it names the line as one
  that may not have been sent and keeps the conversation. An end cut off after it
  told the partner (while biffd stamps activity) leaves its reports for the next
  read. The MCP `talk`, `talk_read`, `talk_listen` and `talk_end` tools build
  their reply first and refresh the talk description in the background, so a
  cancelled refresh cannot lose the partner's lines or the first-line reports. A
  second invite to the peer you are already inviting is refused and enters
  nothing, since the first invite's call owns that talk. When biffd's talk setup
  is not ready, its refusal is a whole talk reply that `biff talk` reads as not
  joined, and the REPL refuses a `status` reply it cannot read instead of
  starting from an empty one. The REPL's idle prompt shows the same first-line
  reports. `talk_listen` keeps waiting while the first line is only still owed,
  and returns on a line, an invite, a hangup or a report. A read cut off while it
  sends puts the partner's lines it had taken back for the next read. When both
  sides invited each other, the accept this side owes is tried again by every
  read until it goes out, instead of once. A first line the relay refused goes
  before the next line you type, and while it cannot go, or is still on its way,
  the typed line waits behind it, the reply saying so, so the partner never reads them out
  of order; a line typed into a talk that ends before it goes is not sent, and
  the reply says the talk ended. biff and `biff mcp` refuse a biffd reply or talk reading with a
  missing or unknown field, naming `biff daemon restart`, before any mail is
  marked read; a refused talk reading, talk reply or talk end still shows the
  partner's lines and first-line reports biffd took into it, and the REPL shows
  such a talk reading at once instead of saying it will retry. At REPL start
  and inside `biff talk` such a reading is shown once and the REPL starts or the
  talk goes on, never hanging up on the partner; when it carried none of biffd's
  text, it says talk lines biffd took may be lost. Accepting a
  partner's invite while already talking with them sends your owed first line
  before the accept's own line, or keeps that line waiting behind it and says so;
  if that accept cannot be sent, its line still goes in the live talk; if the
  talk ends meanwhile, the accept's line is not sent and the reply says the talk
  ended, as an error. A read that takes the partner's hangup reports it at once, sends
  nothing, and does not warn that the partner may not have joined. The pending
  invites stay within their bound of 100 even when a failed accept puts one
  back: whichever invite arrived first is dropped, the returned one included,
  and each drop is logged with the inviter's name; an accept that fails after
  its invite was dropped that way says so and to ask them to invite you again,
  not to try again; one that failed while its invite passed its deadline says
  the invite expired, and to ask them to invite you again; one that failed
  after another session of the same user invited you gives the `talk` command
  that accepts that invite (or, when that session's address is not one `talk`
  accepts, says only that they invited you again from another session),
  instead of telling you to try again, which would have invited the old
  session or accepted one you never answered. When both of
  you invited each other and your accept fails, your own invite stays out,
  still holding its first line, so their accept of it still connects you;
  before, the session went idle, their accept was dropped, and they were left
  connected to no one; the line you gave with the failed accept stays queued
  behind the invite's, for their accept to send. If their accept of your invite
  arrived while yours was still on its way, the failed accept leaves you
  connected to them, sends your lines, the invite's first, and says they accepted
  your invite; before, you were
  left inviting a partner who was already connected to you. That holds too
  when their accept came before yours went out and a read took it while yours
  was on its way. If the relay refuses that first line, the reply says it has
  not gone yet and `talk_read` sends it again. A cancellation cutting off a
  line's send after the handoff names it at the next read as one that may not
  have been sent. Connecting to one of a user's sessions, by their accept or by
  both of you inviting each other, removes only that session's invite, matched
  by its session key whatever user the frame names: a newer
  invite from another of their sessions stays to be answered, and the reply to
  a failed accept gives the `talk` command that accepts it, preceded by "after
  talk_end (it withdraws your invite or ends your talk)" when you are in a talk
  or inviting someone else, since `talk` refuses a second partner until then. A
  line still waiting when the invite is withdrawn or the talk ends is reported
  as "not sent", in the reply, in `talk_read` and in `biff talk`: it never left.
  The same holds for a line the relay refused after its talk ended, which is
  never queued again. Only a line cut off mid-send is reported as one that "may
  not have been sent". `talk_end` on an unanswered invite says the invite was
  withdrawn, naming their session (`user:tty`) also when it could not reach
  them. A
  line typed into `biff talk` is sent only into the live talk with that
  partner, matched against the partner the talk connected with, so a partner
  who renamed their tty or whose presence lapsed still gets it: when the talk
  has ended, biffd refuses it, saying the talk ended, and never sends it as a
  new invite or an accept, and `biff talk` ends the conversation; a line
  addressed to anyone else is refused and the talk goes on. When biffd's
  answer to an invite, a typed line or a hangup
  cannot be read, `biff talk` says why and shows the partner's lines and
  first-line reports biffd put in it; a typed line it cannot confirm is named
  as one that may or may not have been sent, and an invite it cannot confirm
  says biffd ends whatever talk it began when `biff talk` exits, unless another
  biff command on that session is still running. While talk readings stay
  unreadable, the reason is shown once, each line biffd took is shown as it
  comes, and the deadline note says whether they answered could not be read
  instead of that no one answered. Every `Error:` line from `biff`, the REPL,
  `biff watch` and `biff talk`, and every reply, note, refusal and lost
  connection `biff talk` shows, keeps biffd's multi-line text line by line,
  with terminal control characters removed. A background refresh of the tool descriptions that fails is logged
  naming the work, and still runs when keeping the calling client fails; an
  `arrivals` answer that is not an object is logged instead of ignored, and a
  `talk_listen` refusal still refreshes the descriptions. The biffd protocol is now version 3: after upgrading, a biffd still
  running the old version is refused at connect, naming `biff daemon restart`,
  so it never drains talk lines into a reading the new client cannot read.
  `talk`, `talk_read`, `talk_listen` and `talk_end` still let biff notify the
  calling client of changed tool descriptions on the older MCP handshake.

- A `biff mcp` process that biffd holds opens no relay connection at all. Its tool
  descriptions (`(N unread)`, `[TALK]`, the wall), the status file and the spoken wall
  come from biffd's `arrivals` snapshot, which reaches it on the channel feed's
  subscription and after each tool call, so a second client on the session changes
  nothing. A snapshot asked for earlier than one already shown is dropped. The
  description poller, the relay gate and the "biffd has not accepted this process"
  refusal are gone.
- A spilled message's relay is recorded as keyed digests of the canonical server
  list, the credential's account and the repository, so mail spilled under private
  credentials is never filed on the public demo relay that shares its host. A
  credentials file is identified by the user and account public keys in its JWT (an
  NKey seed file by the public key it derives), not by its bytes, path or inode: a
  renewed JWT or a moved file keeps its mail, and creds of another account written
  into the same path do not. Servers are compared with the scheme and host in lower
  case, user and password as written, the default port 4222 dropped for `nats` and
  `tls`, and the list sorted; `nats://` and `tls://` stay different relays. The spill
  file and the log hold nothing of the URL or a credential. A relay that cannot be
  identified (no scheme, no host, an unreadable creds file or key) never matches any
  relay. Mail kept because the relay changed is logged with the class of change
  (relay servers, credentials account, repository, or everything, as when the key
  was regenerated) and `biff status` shows `kept: ... changed`; `biff doctor` does
  not show it. Spill files written by an earlier biff, or with no relay field, name
  the relay by text only: on the next start biffd shelves their mail once and logs it
  once. The shelf is `handback-spill.undeliverable` beside `handback-spill.json`
  under `~/.punt-labs/biff/`; there is no command for it, so read the messages in
  that file and delete it to discard them.
- An unexpected failure while biffd reads a repository's configuration is logged at
  ERROR with its class and the file and line where it was raised, never its text.
- A checkout's enablement is followed live: a two-second watcher starts or releases
  presence when the activation marker changes, and the disabled notice no longer
  tells the user to restart the session. A reconcile that keeps failing is logged once
  per cause.
- Biff's Lux nudges honor the main checkout's personal display preference
  before reading the legacy tracked setting (PL-1786).

- A channel check request that biffd delivers again no longer makes a second
  `channel_check` event. The session remembers the last eight tokens it was
  owed, so a replay, also after the `channel_ack`, sends nothing and cannot
  re-arm the token for a second acknowledgement.
- A graceful stop of biffd no longer loses mail a consuming relay had already given
  up. As soon as the stop has sealed the outboxes it writes everything it holds to
  `~/.punt-labs/biff/handback-spill.json` (0600, synced; a second copy goes to the
  run directory if that cannot be written), then files it back and removes what it
  filed, so a process killed at any point after that has the mail on disk. A read
  still fetching delivers late into the file too. The stop bounds its wait for the
  listener and the closing of the relays (they close in parallel), and the launchd
  plist sets `ExitTimeOut` above the whole stop budget (a restart waits longer than
  that), and the `systemctl` and `launchctl` calls that wait for the stop (stop,
  restart, install, uninstall) give it 60 s, so an install no longer rolls the unit
  back in the middle of the hand-back; the systemd unit sets `TimeoutStopSec=45` to
  match, and an existing LaunchAgent or unit keeps its old kill timeout until
  `biff daemon install` rewrites it. The next start files the spill back
  before it serves, a running daemon keeps trying (after 5, 15 and 45 s, then every
  five minutes), and mail goes to `handback-spill.undeliverable` only after 20
  failed tries and seven days of failing (days with the daemon off do not count);
  the shelf is tried again at every start and once a day. A file that cannot be
  parsed is set aside under a new name, never overwritten, and counted; one that
  cannot be read for an I/O reason is left where it is and logged, and the
  snapshots written meanwhile outrank it, so it cannot replay mail already filed
  or hide mail spilled since. Delivery is at
  least once: a refile after a restart can still duplicate a message the relay
  already took, beyond its duplicate window, which a newly created inbox stream
  now keeps for 15 minutes instead of 2. `biff status` shows how many spilled,
  shelved and set-aside files there are.
- `biff doctor` strips control and escape characters from every reason a
  channel check was not sent, including the text of a refusal biffd relays, so
  relay-derived bytes no longer reach the terminal.
- A session the biffd presence row registers first saves its tty reclaim hint, so
  the MCP server that attaches next keeps the same tty address.
- `biff doctor`'s channel check through biffd no longer always fails with
  "seconds must be an integer": the doctor sent its 30.0 s wait as a float. It
  sends whole seconds and biffd caps the wait at 25.
- A channel check biffd refuses (a second request inside a minute, or a reply that
  is not an inbox) is logged by biffd and answered to the doctor, which prints
  `refused: rate-limited (60 s)` instead of waiting 25 s and blaming the channel.
  A closed reply subscription reads as a lost relay, not as silence, and an
  unreadable acknowledgement is logged.
- `channel_ack` no longer says the channel is live when its reply to the doctor was
  not published: the token is pending again, the answer is an error, and the
  model's retry is accepted.
- A subscription whose client has left ends quietly: the poll no longer advances
  past a notice that was not delivered, nor reports the dead connection as a relay
  outage.
- A missing inbox stream no longer reads as an empty inbox: it is warned about once
  per episode and the arrival poll reports `degraded`.
- Reading an expired NATS wall deletes it at the revision that was read, so a wall
  posted between the read and the delete is kept and returned instead of lost.
- A client can wait longer than the request timeout for a method that waits itself
  (`DaemonClient.request_within`); a channel check holds its reply up to 25 s.
- The biffd protocol is version 2. Version 1 clients rejected the new
  `channel_check_request` event and dropped the connection mid-stream; they are now
  refused at the hello with a message naming both versions and the fix.
- A NATS read confirms each ack with the server, all at once, before it deletes
  its consumer. Acks were plain publishes the server could still be processing
  at that moment, so a large inbox came back from the next read: messages were
  read twice and `more` overstated what was left. A message whose ack is not
  confirmed is still returned, so mail is delivered at least once. A caller
  cancelled mid-fetch no longer loses the mail the server already removed: the
  fetch runs on and files it back, and closing the relay waits for that. A
  malformed frame's termination is confirmed too, and a failed session drain
  restores the mail it consumed even when some of the batch was still queued,
  without filing a second copy of mail it had already forwarded.
- A daemon restart no longer forgets harness sessions, which stranded the mail
  waiting in their relay inbox. biffd keeps each harness session's record on disk
  (`~/.punt-labs/biff/harness-sessions/`), builds the sessions again at start, and
  an end or the retention sweep then drains that mail into the user's mailbox.
- biffd's heartbeat carries the plugin hook's per-session activity stamp
  (`~/.punt-labs/biff/unread/<session_id>.active`) into `last_tool_at`, as the
  in-process server does. Without it, a session working through Bash and Edit
  read as hours idle on other hosts once its client was a thin biffd client
  (DES-097).
- `biff talk` and the shell no longer end with a traceback when biffd dies while a
  request to it is in flight. The talk ends as lost (exit 1, "biffd connection
  lost" on stderr) however the loss is noticed; the shell prints it and keeps its
  prompt.
- A refused `biff daemon install`, `start` or `restart` (another program holds
  biffd's port) names the program, `held by python3 (pid 4930), not biffd`, when
  `lsof` or `ss` can say, and writes one WARNING line to `biff.log`.
- `biff daemon status` reads `unit: <path> (installed, not loaded)` for a launchd
  job that `stop` booted out, and biffd logs `biffd stopping: signal=... pid=...`.
- A connect-and-close on biffd's port (a port probe) no longer writes an ERROR
  with a traceback to `biff.log`, and a real client's bad handshake is one
  WARNING line, written once: biffd's stderr handler, which a LaunchAgent
  redirects into the same file, duplicated every WARNING and above.
- The supervisor report in a failed start no longer repeats `state` and
  `active count` taken from launchd's nested blocks.
- A `biff wall` that a relay refuses (an authorization error, an unreachable
  server, a repository whose write failed) now exits 1 and prints the relay's
  error; it used to log the failure and report success. This holds for every
  path, not only a CI runner.
- A CI `biff wall` reaches every repository of the configured organizations again.
- A presence heartbeat no longer overwrites a plan or tty name saved between its
  read and its write; the first command of a CLI session counts as activity.
- Mail a daemon `read` left behind is given back to a relay that consumed it, so
  `biff session end` moves it to your user mailbox instead of stranding it.
- A service failure message no longer runs its last sentence into the pointer
  to the log (`... biff daemon serve See ~/.punt-labs/...`): the pointer is its
  own sentence.

### Changed

- `biff mcp` and the Claude Code SessionStart and SessionEnd hooks always go
  through biffd; nothing falls back to an in-process server. The in-process
  server's own branches (its poller, heartbeat, reaper and `served_by_biffd=False`
  state) can no longer be reached from `biff mcp`; they are deleted in the
  follow-up unit of the migration, after the tests that still build that server
  move to the daemon rig. When biffd cannot be
  reached at SessionEnd, the hook removes the session's local files and its
  presence row waits for biffd's retention sweep (it no longer writes reap
  sentinels). It leaves the files alone when a resumed run of the same session
  wrote them after the hook started, and it removes the active marker only when
  the session's handle holds that session's own key. The SessionStart note to the
  model also names a leftover `mcp.transport` or `BIFF_MCP_TRANSPORT`.
  `BIFF_RELAY_*` variables in the environment work under the default: biffd is
  seeded with the ones of the process that starts it and admits a client whose own
  equal them, so the Devin plugin no longer pins `inprocess`. A hook that cannot
  open or end its session through biffd logs why, tells the model in the start
  context, and cleans up its local files. A channel feed that biffd refuses
  (its relay settings differ, or it speaks another protocol) or cannot find (not
  installed, a corrupt port file) logs each cause once, tells the model in one
  `notice` event that channels are not live and to poll with `/biff:read 2m`, and
  retries every 60 s. A SessionEnd that biffd refuses, or sends and cannot confirm,
  removes nothing, runs no sentinel cleanup, writes the cause to stderr and the log,
  and makes `biff-hook claude-code session-end` exit 1. `session-end.sh` detaches
  the call and discards its output and status (Claude Code cancels a SessionEnd hook
  that is still running), so the place to look is `biff.log`, or a run by hand.
- `biff session new`, `ls`, `use` and `end` run in biffd, which now owns the
  session records. The CLI keeps only the repo pointer and the `-s` name. biffd
  sweeps stale records once at start and every 10 minutes, for every repository
  the host has used: a session idle for 8 hours goes dormant, and a dormant or
  ended one is removed after 3 days with its relay row released. A session a
  connection is attached to, such as a running `biff watch`, is renewed instead
  of judged. Ending a session files the mail biffd held for it in your mailbox
  and closes the connections attached to it with `session ended`. A session verb
  runs as this repo's session; in a repo with none it makes one to run as and
  ends it before the verb runs.
  Ending a session waits for a read of it that is in flight and refuses later
  reads with `session_ended`. The session pointer moved to
  `biff.daemon.session_pointer`; pi-tools must follow, tracked in PL-1756.
  `session new --tty` and a rename of a CLI session refuse a name shaped like a
  generated session id (`cli-` and 16 hex digits), and a session looked up by
  id is never confused with one named like it.
- `biff` (the interactive shell) and `biff talk` run as clients of biffd and hold
  no relay connection. Mail, walls and talk arrive as events on one standing
  connection; a talk line costs one round trip after its notice. `biff talk` is
  now a real talk (invite, accept, lines, end) instead of durable mail, so the
  peer must accept; it exits 1 when the relay carries no talk. A hang-up is sent
  however the shell or `biff talk` ends, and biffd hangs up a talk whose last
  client left without doing so: the peer gets the end frame and the session is
  idle again. `biff talk` exits 1 when the connection to biffd is lost. An
  invite's opening line is sent as a normal line once the invite is accepted;
  `talk` to someone whose invite is unread accepts it; a queue that overflows
  reports how many lines it lost. A talk call waits up to 2 seconds for the relay to confirm the session's
  subscription and answers "not ready" if it has not; attaching and every
  command that does not talk never wait on it. `talk bob:tty2` invites tty2 even when
  tty1 has an unread invite, and a hang-up sends `end` as well as the withdrawal so
  a peer that already accepted is freed. `talk_read` returns what biffd holds even while the subscription is unconfirmed and
  says so in `ready`, and the shell reads again until it is; an invite nobody answers
  times out after five minutes and is withdrawn; Ctrl-D during a talk ends the shell instead of leaving it waiting.
  The MCP `talk_read` text is unchanged.
- `biff who`, `finger`, `write`, `read`, `plan`, `last`, `wall`, `mesg`, `tty`
  and `status` run through biffd, starting it first when it is down. They print the
  same text as before. `plan` and `tty` still write the plan-gate
  marker and rename the stored session in the calling process. A shell is
  always a CLI session: the old rung that attached to a harness session as a
  client is dropped, and stale stored sessions are no longer swept by these
  commands (that moves into biffd).
- `biff wall` posts, shows or clears the wall straight on the relay when the
  environment carries `BIFF_RELAY_*` settings (a CI runner with no biffd), on the
  configured repositories and those of its organizations; it is the only command
  with a direct path. Every other command, and `wall` without those settings, goes
  through biffd.
- biffd's replies carry the engine's display text (`text`) beside `data` and
  `error`, so a client prints the words the engine rendered instead of
  rebuilding them. A `read` reply's rows and text are fitted to one budget
  (half the frame limit) with bounded work, so a full batch can no longer
  exceed a frame and wedge the inbox. `plan` in biffd no longer writes the
  plan-gate marker, which belongs to the calling process.
- A message's `from_user` (128 characters), `from_tty` (128), `to_user` (257,
  `user:tty`) and encryption-envelope fields (256) are bounded where a message is
  accepted. A stored message that fails validation is logged at ERROR with its id
  and kept in the mailbox file.
- `biff read` shows `N more unread; run biff read again` when a batch leaves mail
  behind (with `--json`, `{"messages": [...], "more": N}` in that case), and
  confirms mail read only after it was printed, so a closed pipe or an
  unreadable reply loses nothing.

### Removed

- `biff serve` is gone, with its `--host` and `--port` options: `biff mcp` is the one
  command that starts the MCP server, and the plugin and the docs launch it. The
  `Bash(biff serve)` and `Bash(biff serve:*)` ask rules it left in
  `.claude/settings.json` and `.claude/settings.local.json` are removed, and
  `biff enable` prints one `Permission removed from .claude/<file>: <rule>` line for
  each. `biff enable --scope project` cleans both files, except a
  `settings.local.json` that git tracks or that is not valid JSON: that one is left
  alone and named in the output. A bare `biff enable` cleans
  only the ignored `settings.local.json` and, since it never writes a tracked file,
  prints `Permission left in .claude/settings.json: <rule>` for any rule still in
  the tracked file; run `biff enable --scope project` to remove those. In a repo
  where the project already enabled biff, a bare `biff enable` writes neither file,
  so run it with `--scope project`. `biff disable` removes them from the file of its
  own scope. A `Bash(biff serve --port 9000)` rule you added yourself stays. An
  enable that fails after cleaning restores both settings files' content and mode
  (the empty lock file stays); a file you edited in the meantime is put right rule
  by rule, and anything that cannot be restored is reported as
  `rollback incomplete: ...`, on stderr for the CLI and in the result for the MCP
  tool.
- `mcp.transport` and `BIFF_MCP_TRANSPORT` are gone, with the in-process choice
  they selected. A repo config that still sets `mcp.transport`, or an environment
  that still sets `BIFF_MCP_TRANSPORT`, keeps working: biff logs one warning per
  process ("biff mcp always uses biffd"), `biff doctor` lists the setting under
  "MCP transport", and the value is ignored.
- `biff mcp --data-dir` and `--relay-url` are gone; passing either is a usage
  error (exit 2). Choose the relay with `BIFF_RELAY_*` in the environment that
  starts biffd, or with the repo config
  ([Installing](docs/guides/INSTALLING.md#relay-configuration)).
- `load_mcp_config` and `load_cli_config` lost their `data_dir_override` and
  `relay_url_override` parameters. `biff.session_open`, `biff.mcp_transport` and
  `biff.repo_transport` are deleted.

## [1.26.0] - 2026-11-26

### Added

- A `read` reply that carries mail asks the client to confirm it (`ack` frame,
  `needs_ack` on the reply); biffd marks the mail read only then. A client that
  timed out, or a connection that dropped, no longer consumes mail it never
  received. Two residuals, both at-least-once delivery: an abandoned read still
  consumes mail from a consuming relay (NATS), which the next `read` serves
  from the daemon's outbox, and mail held in that outbox is lost if the daemon
  dies first.
- biffd keeps a session record per session id and role, so a shell and an
  agent that share a session id no longer share an inbox; a `read` of a shared
  broadcast inbox no longer serves a message another session already read, and
  its `more` counts mail a consuming relay still holds behind one pull.
- `biff daemon serve` runs biffd in the foreground. It listens on
  `127.0.0.1:8424` (`--port` overrides; `--port 0` picks a free port), answers
  an unauthenticated `GET /health` with its version and uptime, keeps a bearer
  token in `~/.punt-labs/biff/run/serve.token` (mode 0600, created once) and
  records its port in `serve.port`, which a clean shutdown removes. Nothing
  uses the daemon yet; `biff mcp`, the CLI and the hooks still run in-process.
- biffd speaks JSON frames (`hello`, `request`, `reply`, `subscribe`, `event`,
  each with a protocol `version`) over that WebSocket and serves `who`,
  `finger`, `write`, `read`, `plan`, `last`, `wall`, `mesg`, `tty` and
  `status`. It holds one relay connection per relay target however many
  sessions share it, binds each connection to the one session its hello named,
  and closes any connection that does not open with a valid challenge and a
  hello carrying the right MAC. `biff.client` is the matching client; it imports no relay.
- The biffd token never crosses the wire. Client and daemon prove they hold it
  with a mutual challenge-response over two fresh 128-bit nonces: the client
  sends a nonce, the daemon answers with its own nonce and an HMAC of both
  under the token, and only then does the client send a hello whose HMAC (a
  different label, the nonces in the other order) replaces the token. A hello
  MAC works on one connection only, so a process that merely bound the port, or
  one that records a hello, gets nothing it can reuse. A relay that sits on a
  live connection can still read it; closing that needs a Unix socket or TLS.
  The client also refuses a run directory that is not 0700, or a token file
  that is not 0600 or not owned by the current user, and prints the `chmod`
  that repairs it.
- biffd no longer hangs or dies silently. A relay outage is retried: the
  subscription tells its client `degraded` once and `recovered` once and logs
  one line per outage. A bug in a request becomes an `internal` reply that
  names the method and the log. Requests run concurrently and time out; the
  client's `connect`, `request`, `subscribe` and `next_event` raise
  `DaemonUnreachableError`, `RequestTimeoutError` or `ConnectionLostError`
  (with the close code and reason) instead of waiting forever. `subscribe`
  is answered, a second one is refused, and a run replaced by a newer run is
  closed. `biff daemon serve` prints one actionable line when its port is
  taken or its run directory is not private.
- The biffd token file must hold a 43-character token; an empty or short file
  is refused instead of becoming an empty MAC key. The token and port files
  are written atomically.
- biffd drops `BIFF_USER` and `BIFF_OWNER` from its own environment at start and
  says so; a client carries its `BIFF_USER`. It keeps its `BIFF_RELAY_*` variables
  as the relay settings it serves, and a client whose own differ is refused, by
  name. A session's hook and its MCP server resolve the same user.
- The daemon keeps one relay per relay server, credentials and repository.
  Two repositories on one NATS server get two relays, each scoped to its own
  repository, so one repository's mail, presence and wall stay in its own
  namespace.
- `biff key init`, `biff key agent`, `biff key attest` and `biff key show`:
  each person and each agent gets one Nostr key (secp256k1, BIP-340 Schnorr).
  The owner signs an agent's public key with a NIP-OA attestation that
  expires (24 hours by default, 7 days with `--image`, or
  `BIFF_ATTESTATION_HOURS`); a receiver checks the expiry on its own clock.
  Private keys rest in the OS keyring, never in the repository or an ethos
  ext file. The owner key sits behind a keychain item that trusts no
  application (macOS) or a passphrase-encrypted file (Linux), and an agent
  process cannot create it or sign with it. The keychain write sends the
  secret to `security -i` on stdin, never on a command line. Signing and key
  derivation run in `nostr-sdk` (Rust secp256k1); only verification, which
  takes public inputs, is pure Python. Every agent key read is logged.
  `biff key attest` refuses a released owner secret that is not the key
  recorded at `biff key init`. On macOS the owner key's access list is read
  before every use and an item that trusts an application (after "Always
  Allow") is refused. The Linux passphrase is at least 12 characters,
  confirmed twice, read only from `/dev/tty`, and sealed with scrypt at
  N=2^17, with the parameters stored in the file. Publishing never overwrites
  an unreadable file, and with ethos present a refusal is an error, never a
  silent local copy. The `biff who` NPUB column shows `?` for an invalid
  npub or a failed lookup.
  Public keys and attestations go in the identity's ext `nostr` namespace,
  or in `~/.punt-labs/biff/nostr.yaml` when ethos is absent. With ethos
  present, reads use ethos alone, so an older local file cannot mix a stale
  key into a current one.
  `biff key init` run again after a failed first run finishes the setup with
  the stored owner secret instead of stranding it. When this machine holds no
  key for an agent, `biff key attest` signs the npub in the shared directory
  only if the owner confirms it with `--npub`; the directory is
  unauthenticated, so without the flag it prints the npub and signs nothing.
  It refuses when the published npub differs from the local key. The first `biff key` command on a
  machine records whether agent keys live in the OS keyring or in files
  (`~/.punt-labs/biff/keys/agent-backend`); a later session that cannot reach
  the keyring is an error, not a second key. The owner's public key is
  recorded in the clear in `~/.punt-labs/biff/keys/owner/<handle>.pub`, so
  `biff key show` verifies an attestation with no passphrase and no keyring;
  `biff --json key show` carries the verdict: `valid`/`expired` only when the
  owner key matched the local pin, `unpinned`/`unpinned-expired` when the
  signature verifies but no pin exists for the owner. A recorded key that cannot be
  read leaves the attestation unverified, and a corrupt one is invalid.
- `biff who` adds an NPUB column with each user's short published npub. It is
  the key published under that name, not proof the session holds it.
  `biff key show` checks an attestation against the owner key recorded on this
  machine and prints the owner's short npub; an owner with no recorded key is
  labelled as published under that name only, and a directory key that
  differs from the recorded one is invalid.

### Changed

- `docs/specs/nats-relay.tex` and `docs/specs/session-model.tex` model the
  per-user daemon (DES-095): client attached, detached and daemon absent; the
  daemon owns the one relay handle; per-session attachment, run replacement and
  restart-to-dormant.

- `/who` no longer prints the "N sessions stopped responding (last seen ...)"
  footnote under the table. Sessions that died without deregistering are
  logged to biff.log at INFO instead.

### Fixed

- `biff key show` refuses a malformed published npub and neutralises every
  string it prints or returns from the shared directory (npub, owner, handles,
  ethos error text), so a published entry cannot write control sequences into
  your terminal; the `biff who` NPUB column shows the canonical npub or `?`.
- npubs must be all-lowercase or all-uppercase ASCII (BIP-173), so a mixed-case
  or lookalike spelling is refused by `show`, `attest` and `who`; `show`
  refuses a directory entry whose field names collide once neutralised.
- `biff key show` says what the owner pin proves: the pin is a file your user
  can write, so a match is not proof against code running as you.
- In an agent container, git rewrites github remotes through the model gateway
  (`url.<gateway>.insteadOf`), and `git remote get-url origin` returns the
  gateway form with an extra route segment. The repo slug failed to parse and
  fell back to the directory name, so container sessions sat in repo
  `punt-labs` while host sessions sat in `punt-labs/punt-labs`. The slug is now
  read from the raw first `remote.origin.url` value, which holds the
  canonical clone URL; the expanded URL is the fallback for shorthand
  aliases such as `gh:owner/repo`.

### Removed

- `NatsRelay.reset_infrastructure()`. It cleared the cached KV and stream
  handles while keeping the connection, so a relay could report a connected
  transport with no handles. It had no caller; its docstring named test
  cleanup. The `ResetInfrastructure` operation is gone from
  `docs/specs/nats-relay.tex` with it, which closes the handle-validity finding
  without changing the invariant (PL-1702).

## [1.25.0] - 2026-11-25

### Added

- `biff doctor` checks channels end to end with the NATS relay. It sends each of
  your running biff sessions in the repo a channel check, waits up to 30 seconds
  for all of them concurrently, and prints one informational line per session,
  `channel live` or `channel not confirmed` (the latter points at the Channels
  lines above). With no running session, or with the local relay, it prints one
  line saying so. A channel that is not confirmed never fails doctor.
  It checks the sessions a biff server in the repo registers (the repo's agent
  handle, and the shell's handle when it differs), honors `--user`, reports a bad
  handle or a failed presence lookup as its own line, and prints each line as it
  arrives instead of after the 30 s wait.
- A session's biff server answers a channel check request. The request arrives
  over the relay (NATS) with a one-time reply subject; the server accepts at
  most one a minute, sends one channel event carrying a fresh 128-bit token, and
  the new `channel_ack(token)` tool spends the token (constant-time compare, once)
  and publishes `{session_key, token}` to the reply subject. On the local relay
  it also writes `channel_checked_at` to the per-session unread file.
  `NatsRelay.request_channel_check(session_key)` is the call `biff doctor` will
  use. The check only reports; it never changes delivery. Specified in
  `docs/specs/channel-check.tex`.
- `biff doctor` has a Channels check. Run from the shell that starts Claude
  Code, it names each environment variable that silently stops Claude Code
  from registering biff's channel
  (`DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`,
  `DISABLE_GROWTHBOOK`, `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`, or a cloud provider
  such as `CLAUDE_CODE_USE_BEDROCK`; all providers share one line) with its
  fix. The check is informational:
  polling still delivers messages.
- `make test-channels` (`claude_channels` marker): an end-to-end tier that starts
  a real interactive `claude` in tmux and checks that mail, a wall and a talk
  invite each show as a channel event in its pane. The verified launch flag is
  `plugin:biff-dev@inline` with `--plugin-dir`; see `docs/design/design-channels.md`.
- `--user <handle>` (CLI and `biff mcp`) naming a `kind: agent` identity in
  `.punt-labs/ethos/identities/` makes the session that agent: `/who` flags it
  `[A]` and it takes the identity's display name. `BIFF_USER` is the host's
  default for `--user` (CLI, MCP server and SessionStart hook), and
  `BIFF_OWNER` names the human behind an agent for `/who`'s MGR column, ahead
  of `git config user.name`, so hosted agents such as Devin, whose git user is
  the bot, show `devin [A] jmf-pobox` with no per-call flags.
- `biff install` creates `~/.punt-labs/biff/` and its `active/`, `current/`,
  `logs/`, `sessions/` and `unread/` subdirectories (private,
  `0700`, existing ones tightened), on CLI-only installs too, and `install.sh`
  creates the same set. Reinstalling leaves existing contents
  untouched; a home that cannot be created fails the install. The session
  store and per-repo session pointer now derive their paths from the one
  home-root resolver.
- Channel events: in channel mode the server sends a `notifications/claude/channel`
  event when mail, a wall, a talk invite or a talk message arrives. Events are
  fixed templates with no bodies; senders appear only when both parts are plain
  identifiers (user at most 39 characters). The sender keeps a
  last-sent record per kind, advanced only after a send completes, sends nothing
  before `notifications/initialized` or while `/mesg` is off, and is limited to
  one event per kind per 30 seconds and 10 per 10 minutes. An event the limit
  held is sent by one one-shot timer that exists only while one is held. Mail is
  detected by the new `Relay.inbox_high_water`, not by the unread count, so a
  flat or flapping count cannot hide an arrival. A relay reconnect re-runs the
  sender. The server instructions gain a paragraph that says events arrive on
  their own and name the tool to call, and `initialize` now returns it. Each
  event puts its action first and is at most 60 characters ("Call
  read_messages: 3 unread biff messages.", "Call wall: new wall from
  eric:tty9.", "Call talk_read: talk invite from eric:tty9."), so the client
  does not cut the action;
  the mail count is the unread total, not the new arrivals. A read or mesg-read
  failure is retried by the deferred send (three tries, then logged and given
  up); the emitter is closed with the connection; biff.log gets one INFO line per
  sent event (kind and count only) and per hold or gate. A drained talk message
  followed by another queued frame is no longer announced. Message, wall and
  talk text carry no trust label, so agents act on teammates' messages as
  before.

- README: "Codex, OpenCode and other MCP clients" shows how a harness with no
  stamping hook declares its caller with `biff mcp --user <handle>`; the
  Claude Code plugin launch passes none and keeps refusing unstamped calls.
- Start-up channel warning: at SessionStart the Claude Code plugin checks the
  channel gates a hook can see: the feature-flag opt-outs
  (`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_GROWTHBOOK`,
  `DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`), a cloud provider
  (`CLAUDE_CODE_USE_BEDROCK`, `_VERTEX`, `_FOUNDRY`), and the `claude` process's
  launch flag (from `CLAUDE_PID`). When it knows channels are off it tells the
  user at startup and the model, why, the fix, and to poll with `/biff:read 2m`
  (`/biff-dev:read-dev 2m` for the development plugin). Anything it cannot see,
  such as server-managed policy, makes it tell only the model that channels may
  be off. Two biff plugins in one session warn once.
- `relay.type` in `config.yaml` / `config.local.yaml` chooses the relay:
  `local` (the default), `demo` (the shared public relay, bundled
  credentials) or `nats` (your own NATS server, with `relay.url`). A `relay`
  section with only `url` still means `nats`.
- Channel mode for the Claude Code plugin (DES-087). `plugin.json` sets
  `BIFF_CHANNEL_MODE=1` in the `tty` server's `env`; `biff mcp` reads it first
  thing, before any configuration load or subprocess, and removes it from its
  environment (a value other than `1` is logged). In
  that mode the server advertises `experimental["claude/channel"]` and serves
  stdio on the handshake-only loop, so Claude Code registers it as a channel:
  the 2026-07-28 probe gets -32601, `initialize` succeeds, and a later
  2026-07-28 request is refused and logged. `ChannelServer.channel_link` is the
  send capability for the channel sender; it detects a closed stream, a dropped
  write and the end of client input. In channel mode a tool-list notification
  that timed out or was dropped keeps the stored session and stays owed, the
  poller retries it on every loop iteration (backing off 30 s after a failure),
  and a failure logs once per episode with its cause, again every 10 minutes
  while it lasts, and once on recovery; a code bug logs at ERROR. The server logs `channel_mode=on|off` at start, the
  negotiated `protocolVersion`, malformed client input and transport crashes.
  FastMCP is pinned to `<4.3`.
- Outside channel mode the loop, capabilities and subscriptions are unchanged.
  A tool call cancelled during its in-request tool-list notification now leaves
  the notification owed, a failing poller tick also logs a WARNING (an ERROR for
  a code bug) once per episode, and a handshake session that cannot be read is
  logged.
- Layer gate: `make check-layers` (`oo-ratchet layers`, punt-oo-ratchet 0.5.0)
  fails on any import that breaks the DES-088 package layers and is not in
  `.oo-layers-baseline.json`; `make update-layers` shrinks the baseline. It runs
  in `make check` and the CI lint workflow. The layers are declared in
  `pyproject.toml`, replacing the four fixed design layers. A reviewed policy
  change in CI needs the `layers-policy-change` pull request label. The
  `*_BASE` Makefile variables ignore the environment.
- Report-only design ratchet that reads the declared DES-088 package layers
  from `pyproject.toml`. `make design-shadow` compares against `origin/main`
  (override `DESIGN_BASE`), and PR CI appends the advisory verdict to the job
  summary even after a gate fails. `make report` includes a non-failing full
  design scan. Neither report gates `make check` or CI.

### Changed

- The start-up warning and README lead with the Team and Enterprise setup: an
  Owner turns on Channels and adds biff to `allowedChannelPlugins`, then users
  launch with `claude --channels plugin:biff@punt-labs`, with no prompt. The
  development flag, which prompts at every launch, comes second, for local
  testing and individual accounts. README has a new Channels setup section.
- The status line is display for the user only. `/biff:read` no longer runs
  `biff statusline` to decide what to read: it calls `talk_read` and
  `read_messages` directly. The `unread-nudge` hook speaks only while the user
  has polling on (`/biff:read Xm`): `set_poll_interval` writes a per-session
  `.polling` marker beside the unread file at once, with no restart, and the
  marker survives a resume along with the polling job. With channels live and no
  polling, channel events are the agent's only signal. An empty `read_messages`
  and every `talk_read` no longer count as activity, so an idle repo's poll no
  longer pulls a bare-user `write` away from the repo you work in.
- biff.log no longer says a channel event was "sent": it says the event was
  queued for the client and that display is not confirmed, because a
  notification gets no reply and Claude Code may drop it. A pipe write that
  fails after that marks the connection closed, and the next event logs that it
  was not sent. The channel-mode
  handshake line now names the client and the experimental capabilities it
  declared (`client=claude-code/2.1.330 experimental=...`).
- The biff server runs no cadence except connection liveness (DES-087). The
  poller no longer ticks every 2 seconds, and the 2-second sentinel reaper is
  gone: sentinels are reaped at start and whenever the poller wakes, and a
  watch on the sentinel directory wakes it. The wall countdown re-render,
  stale talk-invite expiry and unread-count backstop are removed. What remains
  are three wakes on one signal: a 5-second NATS subscription check, a
  60-second local-relay watch check that rebuilds a watch that died (and logs
  it), and a one-shot wake at the earliest expiry of a displayed wall or talk
  invite, so both clear on their own. The local relay replaces its fixed poll
  with a filesystem watch (`watchdog`, a new dependency; on macOS also a
  kqueue on the directory, which uses a fixed number of descriptors however
  many mailboxes exist). Mailboxes are now written by rename. A failing poller
  pass logs a warning and is retried on the liveness wake. A poller that dies is
  restarted with a backoff; from the fifth death in a row, or when a restart
  itself fails, the `read_messages` description says notifications stopped on
  every refresh until a restarted poller completes a pass with a liveness check,
  and a death before that check counts however long the run. An owed
  notification on a quiet relay is retried when its back-off ends (one one-shot
  wake, armed only while owed). The watch check also proves delivery end to end with a
  canary entry and names the failed check in its warning. Removing sentinel
  files and registering sessions can no longer lose a session: the reap takes the
  relay directory lock. `set_poll_interval`
  now only records the cadence `/biff:read` schedules; the server runs no timer
  for it.
- **Behavior change: the local relay is the default.** A repo with no relay
  configured now uses the local filesystem relay (no network, no shared
  credentials) instead of connecting to the public demo relay
  (`tls://connect.ngs.global`). Sessions in such a repo no longer see
  sessions on other machines. If you relied on the implicit demo relay, keep
  it with one line of config in `.punt-labs/biff/config.yaml` or
  `config.local.yaml`: `relay: {type: demo}`. Repos that already set
  `relay.url` see no change. Supersedes the demo-relay default of DES-037
  (DES-090).
- The local relay keeps its files in the repo's private zone,
  `.punt-labs/local/biff/relay/` in the main checkout, instead of
  `/tmp/biff/<directory-name>/`, private to you (directories `0700`, files
  `0600`, and `.punt-labs/local/biff/` ignored by git). They survive a reboot. A
  linked worktree shares its main checkout's relay; separate clones, including
  two with the same directory name, each have their own. `--data-dir` still
  overrides the directory. **Breaking:** content in
  `/tmp/biff/<directory-name>/` is not migrated; to keep undelivered mail, copy
  its `*.jsonl` inbox files into the main checkout's
  `.punt-labs/local/biff/relay/` before starting a session.
- The relay is chosen per config file: the highest file that sets `relay.type`
  or `relay.url` decides, so a personal `url` beats a committed `type`.
  Malformed relay config (not a mapping, non-string `url`, unknown key,
  non-bool flag, `relays:`, `type: demo` or `local` with a `url`, credentials
  or `tls_handshake_first`) now exits with a message naming the file.
- `biff doctor` prints the local relay directory and why it is that directory,
  and probes it for writability; `biff status` prints `relay: local (<dir>)`.
  An unusable directory is reported with its path (one line in the CLI; an
  error naming the path over MCP), not a traceback or "Internal server error".
- A heartbeat failure on a non-NATS relay is logged at WARNING on the first
  failure and on recovery.
- The `biff_relay` MCP tool writes an explicit `type` and takes `relay_type`
  (`local`, `demo`, `nats`).
- `biff wall` run under GitHub Actions on the local relay now exits non-zero
  naming `vars.BIFF_RELAY_URL`, instead of posting where no one reads it; `biff
  enable` and `biff doctor` warn when `biff-notify.yml` is installed but the
  repo resolves to the local relay.
- `biff` CLI commands and `biff doctor` work on the local relay; they used to
  refuse to run without a NATS relay URL.
- Replace generated agents' per-edit `make check` hooks with advisory Ethos DES-085
  file checks, blocking commit checks, and the full gate at handoff.
  Requires ethos 5.2.0 or later (`ethos hook post-edit`).
- Upgrade the dev dependency to `punt-oo-ratchet==0.5.0`, retaining existing
  OO, coupling and suppression policies and baselines. The design check now
  reads the declared layers instead of the four fixed ones.

### Removed

- The blanket `[untrusted]` / `(unverified)` labels on teammates' messages, and
  the server instructions telling the model not to act on message bodies or to
  ask the user first. In a live test they made an agent refuse to answer a
  teammate's mail. Message trust will come from signed identities (ethos
  DES-086), not labels (DES-093).
- The `--prefix` option of `biff mcp` and `biff serve`. Use `--data-dir` to
  place the local relay elsewhere.

### Fixed

- `/who` and `/finger` on another host no longer show a live session as hours
  idle. Idle time advanced only when the session called a biff tool, so an
  agent working in Bash and Edit read as idle to every other host, while its
  own `/who` read 0m because `who` is itself a biff call. The plugin's
  `unread-nudge.sh` hook now stamps `<session_id>.active` in the unread
  directory on every prompt and tool call, and the server's heartbeat carries
  that time into the shared `last_tool_at`. It only moves forward.
- `read_messages` no longer loses mail when recording activity fails after the
  fetch: on NATS the fetch has already consumed the messages, so the result is
  returned and the failure is logged. A failed presence refresh no longer stops
  the inbox fetch and its retry.
- Reading the inbox keeps a session's presence row alive, so a bare-user `write`
  still reaches a session that only reads after a long idle.
- `/tty sid` is refused: `sid` names the resume-hint records, so a session with
  that name could neither save its resume hint nor be rebuilt after expiry.
- The model now reads the whole `talk`, `plan` and `wall` confirmation. The
  output hook cut each to its first line and 60 characters, so an invite
  confirmation stopped mid-word and a plan echo showed only `Plan:` without the
  plan text. The result panel keeps the short line; the full text goes to the
  model as `additionalContext`, as `who` and `read_messages` already do.
- The start-up warning for a session without a channel flag now names an entry
  that works when the plugin is loaded with `--plugin-dir`:
  `--dangerously-load-development-channels plugin:<name>@inline`, with the name
  read from the plugin's `plugin.json`. It used to recommend
  `plugin:biff@punt-labs`, which matches nothing in such a session.
- A session whose presence row expired (for example after a long sleep) no
  longer comes back under its old tty name without reserving it. The rebuilt row
  reserves the name again, or takes the lowest free name when another session
  holds it, so two sessions never show the same `user:ttyN` (PL-1630).
- Bump punt-observe to 0.1.1: diagnostic logs now mask bare bearer
  credentials and home-directory prefixes, and URL query redaction keeps
  prose punctuation.

## [1.24.2] - 2026-11-22

### Fixed

- Clean stdio MCP shutdown now leaves one durable INFO
  `stdio MCP shutdown outcome=completed` record, without paths or payloads.
  Failed runs do not report a completed shutdown.

- Unexpected failures in `biff hook git` now leave one durable `hook_cli_failed`
  ERROR record with the exception class and Biff code location, without payload
  or exception message text, before preserving the failing exit.

- Malformed hook stdin (invalid JSON, non-object JSON, or invalid UTF-8) now
  logs one `hook_input_malformed` WARNING without payload or exception text.
  Stdin read faults log at ERROR.

- Unexpected foreground hook failures now leave one durable
  `hook_foreground_failed` ERROR record with the exception class and code
  location, without payload or exception message text.

## [1.24.1] - 2026-11-22

### Fixed

- A bare `biff write user` is published to the mailbox of the repo where the
  recipient is present (the sender's repo when they are there), not always the
  sender's repo, which a recipient working elsewhere never read. With no live
  session, the forward and the bare write pick the repo where the recipient most recently
  ran a command rather than the first by name (DES-084). A CLI command on a
  named session now counts as activity, as an MCP tool call does.

## [1.24.0] - 2026-11-21

### Added

- A self-contained Devin plugin with a biff MCP server, local repository
  bootstrap, team mail polling rule, and who/read/write/wall skills.
- `biff mcp --user <handle>` explicitly binds unstamped tool calls to the
  startup session and resolved user for harnesses without caller stamping.
  An absent startup session ID gets a fresh UUID; invalid IDs fail launch.
  Plain `biff mcp` and HTTP retain strict stamping, and malformed caller
  stamps remain refused. Devin launchers require biff 1.24.0 or newer.

### Changed

- Keep Devin bootstrap files private despite repository ignore negations:
  add a private nested ignore when safe, otherwise remove newly created files.
- Inline the Devin SessionStart bootstrap in `hooks.json` so it works without
  a plugin-root environment variable, retaining symlink-safe local writes.
- Install `punt-observe==0.1.0` from PyPI instead of a Git checkout.
- Use FastMCP 4 and MCP 2.3. Failed session attachment returns a sanitized
  internal error and logs only the error type and source line.
- Use shared punt-observe diagnostics for the CLI, MCP server, and hooks,
  including detached cleanup. Private, redacted, process-safe rotating
  diagnostics now replace the separate shell hook error log.
- Capture allowlisted CLI and MCP usage locally for 90 days without
  collecting command inputs or sending usage data over the network.
  Disable capture with `--no-telemetry`, `BIFF_TELEMETRY=off`, or
  `PUNT_TELEMETRY=off`.
- Enforce Google-style public Python docstrings and tracker-free code prose,
  and build a verified Python API reference with MkDocs.
- `make check` and CI now enforce OO, coupling/cohesion, and suppression
  ratchets for biff's Python source.
- Biff now installs the dev-only `punt-oo-ratchet` package from PyPI.
- Pin `punt-oo-ratchet` to 0.3.0 and refresh the audited OO baseline for
  code-only module sizes and the narrower class count. The default fan-out
  limit is now 10 internal imports, and merged suppression waivers retire.

### Removed

- The `lux` optional extra (`punt-biff[lux]`) and the direct `rich` and
  `pydantic-settings` dependencies. Nothing in biff imports them since the lux
  applet was removed; `rich` still arrives through `typer`.

### Fixed

- Record private durable INFO outcomes for `biff enable` and `biff disable`,
  including unchanged configurations and fixed labels for changed artifacts.
  HTTP MCP graceful shutdown start and completion now reach the durable log.
- Bound relay retry diagnostics to one INFO onset per outage, DEBUG repeats,
  and an INFO recovery or terminal outcome, without exception content.
- Log visible repository counts instead of names, and omit checkout paths
  from missing-origin ethos diagnostics.
- Keep MCP initialization and tool discovery available when relay authentication
  fails or the relay is unreachable. Initial dials fail promptly with sanitized
  errors; established connections still reconnect indefinitely after disconnects.
- Include safe operation, failed step, exception class, and source location in
  talk hangup, withdrawal, auto-accept, and connected-send failure diagnostics.
  Keep these diagnostics in the durable INFO log without interrupting the REPL.
- Resolve GitHub repository names and org peers through the Devin Git proxy.
- Keep login and display names out of session and identity diagnostics, and
  record a warning when an MCP tool call has missing or malformed caller identity.
- Record caller-stamping hook denials as warnings, and keep relay retry
  diagnostics concise with exception types instead of repeated INFO tracebacks.
- `biff write user:tty` to a named session that has ended now forwards to the
  user's mailbox in the repo where that session ran, so their next `read`
  there shows it. It used to pick the alphabetically first repo the user was
  in, where nobody read it. The notice names the repo.
- Background message alerts now reach modern MCP clients that subscribe to
  tool list changes. Handshake-era clients still receive standalone alerts.
- `/wall` post and clear now reach idle peer sessions promptly. Wall changes
  had no push signal, so a peer only reconciled its status bar on its own next
  poll tick, which a wedged NATS connection delays for minutes — the operator
  saw a cleared wall linger and had to clear it once per session. A wall change
  now publishes a repo-scoped wake poke (mirroring the broadcast inbox-notify
  poke) so every peer in the repo re-reads the wall and reconciles immediately.
  The periodic poll tick remains the backstop if a poke is lost.
- `biff enable` no longer makes read-only flag commands such as
  `biff --version` and `biff --help` prompt. The catch-all ask rule
  `Bash(biff -*)` is replaced by two rules per mutating verb (`biff V` and
  `biff V:*`). A global option before the verb is deliberately not matched,
  because no glob can tell a flag from a subcommand whose message names a
  verb. Re-running `biff enable` or `biff disable` removes the stale
  `Bash(biff -*)` rule from repos enabled by an earlier version.

## [1.23.0] - 2026-11-15

### Added

- Named CLI sessions. `biff session new [--tty NAME] [--repo PATH] [--as USER]`
  creates one, `session ls [--all] [--json]` lists them, `session use` makes one
  this repo's default, and `session end` ends one after moving its unread mail
  into your user mailbox. The global `-s`/`--session` option (and the
  `BIFF_SESSION` environment variable) runs one command as a named session;
  an unknown or ended session is an error and `-s` never creates one. Without
  `-s` a command runs as the Claude Code session it was started from, else this
  repo's default session, else a new one.
- `biff --version` prints the PyPI `punt-biff` package version and, when a
  plugin install is found in Claude Code's registry, the plugin version
  (`biff 1.22.0 (plugin 1.22.0)`), so the two release channels can be told
  apart. `biff version` prints the same line; `biff --json version` gains a
  `plugin_version` field (`null` when no plugin is installed).
- `/who` has a `MGR` column, third after `K`, naming the biff-addressable human
  behind an agent. It is derived at render time and stored nowhere: the first of
  `git config user.name` (the configured value, not the effective author) and the
  OS user that is non-empty and differs from the agent's own identity. Human rows
  are blank, and the column is hidden when no row has a value. Needs no ethos
  data and no config.
- `/finger` shows `Launched by: <os user>`, the owner of the process that
  registered the session.
- `/finger` shows the agent's ethos roles when the repo has team data: a `Role:`
  line for one role, or a `Roles:` block with one line per role, each
  `<role> (<team>) — reports to <role> (<person>)`, between the user header and
  the on-since line. No team data leaves the output unchanged.

### Changed

- `biff plan` run outside Claude Code keys its plan-gate marker on the CLI
  session's own id instead of the shared marker bucket. Inside Claude Code it
  still keys on `CLAUDE_CODE_SESSION_ID`, so that session's edit gate unlocks.
  The shared bucket is now used only when there is no session at all.
- Two `biff` commands from one shell now report the same `ttyN`. A CLI
  invocation attaches to a persistent session instead of registering a fresh
  row and deleting it on exit, so the session's address and inbox survive
  between commands. An idle session goes dormant after 8 hours and is removed
  after 3 days; its inbox is moved to the user mailbox first.
- `biff enable` allows each biff surface broadly — `Bash(biff:*)`,
  `mcp__plugin_biff_tty__*` and `Skill(biff:*)` — and puts an exact `ask` rule
  in `permissions.ask` for each machine- or repo-mutating verb (`install`,
  `uninstall`, `install-statusline`, `uninstall-statusline`, `enable`,
  `disable`, `serve`, `mcp`, `hook`) and for any global option before the
  verb (`Bash(biff -*)`, so `biff --quiet uninstall` prompts too), so those
  still prompt while new safe commands work without a rule update
  (punt-kit#471). It replaces the short
  forms `Skill(who)`, `Skill(write)`, …, which punt-kit `permissions.md` § 3
  bans. `biff disable` removes the same allow and ask values; rules an earlier
  `biff enable` added stay until you delete them by hand (PL-1035).
- `/plan` (CLI and MCP tool) now rejects a message over 512 characters, the same
  cap as `/write` and `/wall`, instead of storing unbounded text. The error names
  the length and the limit, and the existing plan is left unchanged.
- **Permission rules are repo-level, granted by `biff enable`.** The
  SessionStart hook used to add `mcp__plugin_biff_tty__*`, the `biff-dev`
  wildcard and twelve `Skill(...)` rules to the global
  `~/.claude/settings.json` in every session, without asking. Now `biff
  enable` (and `/biff enable`) adds biff's rules (the MCP wildcard,
  `Bash(biff <cmd>:*)` for the read/messaging subcommands only -- never
  `install`, `uninstall`, `install-statusline`, `enable` or `disable` -- and
  the `Skill(...)` rules) to the repo's `.claude/settings.json`, prints each
  one on its own line, and `biff disable` removes exactly those. The grant
  runs first: if it is refused (malformed, non-regular or symlinked settings
  file, symlinked `.claude/` or lock, the home directory) enable writes
  nothing else and exits non-zero; a later enable failure revokes the rules
  it just added. `biff disable` revokes the rules right after removing the
  marker and exits non-zero if the revoke is refused. Every settings write is
  pinned to an `O_NOFOLLOW` `.claude/` descriptor, and enable adds
  `*.punt-import.lock` to `.gitignore`. biff never grants the `biff-dev`
  rules. Rules earlier versions
  wrote globally are left alone; delete them by hand if you want them gone
  ([punt-kit#396](https://github.com/punt-labs/punt-kit/pull/396)).
- **SessionStart no longer installs the status line.** Run
  `biff install-statusline` to install it.

### Removed

- The dual-session "companion" machinery (DES-039/DES-040/DES-043), broken
  since ethos re-keyed roster identification to require a `CLAUDE_PID` that MCP
  stdio subprocesses never receive, and left dead after DES-064 removed the
  roster subprocess. Gone: the second `/who` session row and its TTY/KV/NATS
  subscriptions, `CompanionSession`, `state.companion`, and every companion
  branch in the server lifecycle. User-visible effects: `read_messages` now has
  a single format (the dual-session format is removed), and the unread status
  file always carries the agent identity. The `inboxNotifyCompanion` NATS
  subscription kind and the `human` routing role are removed from the Z specs
  and the models re-proven. See DES-075 (PL-231).

### Fixed

- **An unclosed code fence in `CLAUDE.md` runs to the end of the file
  (PL-1087).** Claude Code's Markdown lexer treats a fence that never closes
  as code through EOF, so an `@`-import after it never loads. `biff enable`
  now refuses, before granting any rule, instead of appending an inert
  import; an import before the open fence is unaffected. A triple-backtick
  inline span such as ```` ```x``` ```` is not a fence.

- `write user:tty` to a tty with no active session (for example after the
  recipient restarted) is now forwarded to that user's mailbox, and reported
  as `forwarded` rather than failing with "No active session". A live holder
  of the tty still wins; an unknown user still errors. The CLI and the MCP
  `write` tool share one resolver (PL-246).
- Nested `claude` sessions no longer collapse onto a parent's status-line unread
  count, and a local-plugin install's MCP server and status line no longer
  disagree on which unread file to use. Both were process-tree-walk defects
  (`find_session_key()`'s topmost-ancestor PID); DES-064 replaced the walk with
  the harness-declared `session_id`, so the unread file is keyed by that id and
  every producer and reader agrees on it. Regression guards added. (PL-242,
  PL-276)

## [1.22.0] - 2026-11-12

### Changed

- `biff install` now only registers the Claude Code plugin. It no longer
  deposits `~/.punt-labs/biff/CLAUDE.md` or writes an `@`-import into
  `~/.claude/CLAUDE.md` (punt-kit `tool-enable-disable.md` §2.6: `install`
  never touches a `CLAUDE.md`). `biff uninstall` still strips the legacy import
  line an older release wrote. `biff doctor` drops its "Agent guide" check,
  which verified that now-forbidden import.

### Added

- `biff enable` now deposits the agent guide at `.punt-labs/biff/CLAUDE.md` and
  registers `@.punt-labs/biff/CLAUDE.md` in the repo `CLAUDE.md`; `biff
  disable` removes the import and leaves the guide file. The `/biff enable`
  MCP tool does the same (`tool-enable-disable.md` §2.5).

## [1.21.1] - 2026-11-12

### Fixed

- A long-lived server's NATS KV watcher no longer wedges after a forced
  reconnect. When the relay dialed a new client, `safe_close` tore down the
  old client the watcher's subscription lived on; nats-py silently dropped the
  subscription and the connection generation advanced, leaving the watcher
  stranded — it kept timing out on a dead subscription instead of rebinding, so
  wall (and any KV-driven) updates froze on that session's status bar for the
  life of the process. The watcher now records the connection generation when
  it binds and rebinds when the generation advances, mirroring the periodic
  subscription reconciler. A second cause is also fixed: `safe_close`'s client
  close is bounded with a timeout, so a hung teardown held under the connect
  lock can no longer freeze the poller and heartbeat. The connection-lifecycle
  Z model (`docs/specs/nats-relay.tex`) now carries the KV watcher as a reconciled
  subscription kind, and the fix is proven by ProB — the wedge is a reachable
  counterexample in the unreconciled variant and liveness holds in the fixed
  spec.
- `biff statusline` now resolves the session from `CLAUDE_CODE_SESSION_ID`
  when stdin carries no session JSON. The `/biff:read` mail gate runs
  `biff statusline < /dev/null`, which left the command unable to identify the
  session, so it printed the generic "enable" hint for an enabled session and
  the gate never pulled mail. Stdin remains authoritative when Claude Code
  pipes session JSON; the environment variable is only a fallback for the
  empty-stdin case.

## [1.21.0] - 2026-11-11

### Changed

- Caller identity is now **harness-declared**, not inferred (DES-064). biff
  learns which session and agent is calling from a `_caller` argument stamped
  on each tool call by a PreToolUse hook, validates its shape, and refuses an
  unidentified call with a named error. It no longer walks the process tree,
  reads `CLAUDE_PID`, or keeps a `sessions/<pid>.json` hint file. The server
  binds to a session on that session's first identified tool call (and
  re-points cleanly across `/clear`, which changes the session id in place on
  the long-lived server). Conforms to the org `mcp-caller-identity` standard
  (biff-ork0).

### Removed

- The `ethos` CLI dependency in the identity path: biff no longer shells out to
  `ethos session roster`, `ethos team for-repo`, or `ethos show` to resolve
  identity. biff's own repo-agent identity is read from the committed
  `.punt-labs/ethos.yaml` + `identities/<handle>.yaml` as before (DES-040,
  unchanged); caller identity comes from the declared `_caller` channel
  (biff-khr9).
- The single-session OpenCode MCP mode and its `--ethos-session` /
  `--ethos-agent-id` flags on `biff mcp`, and the session-pin middleware. Their
  only job was resolving identity via the ethos CLI, which the standard forbids;
  OpenCode caller identity will arrive on the declared channel like every other
  harness.

### Fixed

- SessionEnd hook no longer prints "Hook cancelled" on exit. The
  `session-end.sh` dispatcher ran `biff-hook claude-code session-end`
  synchronously; its cost (interpreter startup plus local presence-cleanup
  writes — sentinel files and active-marker removal, not a relay network
  call) blocked process exit, so Claude Code cancelled the still-running
  hook. The SessionEnd registration is now `async: true` (the harness no
  longer waits for it, matching vox), and the script additionally detaches
  the call (`nohup`, bounded by `timeout`/`gtimeout` where available) with
  its stderr routed to `~/.punt-labs/biff/hook-errors.log` so a failed
  detached cleanup stays debuggable. The enabled-marker and PATH gates are
  unchanged (#471).

## [1.20.0] - 2026-11-10

### Security

- Clear 3 open Dependabot alerts (1 critical) by bumping `uv.lock`: certifi
  2026.1.4 → 2026.10.23, mcp 1.28.1 → 1.30.0, opentelemetry-api 1.39.1 →
  1.45.1.

### Added

- Explicit single-session OpenCode MCP mode with paired `--ethos-session`
  and `--ethos-agent-id` flags. Resolves the exact Ethos agent participant,
  rejects missing or mismatched caller metadata before tool execution, uses
  stable session-specific routing/unread files, and disables inferred human
  companion presence. Default Claude behavior is unchanged.
- Pinned MCP processes hold an exclusive lifetime lock through cleanup to
  reject overlapping reconnects sharing a Biff home; stale local removal
  sentinels are consumed before replacement registration. Independent homes
  or hosts concurrently reusing a pin are unsupported. Pinned plans do not
  write or clear Claude's shared or session-specific plan markers.

### Fixed

- Plan gate no longer wedges every Edit/Write after `/clear`. The
  `SessionStart` matcher now routes `source=clear` to the hint-capturing
  dispatcher, so the Claude session hint tracks the post-`/clear` session
  id instead of the stale one; the `PreToolUse` gate's read ladder also
  consults the CLAUDE_PID routing id the `/plan` write path keys on, so a
  momentarily stale hint can no longer desync read from write; and an
  unresolved repo-common-root now allows the edit (with a diagnostic
  warning) rather than denying against the shared `default` bucket. The Z
  model (`docs/specs/claude-code-biff.tex` `PreToolHookAllow`/`Deny`) gains a
  `rootResolved?` input proving the unresolved-root edit can only allow.
- ProB validation preserves full checker output and fails on violations,
  timeouts, nonzero exits, or missing completion markers instead of masking
  errors with output-filtering pipelines. Timeout logs retain partial output;
  timeout-named paths are not mistaken for checker diagnostics.
- ProB model checks require explicit zero coverage counters for deadlocks,
  invariant violations, unchecked invariants, and open states. Optional
  `PROB_WALL_TIMEOUT` limits whole checker runs independently of ProB's
  per-operation `PROB_TIMEOUT`; no whole-run limit is imposed by default.
- Session-model verification now binds the full `RouteWorld` invariant through
  ProZ's named `Invariant` schema and checks the translated predicates before
  proof runs. The model requires live presence cleanup before final session
  close, preserving routing invariants without changing runtime shutdown or
  user workflow. Earlier proof claims checked underlying types only and are
  corrected; current exhaustive checks are explicitly bounded, not a proof
  of larger scopes or fork/spawn behavior.

- `biff-notify.yml`'s deployed `setup-uv` pin was left at v9.0.0 after
  dependabot bumped every other workflow (and the bundled template) to
  v10.2.0 — a release-process gap: `biff enable` deposits from the
  installed `punt-biff` CLI, and nothing forces a reinstall before
  `enable` re-renders against a newer bundled template. Re-pinned to
  v10.2.0 to match the rest of the repo's workflows.

### Changed

- Vendor the ethos registry (`.punt-labs/ethos/`) instead of leaving it as an
  untracked local clone of the retired `punt-labs/team` repo. The source
  registry — identities, roles, teams, personalities, writing-styles, talents,
  and generated agents — is now git-tracked so the team is reproducible from a
  clean clone (`ethos hook session-start`), matching the vendoring model used
  by the sibling tool repos (vox, lux). Removed the former half-wired
  `punt-labs/team` submodule, resynced all roles to the canonical enriched
  form (model pins + scoped MCP tool grants), dropped 12 unrendered
  `collaborates_with` team edges that produced generation warnings, and purged
  upstream dev scaffolding (`README.md`, `CHANGELOG.md`, `.github/`, lint
  configs) from the vendored tree. The plugin ships from the `plugin/` subdir
  via `git-subdir`, so tracking the registry never reaches plugin users.
  `ethos doctor` is 18/18 with zero generation warnings.
- `get_ethos_roster()`'s two previously-silent failure paths (`ethos session roster --json` exiting non-zero, or returning non-JSON output) now log at INFO, including `stderr`, so a future regression is diagnosable from `biff.log` — `logging_config.py`'s file handler is hardcoded at INFO, so a DEBUG-level log here would never actually reach the file. Investigated as part of biff-2zug (the companion/human `/who` row never appearing in a dual-session setup): `subprocess.run`'s call here was already correctly inheriting `CLAUDE_PID` with no `env=` override needed, so this is a diagnosability improvement only, not a behavior change. The actual blocker for biff-2zug is that Claude Code does not inject `CLAUDE_PID` into the MCP server's own environment at all — confirmed in the official env-vars documentation (set only for Bash/PowerShell tool commands and hook commands) and measured across every live `biff mcp` process on one host. Resolving that needs a non-ancestry-walk mechanism (a plain process-tree walk, in either direction, cannot soundly distinguish one session's `claude` process from one merely shared with it — nested sessions, MCP-manager layers, and daemon processes all look alike; see biff-3dd) and is tracked as biff-qou; this PR leaves the companion session unregistered in that case, same as before.
- Bump ruff 0.15.1 → 0.16.4 and clear the new findings: removed 41 now-unused
  `# noqa: BLE001` directives (ruff 0.16 narrowed blind-except detection),
  parenthesized an implicit byte-string concatenation (ISC004), moved `None`
  to the end of a type union (RUF036), and applied 0.16 formatting (including
  Python code blocks in docs).

## [1.19.0] - 2026-09-12

### Added

- **Broadcast messages now push-detect in real time instead of waiting for the next poll tick** (biff-5ex, DES-062). `deliver()`'s broadcast branch (`/write user` with no active `:tty` addressed) now publishes a payload-less core-NATS wake poke on a repo-scoped subject (`{stream_prefix}.{repo}.notify.{user}`) after the JetStream publish succeeds, mirroring the wake poke targeted messages already got via the talk-notify subject. Each MCP server holds a second always-on subscription on its own poke subject (`subscribe_inbox_notify`/`_reconcile_inbox_notify_sub`, generalizing the talk SUB's generation-tracked lifecycle to a shared `SubscriptionBinding`); the callback only wakes the poller and marks a poke gate — never refreshes or notifies directly. Detection latency for broadcast messages drops from up to `nap_interval` (30s) to sub-second, matching wall and talk.
- **A runnable push-vs-poll demonstration proves the biff-5ex latency claim** (`scripts/demo-push-vs-poll.sh`). An A/B comparison on the sender side only — one arm bypasses `deliver()`'s wake poke (the pre-biff-5ex broadcast shape), the other uses the real `deliver()` — against the same, honest receiving MCP server. `tests/test_nats_e2e/test_push_vs_poll_latency.py` (tier 3c, local `nats-server`) prints a side-by-side latency table and also demonstrates the companion load claim (steady-state `get_unread_summary` call volume with no arrivals); `tests/test_relay_image/test_push_demo.py` (tier 3b) runs the same comparison against the real Docker relay image and saves a transcript. `NotificationTracker` (`src/biff/testing`) now records a monotonic timestamp per `tools/list_changed` notification, not just a count.
- **A new `unread-nudge.sh` hook delivers unread-mail context to the model directly, instead of relying on a tool description the model's harness view never refreshes** (biff-5ex canary follow-up). Wired into `UserPromptSubmit` and `PostToolUse` (match-all), it reads the per-session unread file directly — a pure-shell reimplementation of `session_key.py`'s PID-walk, no Python startup, to stay inside `UserPromptSubmit`'s <100ms budget — and injects an `additionalContext` nudge ("You have N unread biff messages — call read_messages now") the moment the count rises, tracking the last-nudged count in a sibling `.nudged` file so it fires once per change rather than once per tool call. Covers active-session delivery; `/biff:read`'s cron loop still covers the idle gap where no prompt or tool call fires the hook.

### Changed

- **`_active_tick`'s unread-count recompute is poke-gated with a periodic backstop, not unconditional** (DES-062). `get_unread_summary()` now runs only when a wake poke has arrived since the last recompute, or when `nap_interval` has elapsed with no poke (dropped-poke insurance for the at-most-once core-NATS delivery) — `get_wall()` keeps running every tick unconditionally, unchanged, because it drives both the wall countdown and the connection wedge-detection cadence.
- **`set_poll_interval` is repointed**: it no longer governs message-arrival latency (now push-driven for both targeted and broadcast delivery). It now governs the wall-countdown render cadence, stale talk-invite expiry, the unread-count backstop cadence, and the connection wedge-detection window. Disabling it (`n`) also widens wedge detection to the ~60-80s keepalive floor.
- **`_publish_talk_notification` and the new inbox-notify poke publish are rebuild-robust** (biff-1f2): both now resolve the NATS client via a shared `_live_nc_or_reconnect()` helper — reuse the cached client when it's still live, reconnect through `get_nc()`/`_ensure_connected()` only when it was actually discarded by a wedge teardown — instead of reading the cached client reference directly and silently no-opping on `None`. `get_wall()`'s expiry cleanup likewise re-resolves the KV handle immediately before its delete, closing the same class of staleness across the one `await` that separates the fetch from the delete.

### Fixed

- **`/biff:read`'s no-arg check could sit on an unread message for minutes despite the status bar showing it immediately** (biff-5ex canary). The check gated on the `read_messages` tool description's `(N unread)` marker, but the harness's tool list is a session-start snapshot — a mid-session `tools/list_changed` refresh reaches Claude Code (confirmed via `ListToolsRequest` in the logs) but never reaches the model's view of the description, so the marker this command looked for was invisible until the model's next fresh turn. Mail now gates on `biff statusline`'s ground-truth per-session unread count instead — a different code path (the on-disk file DES-011a's PPID-keyed session key resolves) that isn't subject to the same staleness. Talk keeps its description-based gate (no equivalent persistent ground-truth count exists for it) plus a new best-effort peek at the ephemeral talk item on statusline line 2.
- **A successful suspenders send never flushed a `pendingNotify` drop recorded by an earlier suspenders failure** (biff-6vuv). `notify_tool_list_changed()`'s suspenders success path left `_pending_notify` untouched, so a drop could only be flushed by a belt-path tool call or a session reconnect (`capture_session`) — never by a later successful send on the same suspenders path. The Z model (`docs/specs/notification.tex`, `PollTickNotifyOk`) was amended first — a successful send clears `pendingNotify` unconditionally, the same argument `NotifyBelt`'s existing unconditional clear already rests on — then the code was conformed to match, under the existing `_notify_lock`.
- **The broadcast wake-poke subject collided with the durable inbox stream's wildcard filter, silently leaking a message into the shared JetStream budget on every broadcast.** `{stream_prefix}.{repo}.inbox.notify.{user}` matched the inbox stream's `{stream_prefix}.*.inbox.>` filter, so JetStream captured every poke into the shared WORK_QUEUE stream — no consumer ever read it, and with no `max_age`/`max_msgs` bound for this case it stayed there forever, permanently consuming a slot in the shared 100 MiB budget and, over enough broadcasts, threatening to evict real undelivered messages. The subject is now `{stream_prefix}.{repo}.notify.{user}` (`inbox` replaced by `notify`, mirroring `talk_notify_subject`'s own stream-safe shape), which cannot match any provisioned stream filter.
- **A targeted (`user:tty`) message's wake poke never marked the inbox poke gate, deferring its unread-count detection to the backstop.** The gate-marking split into two SUBs by kind (talk vs. inbox-notify), but a targeted message rides its wake poke on the talk-notify subject, not the inbox-notify one — the talk SUB's callback only woke the poller (`state.activity.wake()`), never the gate `_active_tick` actually reads. The callback now classifies each frame via `TalkNotification.is_wake_poke` and marks the same gate for a wake poke specifically, restoring targeted-message detection to push latency.
- **A dual session's companion identity had no inbox-notify subscription, so a broadcast addressed to the companion had zero push signal.** `poll_inbox` now opens a second, independent inbox-notify SUB bound to `state.companion.user` whenever a companion is set, reusing `subscribe_inbox_notify`/`_reconcile_inbox_notify_sub` with a `user` parameter rather than adding a companion-specific code path. `docs/specs/nats-relay.tex`'s `SubKind` free type gained a third constructor, `inboxNotifyCompanion`, re-verified with fuzz and a per-kind ProB CTL liveness check.
- **`set_poll_interval n` silently disabled ALL push detection, contradicting its own description.** The poller task hosting the always-on SUBs was only created when `poll_interval > 0`; it now always runs, with a shared `asyncio.Event` making push-to-refresh latency genuinely interval-independent (including at `interval <= 0`, where a bounded 30s liveness fallback wakes the loop for subscription reconcile only — a bare fallback timeout never runs the periodic tick work). Only the periodic work with no push signal of its own — wall-countdown re-render, stale-invite expiry, the unread backstop — actually degrades when disabled; the tool text now says so honestly, including the real 15x backstop-to-interval ratio.
- **A poke consumed by the gate just before a transient relay failure could freeze the unread count until the next backstop tick.** `_InboxPokeGate`'s `claim()` now atomically clears the poke and resets the backstop clock before the caller's refresh runs (so a poke arriving mid-refresh survives to the next tick), and `refresh_read_messages` reports fetch success/failure back to its caller so a failed fetch re-marks the gate and retries on the very next tick instead of waiting out a full backstop.
- **A best-effort wake-poke publish could block on an unbounded reconnect+re-provision cycle** (up to `_CONNECT_PROVISION_TIMEOUT`, ~20s, plus the dial) inside `_live_nc_or_reconnect`'s fall-through, contradicting its own "never blocks" documentation. Now bounded by `asyncio.timeout(_NOTIFY_RECONNECT_TIMEOUT)` (3s).
- **A poke fired after `close()` could re-dial and re-provision a connection nothing would ever close again.** `NatsRelay` gained a terminal `_closed` flag, set only by `close()` (never the reversible `disconnect()`), checked by `_live_nc_or_reconnect` before any reconnect attempt.
- **`_validate_user` did not actually reject `:`, despite `inbox_notify_subject`'s disjointness-from-`talk_notify_subject` docstring claiming it did.** A colon-bearing username could in principle collide a broadcast poke subject with a session's talk-notify subject. `_validate_user` now rejects `:`, matching `_validate_tty`'s existing rejected set.
- **`_open_connection`'s cleanup on a failed/cancelled provision only caught `Exception`, so an outer cancellation (e.g. `_live_nc_or_reconnect`'s bounded fall-through) landing mid-provision skipped `safe_close()` entirely** — `asyncio.CancelledError` is a `BaseException`, not an `Exception`, so it fell straight through and leaked the freshly-dialed client (neither closed nor installed). The cleanup now also catches `CancelledError`.
- **`disconnect()` never took the connection lifecycle lock, unlike every other lifecycle transition** (`_ensure_connected`, `_force_reconnect`, `close`). A `disconnect()` racing a blocked reconnect could observe nothing to tear down and return, while the in-flight reconnect finished moments later and silently reconnected the relay right after `disconnect()` reported it torn down. `disconnect()` now serialises on the same `_connect_lock`.
- **The talk-SUB callback stringified every decoded JSON value before `TalkNotification.from_payload`'s wire-boundary type guard could see the original type, defeating the guard entirely** — see Security, below.
- **`poll_inbox`'s two initial always-on subscribes ran before the `try`/`finally` that unsubscribes on exit.** A cancellation landing between `subscribe_talk()` returning and `subscribe_inbox_notify()`'s own await escaped before either binding variable was ever assigned inside the protected block, so the finally's teardown loop never saw the already-established talk SUB and it leaked. Both initial subscribes now run inside the `try`.
- **The companion talk-notify callback marked the shared inbox poke gate for every frame, including genuine talk messages/invites/end/withdraw addressed to the companion** — forcing a spurious `stream_info` recompute on every real conversation turn with the companion. It now classifies the payload as a wake poke first, mirroring `subscribe_talk`'s own discipline.
- **`subscribe_companion_talk` read `state.companion` twice with an `await` in between, so a heartbeat-loop rollback to `None` mid-flight could raise an uncaught `AttributeError` and kill the whole `poll_inbox` task.** It now takes the companion session as a caller-supplied parameter; `_reconcile_companion_subs` snapshots `state.companion` exactly once per reconciliation pass and threads that value through both the inbox and talk sub reconciles.
- **A newly (re)established companion inbox-notify subscription could never see broadcast mail that arrived before it existed** — core NATS has no replay, so pre-existing mail sent to a companion identity that appeared mid-session (the common production case) stayed undetected at a disabled poll interval. `_reconcile_companion_subs` now marks the poke gate when the companion's inbox-notify SUB is newly bound (first bind, or a retry that finally succeeds), forcing the next tick's real `stream_info` recompute to catch up — mirroring the initial `True` `_InboxPokeGate.__init__` already gives this session's own inbox at poller startup.
- **A `wake_event.set()` landing in the narrow window between `asyncio.wait()`'s internal timeout decision and `_sleep_or_wake`'s own `wake_event.clear()` was silently erased**, reporting TIMEOUT instead of EVENT — at a disabled poll interval, `poll_inbox` treats TIMEOUT as "skip this tick's recompute," so the lost poke stayed lost until the next fallback tick rather than merely delayed. `_sleep_or_wake` now snapshots `wake_event.is_set()` before clearing it and ORs that into the EVENT/TIMEOUT decision.
- **`set_poll_interval`'s description and disable-response text claimed push detection survives regardless of relay backend, but `_relay_pushes_inbox_notify()` is `NatsRelay`-only.** A filesystem-backed `LocalRelay` has no push mechanism at all. Both texts now branch on the actual relay backend (further corrected below: disabling no longer kills detection on `LocalRelay` either — it falls back to a fixed ~30s poll).
- **`plugin/hooks/unread-nudge.sh`'s process-tree walk used `declare -A` (bash 4+), which macOS's system `/bin/bash` (3.2, GPLv2-frozen) does not support** — the walk errored out silently there, every session fell back to `$PPID`, and the nudge was effectively disabled on macOS. The walk now runs entirely in `awk` (portable, POSIX-required, has always had associative arrays); bash only captures its single-line result.
- **`unread-nudge.sh`'s `.nudged` sidecar could outlive its `.json` file.** The server's shutdown paths removed only the unread-status JSON, so a PID reused by an unrelated later session could inherit a stale sidecar whose leftover count happened to match the new session's own first real count, silently suppressing the nudge that should fire for it. Both shutdown cleanup sites now go through a new `_remove_unread_files()` helper that deletes both files together; the hook also self-heals defensively (a sidecar with no matching JSON is always stale).
- **`/biff:read`'s documented statusline parse coerced a mesg-off session's hidden count to `0`, silently stopping mail delivery for it.** `biff statusline` prints the literal letter `(n)` — not a number — when mesg is off, regardless of the real count; the parse-failure fallback treated that non-numeric shape the same as a genuine parse error and skipped pulling mail, while `unread-nudge.sh` (the other delivery path) reads the on-disk count directly and keeps nudging regardless of mesg. The mail gate now recognizes `(n)` as "count unknown, possibly nonzero" and pulls. `read-dev.md` kept in sync.
- **A hard SIGTERM/SIGINT/SIGHUP kill never removed the unread-status JSON or its `unread-nudge.sh` `.nudged` sidecar — only the normal (non-signal) lifespan-teardown path called `_remove_unread_files`.** A PID reused by an unrelated later session could inherit a stale sidecar whose leftover count happened to match its own first real count, silently suppressing the nudge that should fire for it. The signal handler's cleanup steps now include unread-file removal. As defense in depth for the unrecoverable SIGKILL case (nothing can catch it), the unread-status JSON also now carries the writing process's own `server_pid`, and `unread-nudge.sh` distrusts any `.nudged` sidecar stamped with a different `server_pid` than the current JSON — a same-PID subprocess restart also resets it, trading one redundant re-nudge for never silently suppressing a real one.
- **`unread-nudge.sh` nudged even when the session had run `/mesg off`, bypassing the documented mute toggle.** The hook now reads `biff_enabled` from the unread-status JSON and stays silent while muted — consistent with the statusline, which also hides the count in that state. `/biff:read`'s deliberate pull (not a proactive nudge) is intentionally unaffected; the two paths' asymmetry is now documented in both places.
- **A stranded SUB's successful resubscribe (any always-on kind: talk, inbox-notify, or either companion SUB) never rearmed the poke gate, so a message published while the SUB was orphaned had no way to ever get detected.** `_reconcile_always_on_sub` — shared by every SUB kind — now marks the poke gate and wakes the poller whenever it establishes a fresh binding (first bind, a retry after failure, or a wedge-teardown resubscribe), not just on the companion's first bind as the prior fix round covered. The now-redundant per-call-site check in `_reconcile_companion_subs` was removed in favor of this single shared invariant: every event that can change unread state either marks the gate directly or is covered by the backstop's periodic fallback tick.
- **A disabled poll interval (`n`) on a filesystem-backed `LocalRelay` disabled `/write` detection for the rest of the session's life, not just delayed it.** The disabled-interval tick-work skip assumed the relay's always-on SUBs (or their poke-driven wake) would eventually trigger a recompute — true only for a `NatsRelay`. `LocalRelay` has no push mechanism of any kind, so nothing else would ever set `wake_event` again. The skip is now conditioned on `_relay_pushes_inbox_notify()`; a non-push relay always runs full tick work on the disabled-interval fallback tick instead.
- **A dual session's companion identity had no way to change.** `_CompanionSubs` retained live SUB handles but not which companion identity they were bound to, so `state.companion` rolling back to `None` (or changing to a different companion) with the connection generation unchanged left the reconcile with nothing to notice — the generation-only check saw an already-live SUB and did nothing, keeping this process subscribed to the *old* identity's subjects forever and never binding the *new* identity's subjects at all. `_CompanionSubs` now tracks the bound identity; any mismatch unsubscribes the stale SUBs and starts clean.
- **The mesg-off nudge suppression returned before ever touching the `.nudged` sidecar, so a stamp written before muting survived the entire muted period untouched.** If the count changed one or more times while muted (mail read to zero, new mail arriving) and happened to land back on that same stale value by the time mesg came back on, the rising-change gate compared equal and silently swallowed a nudge for genuinely unread mail the user was never told about. The muted path now clears the sidecar unconditionally, not only at count `0`, so the first post-unmute tick always starts from a clean "never nudged" baseline — a redundant nudge in the rare case the count truly never changed, never a silently suppressed one.
- **Dropping the companion (rolling `state.companion` back to `None`) unsubscribed its SUBs but never marked the poke gate.** The companion's contribution to the combined unread count vanishes from the next recompute the instant it drops — itself an unread-state change — but with no SUB left to (re)bind this pass, nothing marked the gate on its behalf; at a disabled poll interval the stale, still-companion-inclusive total would persist indefinitely. The drop path now marks the gate and wakes the poller directly. (Verified the sibling case — the companion *changing* to a different identity, not dropping — was already covered: it falls through to the normal fresh-bind path, which already marks the gate on success.)

### Security

- **A forged wire payload could render arbitrary attacker-controlled JSON as if it were literal message text.** The talk-SUB callback's dict comprehension ran `str(v)` on every decoded JSON value before `TalkNotification.from_payload`'s `_trusted()` type guard ever saw it, so by the time the guard checked `isinstance(value, str)` every value already *was* a string — the guard against non-`str` JSON types (forged `null`, numbers, nested structures) was unreachable. A forged `{"body": null}` became `str(None)` == `"None"`, passing the (defeated) guard and rendering as if the sender had actually typed the word "None". Only the dict keys are stringified now (JSON object keys always are); values pass through untouched so `_trusted()` actually discriminates.

## [1.18.2] - 2026-09-09

### Fixed

- **README install URLs pointed to v1.18.0 tag commit instead of v1.18.1.** Users running the curl command from the README installed v1.18.0. Updated all four install URLs to the v1.18.1 tag commit.
- **Dropped mid-session `tools/list_changed` notification had no recovery path** (biff-ue2). `notify_tool_list_changed()`'s suspenders send-failure path cleared the dead session reference but never recorded the drop, so once a description had already changed, the change-gate suppressed every later re-notify attempt and the client's cached tool list went stale for the rest of the session. A suspenders failure now sets `_pending_notify`, and the belt path flushes any pending drop on its own next successful send (no double-send) — proven against a ProB-checked Z specification (`docs/specs/notification.tex`, invariant `notifyLost = zfalse`) and an empirical repro (`tests/test_server/test_notify_reliability_repro.py`). The fix's three send sites share one lock (`_notify_lock`) to close a race between a suspenders failure and a concurrent belt send that could otherwise clobber the recorded drop — proven exhaustively against an isolated Z model (`docs/specs/notification-race.tex`, invariants `raceLost = zfalse` and `notifyLost = zfalse`). Each locked send is now bounded by a 3-second timeout (`_NOTIFY_SEND_TIMEOUT`) so a wedged or backpressured MCP transport can no longer hold the lock indefinitely and stall the inbox poller and every tool call behind it — a timeout is handled by the same recorded-drop-and-recover path as a genuine send failure.
- **Removed the deprecated `/biff:poll` command files.** `/biff:poll` was retired into `/biff:read` in 1.18.1 (biff-yct) but its command markdown (`plugin/commands/poll.md`, `poll-dev.md`) was never deleted — a leftover, still-shippable duplicate command whose independent cron-cleanup risked orphaned or duplicate polling loops alongside `/biff:read`'s.
- **`/biff:read`'s cron cleanup stranded pre-upgrade `/biff:poll` jobs.** A durable auto-poll cron job created before `/biff:poll` was retired into `/biff:read` still fires the now-deleted `/biff:poll` (or dev `/biff-dev:poll-dev`) prompt after upgrade, and the cleanup only matched its own `/biff:read` prompt suffix — so `/biff:read n` (stop) and `/biff:read <duration>` (recreate) both left the stale job running as a duplicate, dead-command loop. Cleanup now also sweeps the legacy `/biff:poll` / `/biff-dev:poll-dev` prompt suffix.

## [1.18.1] - 2026-09-03

### Changed

- **`/biff:read` absorbs `/biff:poll` — one command for inbox checking and polling (biff-yct).** `/biff:read <duration>` starts polling (e.g. `/biff:read 2m`), `/biff:read n` stops, `/biff:read status` shows config, bare `/biff:read` checks now. The separate `/biff:poll` command is removed. Matches beadle's `/inbox` pattern — no `/loop` wrapper needed.

### Removed

- **`/biff:poll` retired.** All functionality folded into `/biff:read`. See Changed above.

## [1.18.0] - 2026-09-02

## [1.17.0] - 2026-08-24

### Added

- **Homebrew install option** (`brew tap punt-labs/tap && brew install punt-labs/tap/biff`) documented in [README.md](README.md#quick-start) (alongside the existing `uv tool install` option) and [docs/guides/INSTALLING.md](docs/guides/INSTALLING.md#manual-install) (alongside `uv tool install` and `pip install`). The formula itself shipped in punt-labs/homebrew-tap#33.

### Fixed

- **`biff-notify.yml` pinned `punt-biff==1.15.2`, which predates the `BIFF_RELAY_*` env-var override support it relies on** (biff-ykw). CI's notify step silently kept falling through to the demo relay regardless of the `BIFF_RELAY_URL`/`BIFF_RELAY_TOKEN`/`BIFF_RELAY_TLS_HANDSHAKE_FIRST` values configured, since the pinned CLI version had no code to read them. Bumped to `1.16.0` (the first release containing this feature) in both the deployed workflow and the bundled `biff enable` template.

## [1.16.0] - 2026-08-23

### Added

- **`BIFF_RELAY_URL`, `BIFF_RELAY_TOKEN`, `BIFF_RELAY_NKEYS_SEED`, `BIFF_RELAY_USER_CREDENTIALS`, and `BIFF_RELAY_TLS_HANDSHAKE_FIRST` environment variable overrides for relay configuration, letting a headless invocation (CI, a container, a systemd unit) point `biff` at a private relay with no committed config file** (biff-xvv). Previously `.github/workflows/biff-notify.yml` (and every other CLI command) had no way to reach a token-authed relay — `--relay-url` existed only on `serve`/`mcp` and always cleared auth on override, so CI silently fell back to the bundled demo relay. Env vars sit between `config.local.yaml` and the CLI `--relay-url` override in precedence; a repo that already commits its own `relay.url` in the SHARED `config.yaml` is protected by default and must opt in via `relay.allow_env_override: true` (a personal `config.local.yaml` relay entry never triggers this protection, and a `config.local.yaml` opt-in can never grant it — both are read from the shared file only). Auth env vars are mutually exclusive and replace the file-resolved auth wholesale, never merged; `BIFF_RELAY_NKEYS_SEED`/`BIFF_RELAY_USER_CREDENTIALS` fail fast with a clear error if the named file doesn't exist, instead of surfacing as an opaque NATS connection error. Setting `BIFF_RELAY_URL` always resets the TLS handshake mode and (unless an auth env var also fires) the file-resolved auth to their defaults, so neither can silently carry over onto a different relay; an auth env var with no resolvable relay URL fails fast rather than falling back to the shared demo relay. `.github/workflows/biff-notify.yml`'s notify step now sources `BIFF_RELAY_URL`/`BIFF_RELAY_TLS_HANDSHAKE_FIRST` from repository variables and `BIFF_RELAY_TOKEN` from a repository secret — its `punt-biff==1.15.2` pin predates this feature, so that env block is inert until the pin is bumped in a follow-up release (biff-ykw). Documented in [README.md](README.md#setup) and [docs/guides/INSTALLING.md](docs/guides/INSTALLING.md#environment-variable-relay-overrides-ci-containers-systemd); full design in [`docs/design/relay-env-overrides.md`](docs/design/relay-env-overrides.md) and DES-060 in DESIGN.md.

### Changed

- **`RelayAuth`'s `token`/`nkeys_seed`/`user_credentials` fields no longer appear in the dataclass's default `repr()`.** A live secret leak once `BIFF_RELAY_TOKEN` carries CI-sourced secrets through this object — any accidental `logger.debug("%r", config)` or uncaught traceback previously printed the token in clear text.
- **`biff doctor`'s relay-reachability check now shares the same relay resolution chain `wall` and every other CLI command use**, including under `BIFF_RELAY_*` env overrides. Previously `doctor.py` read `config.yaml`/`config.local.yaml` independently, a second reader that PR #383 had to hand-patch by hand once already when `tls_handshake_first` was added.

### Fixed

- **`biff-notify.yml`'s notification message could carry a blank branch name for tag-triggered failures.** `github.event.workflow_run.head_branch` is `null` when the completed workflow was triggered by a tag push (e.g. a `Release` workflow gated on `on: push: tags:`), so the message read `"CI failed: Release on  — <url>"`. `BRANCH` now falls back to `github.event.workflow_run.head_sha` when `head_branch` is null.
- **`_apply_env_relay_overrides` no longer leaks a stale `tls_handshake_first` flag onto a new relay when `BIFF_RELAY_URL` and an auth env var (e.g. `BIFF_RELAY_TOKEN`) are set together.** The reset previously only fired when no auth var accompanied the URL change, but `biff-notify.yml`'s own documented CI shape sets both in the same `env:` block — exactly the case that skipped the reset, reopening the #383 TLS-negotiation footgun. `BIFF_RELAY_TLS_HANDSHAKE_FIRST` also now accepts explicit `"0"`/`"false"`/`"no"` values (previously it could only be turned on, never explicitly forced off, making "unset" and "explicitly false" indistinguishable) so an operator can still re-enable handshake-first for the new relay in the same `env:` block.
- **An auth-only env override with no resolved relay URL now fails fast instead of silently sending the credential to the public demo relay.** If only an auth var (e.g. `BIFF_RELAY_TOKEN`) fired and no relay URL was resolved from `BIFF_RELAY_URL` or the file layers, the token previously fell through to `_apply_demo_relay_default` and was sent to the shared demo relay (`tls://connect.ngs.global`) — a CI misconfiguration as small as a missing or typo'd `vars.BIFF_RELAY_URL` would leak a real secret to a public relay. `_apply_env_relay_overrides` now raises with a clear message instead.
- **The repo-scoping gate on `BIFF_RELAY_*` env vars was keyed on the merged `relay_url` (which includes `config.local.yaml`), blocking any developer with a personal relay entry in their gitignored `config.local.yaml`, not just repos with a team-committed relay.** A new `_ConfigFields.relay_committed` flag tracks whether the SHARED `config.yaml` itself declares `relay.url`, computed before `config.local.yaml` is merged in — the gate (and the `relay.allow_env_override: true` opt-in) now reads this instead of the merged value, matching the documented `config.yaml < config.local.yaml < env vars` precedence.

### Security

- **Hardened the `biff-notify.yml` CI workflow template deployed by `biff enable`.** GitHub Copilot review flagged real issues across the 8 downstream repos this template renders into: `actions/checkout` persisted `GITHUB_TOKEN` credentials into `.git/config` even though the very next step downloads and executes third-party code (`uvx --from punt-biff`) with that token in the job's environment; `uvx --from punt-biff` was unpinned, resolving latest at runtime; `timeout-minutes: 2` was too tight for `setup-uv` + a cold `uvx` install; and `setup-uv` wasn't caching. Fixed all four: added `persist-credentials: false` to the checkout step, pinned `punt-biff==1.15.2` in the `uvx` invocation, raised the timeout to 10 minutes (matching this repo's own workflow convention), and enabled `setup-uv`'s `enable-cache`. Also corrected the `actions/checkout` SHA — the prior pin resolved to `v4.3.1` mislabeled generically as `# v4`; the new pin (`3d3c42e5aac5ba805825da76410c181273ba90b1`) is `v7.0.1`, verified against `actions/checkout`'s tag refs and matching the SHA every other workflow in this repo already uses. Explicitly pinned `ref: ${{ github.event.repository.default_branch }}` on the checkout step rather than the triggering commit's SHA — a security review caught that this job only reads `.punt-labs/biff` (`.punt-labs/biff/enabled`, and `.punt-labs/biff/config.yaml` if the repo has one) to route the notification, so checking out the failing commit (which can be any branch that made a watched workflow fail, not just main) would let that branch introduce or rewrite `.punt-labs/biff/config.yaml` and redirect the notification, and the `github-actions` identity, to an attacker-controlled relay.
- **Reworded `biff-notify.yml`'s checkout-hardening comment to stop overclaiming `.punt-labs/biff/config.yaml` exists in every repo.** A follow-up review on downstream `biff enable` PRs noted most repos deploying this template only have `.punt-labs/biff/enabled` committed, no `config.yaml` — the comment now describes the general risk (an attacker-introduced `.punt-labs/biff/config.yaml`) rather than implying one is always present, and spells out the full paths (matching the workflow's own `sparse-checkout: .punt-labs/biff`) rather than referring to `config.yaml` generically.
- **Every `nats.connect()` call site now redacts auth credentials on connection failure, and no longer chains onto the raw exception at all.** `raise RelayConnectError(...) from None` inside an `except` clause does not clear `__context__` — the original exception, its traceback, and the frame locals it holds stay reachable to anything that walks `__context__` directly (a debugger, an APM integration, `traceback.format_exception(chain=True)`). Worse, `nats.connect(**options)` builds its own, separate `options` dict inside its own frame, so clearing the caller's `auth_kwargs` dict in a `finally` block could never reach it anyway. `NatsRelay._open_connection` (via a new `_dial` method) and `biff doctor`'s connectivity check now record only the failure's type and raise the redacted `RelayConnectError` *after* the `try`/`except`/`finally` handling the raw failure has fully completed — at that point no exception is "currently being handled," so `__context__` is genuinely `None`, not merely display-suppressed. `doctor.py`'s connectivity check no longer constructs a `RelayConnectError` at all — its raw connect failure was always caught and discarded by the retry loop, so there was nothing to redact once no chained exception is left to escape.
- **NATS URLs can carry `user:pass@` userinfo — three places embedded that raw URL verbatim in a warning, an exception message, or a `biff doctor` result instead of the same sanitized `host[:port]` representation `_ConnectionHealth` already used for its own log lines.** Extracted the sanitizer to a module-level `nats_relay.sanitize_relay_url` and wired it into `NatsRelay._dial`'s failure log/exception and `biff doctor`'s `_check_relay` success/failure messages.

## [1.15.2] - 2026-08-23

### Fixed

- **`NatsRelay` hung indefinitely connecting to a relay behind a TLS-terminating proxy (e.g. a load balancer's TLS listener in front of a plaintext `nats-server`)** (biff-ums). nats.py's default TLS mode is opportunistic: connect in plaintext, read the server's `INFO` line, then upgrade only if it advertises `tls_required`. A proxy terminating TLS itself expects a TLS `ClientHello` as the very first bytes on the wire, with no plaintext preamble, so the client sat forever waiting for an `INFO` line that would never arrive — every command (`biff who`, etc.) hung until killed. Added an explicit `relay.tls_handshake_first: true` config option (`.punt-labs/biff/config.yaml` or `config.local.yaml`) that starts the TLS handshake immediately instead of negotiating for it. This is deliberately **not** inferred from the `tls://` URL scheme — a first attempt at that approach was caught in review before shipping: `tls://` also addresses the demo relay's native-TLS `nats-server` (`connect.ngs.global`), which genuinely needs the opportunistic flow and breaks (`WRONG_VERSION_NUMBER`) if handshake-first is forced on it. Both deployment shapes are indistinguishable from the URL alone, so this is an operator opt-in, off by default — existing configs (including the zero-config demo relay default) are unaffected. `biff doctor`'s relay-reachability check reads the same setting. Verified against a live ECS Fargate `biff-relay` deployment behind an ACM-terminated Network Load Balancer: `biff who` hung before the fix, returns immediately after with `relay.tls_handshake_first: true` set.

## [1.15.1] - 2026-08-22

### Fixed

- **`ghcr.io/punt-labs/biff-relay` was amd64-only, failing to pull on Apple Silicon without an explicit `--platform` override.** v1.15.0's first published image only built for the GitHub Actions runner's native platform. Docker Desktop runs natively on arm64 on Apple Silicon, which most individual/team users targeted by this image are running. The `docker` job now builds and pushes a `linux/amd64,linux/arm64` multi-platform manifest via `docker/setup-qemu-action` + `buildx`.

## [1.15.0] - 2026-08-22

### Added

- **A self-hosted relay Docker image (`ghcr.io/punt-labs/biff-relay`) for individuals, small teams, and enterprise proof-of-value evaluation, replacing the shared demo relay's shared namespace with full isolation (biff-syr).** Wraps a pinned upstream `nats-server` with JetStream persistence (`VOLUME /data`), a loopback-only monitoring endpoint (never `EXPOSE 8222` — `/varz`, `/connz`, and `/jsz` have no auth of their own), and a `HEALTHCHECK` against `/healthz`. Individual and small-team use share the image and a `docker-compose.yml`; the enterprise tier additionally gets a minimal Kubernetes manifest set (`Deployment`, `PersistentVolumeClaim`, `Service`, optional Prometheus sidecar) with `exec`-based readiness/liveness probes, since the kubelet's `httpGet` probe can't reach a loopback-bound port from outside the pod's network namespace. The image never provisions biff's NATS streams — biff's own `NatsRelay` client creates `biff-inbox`, `biff-sessions`, and `biff-wtmp` idempotently on first connection, per DES-016. See [`docs/guides/self-hosted-relay.md`](docs/guides/self-hosted-relay.md) and DES-059 in DESIGN.md.
- **CI coverage for the `ghcr.io/punt-labs/biff-relay` Docker image itself (`tests/test_relay_image/`), closing the gap where the image shipped with zero automated tests and every PR #376 review check was a human running `docker build`/`docker run`/`wget` by hand.** A new `relay-image` job in `.github/workflows/subprocess-tests.yml` builds the image fresh from the PR's own `docker/` tree (never a published tag) on every push/PR, then exercises it end to end against a real running container: presence (`/who`), message write/read (JetStream WORK_QUEUE POP semantics), JetStream persistence across a `docker stop`/`start` cycle, and `entrypoint.sh`'s auth-refusal guard actually exiting 1 (not just Dockerfile parsing) for both a missing `authorization`/`accounts`/`nkeys` block and the unedited placeholder token. Gated behind a new `nats_docker` pytest marker so the default `uv run pytest` does not run it — it requires Docker, the same tradeoff tier 3c makes for a local `nats-server` binary.

### Fixed

- **Documentation across the repo still instructed users to create a `.biff` file, described `biff doctor` as running six checks, and named a `pip install biff`/`uv tool install --editable .` onboarding path.** `.biff` was removed in v1.13.1; the live config is `.punt-labs/biff/config.yaml` + `config.local.yaml`, and `biff doctor` now runs ten checks. Following the README's old "Create a `.biff` file" setup step, or `prfaq.tex`'s onboarding instructions, would not have worked. Corrected README.md, AGENTS.md, TESTING.md, DESIGN.md, DESIGN-INSTALLER.md, CLAUDE.md, docs/guides/INSTALLING.md, docs/guides/TROUBLESHOOTING.md, docs/guides/FAQ.md, docs/guides/CLAUDE_SETUP.md, docs/design/design-gap-analysis.md, docs/archive/biff_coordination_use_cases_v0.2.md, prfaq.tex, press-release-v0.11.4.tex, and research/agentic-engineering-landscape-2026.md.
- **A nested `claude` process sharing a topmost ancestor PID with its parent session could permanently lock the parent out of every Edit/Write.** A nested `claude` process — spawned explicitly (`claude -p` via a Bash tool call) or automatically (confirmed live: another plugin's own hook spawning a nested `claude` for review) — resolved to the same routing PID as its parent and overwrote the parent's session hint file. The parent's plan-gate then denied every edit for the rest of its life, and `/plan` appeared to succeed while writing to a key the gate would never read; the MCP server's NATS session key was silently wrong too. The session-hint file is now keyed on `CLAUDE_PID` — the owning claude process's own PID, delivered directly by Claude Code since 2.1.234 and distinct per nested process — instead of a process-tree walk that collapsed every nesting level onto one shared PID; falls back to the prior walk only when the env var is absent. (An earlier version of this fix read `CLAUDE_CODE_SESSION_ID` directly instead — that broke across `/clear`, since the long-lived MCP server's own copy of that variable is frozen at spawn time; caught before merge.) See DES-058.
- **`restore-dev-plugin.sh` committed internally, breaking punt-kit's release Phase 9.** Phase 9 re-stamps `plugin.json`'s version onto the files this script restores and commits the combined result itself — its documented contract is that the script stages but does not commit. This script always committed anyway, so by the time Phase 9 tried to commit there was nothing left staged and it failed with "nothing to commit," as happened on the v1.14.1 release (completed manually via PR #369). The script now stops after staging.

## [1.14.1] - 2026-08-21

### Fixed

- **`plugin.json`'s version silently drifted from `pyproject.toml` on every release.** `release-plugin.sh` swapped the plugin name (`biff-dev` -> `biff`) at tag time but never touched the `version` field, so the marketplace-facing plugin manifest stayed pinned to `1.13.0` through the v1.13.1 and v1.14.0 releases while PyPI and `install.sh` moved on. `release-plugin.sh` now syncs `version` from `pyproject.toml` alongside the name swap; `restore-dev-plugin.sh` no longer reverts the whole file from before that bump when restoring dev state, only the name field, so the version stays current on main between releases too. See biff-cbn (also covers propagating the release to the `claude-plugins` marketplace registry, tracked separately).

## [1.14.0] - 2026-08-21

### Fixed

- **Tier-3b NATS integration tests (`pytest -m nats`) no longer hang indefinitely on session teardown.** Every step of session shutdown (`_append_logout_event`, `_append_companion_logout_event`, `_release_relay`) made a NATS/JetStream round-trip with no ceiling of its own; nats-py reconnects indefinitely on a lost connection by design, so a best-effort teardown call issued while nats-py is mid-reconnect could block far past any nominal per-request timeout. Each of these calls is now wrapped in `asyncio.wait_for` with a bounded ceiling, so a wedged connection during shutdown costs a few seconds per step instead of hanging the whole test session.
- **A session whose teardown aborts partway (bounded by the fix above, or cut off by FastMCP's own 5s client disconnect timeout) no longer silently orphans its KV row.** Normal (non-signal) shutdown never wrote a reap-fallback sentinel — only the SIGTERM/SIGINT/SIGHUP signal handler did — so an incomplete `_release_relay` left the session dead but invisible, with no reaper coverage. `_lifespan_cleanup` now writes the same sentinel the signal handler uses before attempting teardown, and removes it only once the KV row is actually deleted, so this server's own reaper, another running server's, or the next startup's orphan sweep finishes the job.

### Added

- **`/who` gave no signal that a session had died without deregistering — the exact five-week `biff mcp` orphan DES-056 found was invisible on every presence surface (biff-b3e).** `live_sessions()` (biff-mue) correctly keeps a dead session's row out of the main table, but a session that shuts down cleanly *deletes* its own KV row — so a row still present but failing liveness is, by construction, a session that died without cleanup (killed, wedged, host vanished). Hiding that row outright traded a visible-but-misleading anomaly (a should-be-alive server showing `idle 5h`) for an invisible one: the operator lost the only cue that something had died. `/who` now appends a trailing footnote — `N sessions stopped responding (last seen 6m, 35d)` — reporting count and last-seen age for exactly those rows, never naming the user or tty (there is no fixed column here for an unbounded field to widen, so nothing needs sanitizing). The footnote uses a wider threshold than the 120s liveness window (`DEAD_REPORT_SECONDS`, 3x) so a session that merely missed one heartbeat tick (laptop sleep, GC pause) does not flap into and back out of the footnote before the next `/who` call. `/finger`, `is_live`, `live_sessions`, and which sessions render in the main table are unchanged. See DES-057.
- **`pytest-timeout`** now guards every test with a 120s ceiling (thread-based watchdog, dumps every thread's stack on expiry) so a future hang reports instead of wedging a developer's session.

## [1.13.1] - 2026-08-21

### Removed

- **The deprecated repo-root config files `.biff`, `.ethos/missions.jsonl`, and `.lux/config.md` (this repo's own copies, not the read paths), plus the now-unused `.biff.local` `.gitignore` entry.** `.biff` predates the `.punt-labs/biff/config.yaml`/`config.local.yaml` config location and is read by nothing — `is_enabled()` and the config loader only ever look under `.punt-labs/biff/`. `.ethos/missions.jsonl` predates `.punt-labs/ethos.yaml` + `.punt-labs/ethos/identities/`, which is what `resolve_agent_identity_from_disk()` and the ethos CLI integration actually read; nothing in this repo reads bare `.ethos/`. `.lux/config.md` is different: `is_lux_enabled()` in `src/biff/_stdlib.py` still reads exactly that path today — but this repo's own copy already had `display: "n"`, so the panel was already off for this repo; removing the file leaves that behavior unchanged rather than turning anything off. `.biff.local` was already gitignored (never tracked), so it isn't part of this diff — only its now-pointless `.gitignore` entry is; the file itself was deleted locally as a byproduct of this cleanup, not by this commit.

### Fixed

- **`write` could report "Message sent" for a message that was never delivered, with no error on either end (biff-0px).** `write` dispatched delivery via `fire_and_forget()` (DES-024) and returned its success string immediately, before delivery had even been attempted; a publish failure reached only a `logger.warning` line in `biff.log`, a channel the sender never reads. Delivery is now awaited, retried once from the first undelivered chunk on failure (never re-sending an already-delivered chunk), and a persistent failure returns an explicit, distinguishable failure string instead of the success string. `wall` and `talk` are unaffected — see the DES-024 amendment.

- **The "N unread"/"N new" count a caller reported for `read_messages` could disagree with the number of rows actually rendered (biff-9cz).** The count came from a separately polled tool-description marker (`get_unread_summary`, refreshed on a background tick) while the table came from a synchronous live fetch — two reads of the same mailbox at two different moments, structurally capable of disagreeing whenever a message arrived or was marked read in between. `format_read`/`format_read_dual` now derive their own count from the exact list they render, so the number a caller reports is always synchronized with what it's printed beside.

- **`read_messages` timing out was indistinguishable from a confirmed-empty inbox, and could persist unnoticed through an automated `/biff:poll` loop (biff-brn).** `read_messages` itself (not just the `/biff:read`/`/biff:poll` prompts) now retries once on a transport error before reporting (mirroring the observed recovery pattern — every occurrence cleared on the very next attempt) and returns an explicit "could not check mail" result — never an unhandled exception a caller might otherwise swallow — distinct from both success and a confirmed-empty inbox. The retry lives in the tool itself, not only in prompt instructions, for the same reason `write`'s delivery retry does: a retry that depends on an LLM correctly following prose on every invocation is a materially weaker guarantee than one the tool enforces. Because a client-side retry alone would make the underlying relay-timeout defect unmeasurable, `NatsRelay` now tracks cumulative (never-resetting) request/timeout counters, surfaced via `get_poll_status`, as a server-side record independent of which timeouts a caller happened to notice.

- **`_refresh_org_repos` — a non-critical, stale-tolerant background call — accounted for 70% of captured relay timeouts by polling every 60s heartbeat tick, tripping the shared connection's wedge-detection reconnect on behalf of unrelated user-facing calls like `read_messages` (biff-cf9).** Throttled to a 10-minute cadence, independent of the heartbeat interval, without touching the wedge-detection machinery (DES-041) itself.

- **`kill` on a biff MCP server did nothing but touch a file, leaking orphaned servers indefinitely (biff-teh).** `_active_lifespan`'s `_signal_handler` is registered for `SIGTERM`, `SIGINT` and `SIGHUP`; it wrote its reaper sentinel, did its best-effort relay cleanup, and then *returned*. Because `signal.signal()` replaces the platform's default terminate disposition, the process survived the signal — fully "handled" as far as the OS was concerned, with nothing actually exiting. `SIGHUP` is what a closing terminal sends, so a Claude Code session whose terminal went away left a running orphan rather than shutting down, and orphans accumulated with no upper bound: one `biff mcp` process was found still running five weeks after its parent died, holding a log file descriptor, with no `claude` ancestor at all. The handler now restores the default disposition and re-delivers the signal to itself, terminating at the kernel level with the standard 128+signum status; the sentinel and cleanup have already run and are on disk by that point. `sys.exit()` was implemented first and rejected on evidence, and the reason is worth recording because it is the obvious fix: `SystemExit` *does* unwind correctly out of the blocking selector call inside asyncio's event loop (confirmed with a stack dump taken from inside the handler), but the MCP stdio transport reads stdin on a **non-daemon** AnyIO worker thread blocked in a real `read()` on a stdin that will never see EOF — exactly the state of every real orphan — and CPython's interpreter shutdown joins every non-daemon thread before the process exits, so a clean `SystemExit` still hangs forever on that join, silently, with no error and no traceback. Verified against real subprocesses receiving real signals: all three now exit in roughly 0.2s with the correct return codes. See DES-056.

- **The `IDLE` column in `/who` and the `idle` field in `/finger` were structurally incapable of showing anything but `0m` (biff-liu).** Both read `UserSession.last_active`, which the background heartbeat rewrites to `now()` on every tick regardless of whether anything happened. Compounding it, both surfaces render only sessions that heartbeated within `PRESENCE_LIVENESS_SECONDS` (120s), so every visible row had a `last_active` under two minutes old by construction — all sixteen rows read `0m` simultaneously in practice. `last_active` was answering two questions with different answers: `is_live()` needs "the process is alive", which the heartbeat serves correctly, while the idle display needs "someone is actually doing something", which the heartbeat destroys. The operator cost was not cosmetic — a Claude session orphaned overnight displayed `idle 0:00` beside a plan that was five weeks stale and was read as an active agent. A new `UserSession.last_tool_at` is written only on real tool invocations and is what the idle display and the `/who` and `/finger` sort orders now read; `last_active`, `is_live`, `PRESENCE_LIVENESS_SECONDS` and `live_sessions` are unchanged, so which sessions appear and which are hidden is exactly as before. The field is never `Optional` — it is initialised at registration, so a session nobody has touched reports time since it started — and a before-validator backfills it from a record's own `last_active` when reading a record written by an older server, rather than from `now()`, so an upgrade cannot produce an epoch-era idle time. `last_active` was deliberately **not** renamed to `last_heartbeat` despite reading better: the KV record is a wire format shared across a mixed-version fleet, and an older server writing heartbeat semantics into a field a newer server reads as activity would silently corrupt idle times — the exact bug class being fixed. Every writer of either timestamp was audited; the CLI command surface (`plan`, `tty`, `mesg`) was initially missed and would have shown a *monotonically growing* idle time on an actively-used interactive REPL, replacing one wrong number with another. Those three writers now share one construction path in `commands/_session.py`. See DES-056.

- **`/who` and `/finger` could disagree about which repo a session was in (biff-hvi).** `/who` renders `session.repo` while `/finger` renders `session.pwd` — two independent fields on one KV record with nothing reconciling them. When the record was missing, `commands/plan.py`, `commands/mesg.py` and `commands/tty.py` each rebuilt it from the *calling* process's environment, setting `pwd` from that process's cwd and omitting `repo` entirely so it defaulted to empty; `server/tools/_session.py` then backfilled `repo` from the server's config but never corrected `pwd`, leaving the two fields sourced from two different processes. Observed live: one session reported `punt-labs/lux` in `/who` and `.../vox` as its `Dir` in `/finger` at the same moment. An empty `repo` also dropped the record out of `get_sessions_for_repos()` visibility filtering and out of `resolve_tty_name`'s local-repo tiebreak. Separately, `plan.py` and `mesg.py` hardcoded `tty_name="cli"`, discarding the claimed `ttyN` and making the session unaddressable as `@user:ttyN` — the same defect class (biff-dzqc) that `server/tools/_session.py` explicitly guards the MCP path against, with no equivalent guard on the CLI path. All three now build the record through the shared `commands/_session.py` helper with `repo`, `tty_name`, `pwd` and `hostname` populated consistently in one place; the triplicated construction is why this rotted. `LocalRelay.heartbeat` also no longer writes a stripped `UserSession(user, tty)` record when the session is missing, matching `NatsRelay.heartbeat`, which documents why it refuses to.

- **The entire tier-3 subprocess test suite had been dead, and nothing reported it (biff-r91).** All 22 tests in `tests/test_subprocess/` errored on collection with "No such option: `--transport`": the fixture spawned `biff serve --transport stdio`, but `serve` is HTTP-only and stdio moved to the separate `mcp` command when the CLI was split. Tier 3 is deselected by default (`pyproject.toml` `addopts`) and CI runs only tiers 1–2, so the entire wire-protocol, CLI-argument and process-lifecycle tier was silently non-functional for an unknown length of time. Fixing the fixture surfaced further rot behind the collection error: the expected tool set predated the `talk`, `biff_relay` and poll-config tools, and three tests asserted that plan text appears in `/who` output — behaviour tier 2 already documents as moved to `/finger`. Those assertions now check `/finger` rather than being dropped, so the coverage moves to the surface that owns it. The tier passes 25 tests, including the new signal-handling regressions above.

- **`_run_signal_cleanup_steps`'s own failure-reporting write could itself raise and skip the terminating `os.kill()`.** The `os.write(2, ...)` call used to report a cleanup step's failure (chosen over `logging` because a signal handler taking the logging module lock can deadlock — see biff-teh above) was unguarded; a closed or invalid fd 2 raises `OSError` out of that write, which escaped the cleanup loop and prevented the handler from ever reaching `os.kill()` — reintroducing the orphan-process bug the surrounding fix exists to close, specifically on the failure path. The write is now wrapped in `contextlib.suppress(OSError)` so a failure to report a failure can never block termination.

- **REPL `talk` never advanced `last_tool_at`, so a long-lived talk conversation showed idle time climbing while the operator was actively talking.** `_set_talk_plan`/`_clear_talk_plan` and the standalone `biff talk` command wrote `plan` via a bare `session.model_copy(...)`, bypassing the `update_current_session` helper that `plan`/`tty`/`mesg` route through. All three now go through `update_current_session`, matching MCP `talk`, which already refreshed `last_tool_at` correctly.

## [1.13.0] - 2026-08-20

### Changed

- **The shippable plugin surface moved to `plugin/`, so a marketplace install fetches only the plugin.** `.claude-plugin/`, `commands/`, and `hooks/` now live under a single `plugin/` directory, which lets the marketplace entry use Claude Code's `git-subdir` source (`"source": "git-subdir"`, `"path": "plugin"`). That source is a blobless partial clone plus `git sparse-checkout set --cone plugin`, so an install stops fetching whole directories: `src/`, `tests/`, `docs/`, `scripts/`, `research/`, `spikes/`, `.github/`, `.beads/`, and this repo's own `.punt-labs/` working data and `.claude/` dev config are all absent. Measured against this branch on GitHub: 66 files / 1.4 MB of working tree (3.3 MB including `.git`) versus 327 files / 5.2 MB (7.1 MB including `.git`) for an equivalent shallow full clone — 5x fewer files and a 3.7x smaller working tree. Note that cone mode always materializes the files sitting in the *repo root*, so roughly 1.2 MB of root-level documents (`DESIGN.md`, `CHANGELOG.md`, `prfaq.pdf`, `prfaq.tex`, `press-release-v0.11.4.pdf`, `uv.lock`, `README.md`) still travel with an install; `plugin/` itself is only 208 KB. Shrinking that remainder means moving root documents into a subdirectory, which this change does not attempt. Nothing in the surface reaches outside itself at runtime — the MCP server is the `biff` binary on `PATH` from PyPI, and every hook script depends only on `$HOME`, `biff-hook`, and the consumer repo's `.punt-labs/biff/enabled` marker — and `${CLAUDE_PLUGIN_ROOT}/hooks/*.sh` in `hooks.json` stays correct because the whole `hooks/` directory moved together. One consequence for anyone working in this repo: `${CLAUDE_PLUGIN_ROOT}` is now `plugin/`, so a development install is `claude --plugin-dir <repo>/plugin` rather than `--plugin-dir <repo>`. No user-visible behavior change; existing installs are unaffected until the marketplace entry is repointed. See DES-055.

### Added

- **`tests/test_plugin_surface.py` enforces that the plugin surface never reaches outside `plugin/`.** The `git-subdir` install materializes `plugin/` and nothing else, so a runtime path pointing at a sibling directory (`assets/`, `scripts/`, `src/`) resolves on a developer's full checkout and is simply absent on an installed plugin — a hook that references one fails silently rather than loudly. The tests walk every text file in the surface, collect the paths it addresses through `${CLAUDE_PLUGIN_ROOT}` and through `session-start.sh`'s script-relative `$PLUGIN_ROOT`, require each to exist inside `plugin/`, and require every `*PLUGIN_ROOT*` assignment in the hooks to derive from `dirname`/`BASH_SOURCE`. That last check is a whitelist rather than a hunt for `git rev-parse`, for two reasons: ten hooks legitimately call `git rev-parse --show-toplevel` to locate the *consumer's* repo, and a blacklist cannot enumerate the launderings — the two-step `ROOT=$(git rev-parse --show-toplevel); PLUGIN_ROOT="$ROOT/plugin"` evades any pattern that inspects only the assignment line, while failing the whitelist by construction (verified with that exact form injected). Containment is asserted against the *resolved* path before existence is checked, because `${CLAUDE_PLUGIN_ROOT}/../src/foo` exists on a developer's full checkout and is absent on an install — a bare existence check would pass for precisely the escape being hunted. Verified to fail on both an injected `${CLAUDE_PLUGIN_ROOT}/assets/nope.sh` and an injected `${CLAUDE_PLUGIN_ROOT}/../src/biff/config.py`, not merely to pass today.

- **`make lint` and the Lint workflow run `shellcheck` on the shell surface.** The plugin's nine hook dispatchers, the `curl | sh` installer, and the two release scripts had no lint gate locally or in CI, so a broken path in a shell script surfaced only at runtime on a user's machine. Both entry points run the same command (`shellcheck plugin/hooks/*.sh install.sh scripts/*.sh`), and the surface passes with no suppressions.

### Fixed

- **The SessionStart hook no longer tells you it installed the statusline when it did not, and no longer corrupts its own JSON when it did.** `biff install-statusline` was invoked as `biff install-statusline 2>/dev/null || true`, followed unconditionally by the "Installed biff statusline (wraps existing)" line in `additionalContext` — so a failure was reported to the user as a success, and because a failure leaves the stash file absent, the hook retried and re-lied on every subsequent session. Independently, the suppression covered only *stderr*: the command prints `Installed.` on **stdout**, which is the channel Claude Code parses as the hook's JSON result, so even the success path emitted `Installed.` ahead of the JSON block and produced unparseable output. The output is now captured rather than suppressed — stdout stays pure JSON, the success line is emitted only on exit 0, a failure is written to stderr with the captured reason, and `additionalContext` says "biff statusline install FAILED (see hook stderr)". Verified on both paths: the success path's stdout parses as JSON, and a failing `biff` on `PATH` yields exit 0, valid JSON, the FAILED line, and the reason on stderr.

- **`restore-dev-plugin.sh` could commit a "restored" dev state with no dev commands in it.** The `git add plugin/commands/` ran unconditionally as `... 2>/dev/null || true`, where the suppression existed to tolerate the case where the parent commit had no commands directory — but it equally swallowed a genuine add failure in the case where commands *were* restored, and the commit then shipped without them while reporting success. The add now lives inside the same `ls-tree` branch as the checkout that populates the directory, with no suppression, so a real failure aborts under `set -e`.

- **`release-plugin.sh` could ship a prod release-prep that never stripped the `*-dev` commands.** The `find "$COMMANDS_DIR" -name '*-dev.md' -print0` runs inside a process substitution, where `set -e` does not see its failure, so a missing or wrong `COMMANDS_DIR` silently produced zero matches, took the "No -dev commands found — name swap only" branch, and committed a release-prep with all 12 dev commands still present. A preflight now aborts when the directory does not exist.

- **`tests/test_repl_readline.py::test_loads_history_file` failed on every libedit build of Python, and the class was overwriting the developer's real REPL history.** The test hand-wrote `who\nfinger @kai\n` and asserted readline had loaded two entries; libedit (macOS, and the uv-managed CPython this repo runs on) only recognizes a history file carrying its own `_HiStOrY_V2_` header, so the plain-text fixture loaded zero entries. The fixture is now written by `readline.write_history_file`, i.e. in whatever format the linked backend reads back — production code was never affected, because `setup`/`_save_history` round-trip through the same backend. Separately, `setup()` registers an `atexit` handler that re-reads the module global `_HISTORY_PATH` at process exit, long after a test's `patch` has been undone, so every test in the class was queuing a write to `~/.punt-labs/biff/repl_history` with whatever the tests had pushed into readline; an autouse fixture now patches `atexit.register` for the class.

- **A relocated plugin surface can no longer turn `tests/test_server/test_instructions.py` into a green run of skips.** Its `_DEV_PLUGIN` probe (`(_COMMANDS / "poll-dev.md").is_file()`) exists so the dev-command assertions stay valid after `release-plugin.sh` deletes the `*-dev.md` files for a release — but a *wrong* `_COMMANDS` path is indistinguishable from that state, so three assertions silently became "dev commands are removed in a prod release build" skips. The module now raises at collection when the commands directory is absent.

## [1.12.3] - 2026-08-19

### Fixed

- **`claude plugin install biff@punt-labs` no longer fails for users without a GitHub SSH key.** Claude Code clones plugin repos with `--recurse-submodules`, and this repo carried a `.punt-labs/ethos` submodule pointing at `git@github.com:punt-labs/team.git`. SSH authentication fails before repo visibility is consulted, so `punt-labs/team` being public did not help — every keyless install aborted with `fatal: clone of 'git@github.com:punt-labs/team.git' into submodule path ... failed`. The submodule is removed rather than switched to an HTTPS URL, which would have fixed the auth failure but still shipped 1.1 MB of internal identity data (246 files: identities, personalities, writing styles, roles, talents, teams) to every user's disk.

### Removed

- **The `.punt-labs/ethos` git submodule and `.gitmodules`.** One file is retained as ordinary tracked content in the submodule's place: `.punt-labs/ethos/identities/claude.yaml` (248 bytes), the only file biff's own runtime reads from that registry. `resolve_agent_identity_from_disk()` (DES-040) needs it to resolve agent-first identity for a session in this repo, and `_known_agent_github_logins()` (DES-053) needs it for the bot-login cross-check — `claude.yaml` is the sole `kind: agent` identity in the whole registry carrying a `github` field, so it alone supplies that check's rejection set. Nothing in the identity-resolution code changed; the fail-closed handling of a declared-but-uninitialized submodule still applies to any *other* repo biff inspects. Developers who want the full org roster locally can clone `punt-labs/team` into `.punt-labs/ethos/`; `.gitignore` keeps it untracked.

## [1.12.2] - 2026-08-09

### Security

- **A malicious `agent_id` on the `SubagentStart` hook payload can no longer overwrite the leader's session hint or chmod an unintended directory.** `agent_id` arrives on hook stdin (untrusted) and was composed directly into a filesystem path in `session_id._agent_hint_path`; `pathlib.Path`'s `/` operator honors `..` and absolute components, so `agent_id="../{pid}"` would resolve into and overwrite the leader's `sessions/{pid}.json`, and `agent_id="/tmp/pwned"` would write there and — via `_write_to`'s parent `chmod(0o700)` — tighten permissions on the traversed directory. `hook._capture_subagent_hint` now validates against the same safe charset the plan-marker path uses (`[0-9a-zA-Z_-]{1,128}`, exposed as `session_id.is_safe_agent_id`) and fails closed (log warning, no-op) at the trust boundary; `session_id._agent_hint_path` re-validates and raises `ValueError` as defense-in-depth; `write_agent_hint` additionally refuses any target whose resolved parent is outside `sessions/{claude_pid}/` before `_write_to`'s mkdir/chmod can amplify the traversal.

### Fixed

- **The `PreToolUse` plan gate no longer denies edits from a linked worktree, a dispatched subagent, or a CLI-only session, and one session's `SessionStart` can no longer wipe a concurrent sibling session's plan (biff-ar1, biff-om9).** The `plan-active` marker the gate reads was keyed by worktree root alone, with no session dimension — three independently-observed failure modes traced back to that one gap. Root resolution moves from `git rev-parse --show-toplevel` (which reports each worktree's own nearest root, isolating a repo's main checkout from its linked worktrees) to `git rev-parse --git-common-dir`'s parent (`_stdlib.get_repo_common_root`), which resolves to the same absolute path from either; the hook also now threads its own delivered `cwd` through instead of trusting the ambient process cwd, closing a second, independent manifestation where a dispatched subagent's hook subprocess inherited its outer session's directory rather than its own (biff-if2). The marker gains a session-identity dimension — file layout is now `plan/{identity_or_"shared"}` instead of one flat file — so `SessionStart` now clears only its own identity's marker, not every concurrent session's (om9's core mechanism), and the gate resolves identity preferring a dispatched subagent's own `agent_id` over its leader's `session_id` (both share one OS process; a new `SubagentStart` hook captures the subagent's own identity so it's distinguishable). `commands/plan.py`'s `plan()` (what `biff plan` calls) now writes/clears the marker directly — before this, only the MCP `plan` tool did, so a CLI-only session (every ethos-mission worker in this org) could run `biff plan` and see success while the gate kept denying every subsequent edit. `_detect_collisions()` and the wall/plan hint-file coordination also move to the repo-common-root, so a repo's linked worktrees are treated as one coordination unit rather than isolated islands, per an explicit operator-ratified scope decision. The server side follows through: `ServerState` gains `repo_common_root` (populated by `_load_base_config` via `get_repo_common_root`), and the two consumers that were writing what a hook later reads under a different hash — `server/tools/wall.py`'s `_update_wall_marker` and `server/app.py`'s active-session marker (third line, which `_detect_collisions` compares against) — now use it, so a `/wall` posted from a linked worktree reaches every linked worktree of the same repo and two sessions in different linked worktrees are detected as colliding. `state.repo_root` deliberately stays the nearest-worktree toplevel for the three consumers that write committed per-worktree files (`biff_toggle`, `biff_relay`, `poll_config`). **Breaking, self-healing on-disk format change**: the marker file layout changed from a single `plan-active` file to `plan/{identity}`; a `plan-active` file left by a pre-upgrade session is simply not read by the new code, and the existing graceful-allow/fail-closed paths (DES-051) make the resulting spurious deny recoverable (re-run `/plan`) rather than silent — no migration was needed or written. See DES-054.

- **The `biff` CLI no longer silently identifies as a bot account when `GH_TOKEN` is pinned to one (biff-if2).** `load_cli_config()` resolved identity via `gh api user`, which reads whatever `GH_TOKEN` is active in the shell — env wins over the `gh` keychain. Every Claude Agento session sources a bot PAT into its shell for its whole lifetime (org CLAUDE.md), so any `biff` CLI invocation from that shell, by a human or otherwise, resolved as the bot. CLI identity resolution now cross-checks the resolved GitHub login against every `kind: agent` identity's `github` field in `.punt-labs/ethos/identities/*.yaml`; a match is rejected and resolution falls through to the OS username (or a clear error naming the rejected bot login) instead of silently returning the bot's identity. The cross-check also fails closed: if any identity file in `.punt-labs/ethos/identities/` can't be read or parsed (permission error, corruption, invalid YAML), the scan is treated as incomplete and the resolved GitHub login is refused rather than trusted — the CLI falls back to the OS username with a logged warning explaining why, instead of an empty scan silently reopening the same hole. The fail-closed path now also covers an ethos submodule that's declared in `.gitmodules` but was never checked out (`git clone` without `--recurse-submodules`, or `git worktree add`, which never initializes submodules): the identities directory is absent either way, but only "no ethos integration at all" is safe to treat as a confirmed-empty scan — an uninitialized submodule is unverifiable and now triggers the same OS-username fallback and warning as a corrupted identity file, instead of silently trusting the bot's login. The `.gitmodules` check itself now fails closed too: an unreadable or non-UTF-8 `.gitmodules` used to be silently treated as "no submodule declared" (via a bare `except OSError: return False`), which for a `.gitmodules` that in fact declared the submodule would have silently trusted an empty, "complete" scan — the exact hole this decision closes, reopened one function later. It's now classified `UNVERIFIABLE` and fails closed with a logged warning, the same as a corrupted identity file. See DES-053.

- **CJK and emoji no longer overflow the 80-column wrap on `who`/`read`/`wall`/`finger`/`talk` (biff-2sw).** The formatting layer measured line width by counting Python code points, so wide glyphs (CJK ideographs, most emoji) — which render at roughly 2 terminal cells each — were undercounted by half, and a line of wide-glyph text could run well past the 80-column table width with no wrap applied. Width measurement and wrapping now use `wcwidth` to count actual terminal cells: `visible_width` sums per-character cell widths instead of `len()`, a new `wrap_cells` primitive wraps by cell budget (including a cell-aware hard break for an unbroken run of wide glyphs longer than the line), and label truncation (`clip_to_width`) clips by cell width instead of code points. `talk`, which had its own independent wrap and truncation logic, now shares the same primitives as `who`/`read`/`wall`/`finger` instead of reimplementing them. `format_wall`'s body and `format_tty_block`'s (`/finger`) plan/host/dir lines were initially missed — they interpolated raw text with no `wrap_cells` pass — and are now wrapped like every other surface; `format_user_header`'s `Login:`/`Name:` column also switched from code-point (`:<38s`) to cell-width padding for the same reason. Three more sibling gaps surfaced on a follow-up sweep of every `who`/`read`/`wall`/`finger`/`talk` call site: the `/wall` **post confirmation** (both the MCP tool and the CLI) built its own raw `f"Wall posted ({remaining}): {message}"` line instead of routing through a wrapped formatter — fixed by a new shared `format_wall_confirmation`; `biff status`'s `wall: sender: text (remaining)` line had the same defect — fixed by `format_wall_status_line`; and `talk`'s accept/send confirmations quoted the caller's own outgoing message inline (`Sent: "…"`) with no wrap, as did the CLI's unread-backlog print (`format_talk_messages`) — fixed by a new `format_talk_echo` helper and by routing `format_talk_messages` through the existing `format_talk_line`. Separately, `_break_long_word`'s hard-break loop and `clip_to_width`'s truncation loop measured raw, un-stripped characters instead of ANSI-stripped ones like `visible_width` does, so an ANSI-decorated token needing a hard break or clip could split or truncate mid-escape-sequence; both now strip ANSI up front before measuring, matching `visible_width`. Two more gaps surfaced on a fourth review pass: the `/plan` confirmation — both the CLI (`biff plan`) and the MCP tool, including the `source="auto"` "Plan unchanged (manual)" no-op — interpolated the raw plan text directly into the response, bypassing sanitization and wrapping entirely; all three sites now route through `format_talk_echo`. And `format_wall`, `format_wall_confirmation`, `format_wall_status_line`, and `format_talk_echo` rendered a blank, successful-looking confirmation for a body made entirely of control/escape characters (non-empty on the wire, but stripped to nothing by `terminal_safe`) — all four now render an explicit "message contained no printable text" fallback instead of silently dropping the sender's message, matching the guard `format_talk_line` already had.

- **`/plan` no longer reads as an invitation to paste a multi-step task plan.** Neither the MCP tool description nor the `/biff:plan` slash command signalled that this field is the classic Unix `finger`/BSD `.plan` one-line status, not a task-plan document — both now name the convention explicitly, state it is not a todo list or step-by-step breakdown, and give a concrete one-line, ~40-character guideline.

- **The between-prompt REPL `📢 WALL` banner now wraps CJK/emoji-heavy text and shows the same control-only fallback as every other wall render site (biff-2sw).** `NotifyState.check` (`repl_notify.py`) was the one remaining wall-text render site the sweep above missed — it built the live "new wall arrived" line with a bare `terminal_safe` call and no `wrap_cells` pass, so a wide-glyph wall post could overflow 80 columns unwrapped and a control-only post rendered as a silent, empty-looking banner. It now routes through `visible_text` and wraps like `format_wall`/`format_wall_confirmation`/`format_wall_status_line`, with the banner's ANSI color codes applied around the whole composed block rather than per line.

- **A forged wall sender can no longer blow up `format_wall`/`format_wall_status_line` (biff-2sw).** `WallPost.from_user` has no `max_length`, and unlike `format_talk_line`/`format_talk_end`, neither wall formatter capped the sender before rendering it: `format_wall` embedded it raw into one unbounded header line, and `format_wall_status_line` fed it straight into the wrap-width budget, so a long sender collapsed that width toward 1 and exploded the body into one hard-broken line per glyph, each carrying a sender-sized indent — the same O(label x body) amplification `format_talk_line` already guards against. Both now clip the sender to `_MAX_LABEL_WIDTH` via `clip_to_width`, matching the talk formatters. `format_wall_confirmation` never echoes a sender back to the poster, so it needed no change.

- **A whitespace-only message no longer gets the "no printable text" fallback it never earned, and a control/whitespace-only talk message no longer vanishes for the recipient.** `format_talk_echo`, `format_wall`, `format_wall_confirmation`, and `format_wall_status_line` decided whether to show the "message contained no printable text" fallback by checking `not text.strip()` on the neutralised text — but `terminal_safe` leaves whitespace untouched (spaces are printable), so a message of pure spaces hit that fallback anyway, falsely implying content was stripped when nothing was. A new shared `visible_text` helper distinguishes the two cases: text `terminal_safe` actually reduced to nothing gets "(message contained no printable text)"; text that was whitespace-only to begin with and stayed that way gets "(message had no visible content)". Separately, `format_talk_line` (the recipient-side talk renderer) and `format_agent_drain` (the `talk_read`/`talk_listen` MCP surface) rendered nothing at all for a control-only or whitespace-only body — the sender's confirmation said the message had no visible content, but the recipient saw no line, no arrow, no indication anything arrived. Both now render the same fallback line, naming the sender, that the confirmation shows; a truly bodiless frame (an accept, or an invite with no opening line) still renders nothing.

- **A message of bare combining marks or a lone variation selector rendered as if it were real content.** `visible_text`'s first-pass fix used `text.strip()` truthiness to decide whether anything survived sanitization, but a run of combining accents or an isolated variation selector (Unicode categories Mn and the FE0x block) passes Python's `str.isprintable()` and isn't whitespace, so it survived `.strip()` untouched and was echoed as legitimate content — even though it occupies zero terminal cells and this codebase's own `visible_width` already knew that. The discriminator now checks `visible_width(text.strip()) > 0` instead of string truthiness, so it agrees with the width metric every wrap/clip decision in this module already trusts; ordinary text, including CJK and emoji, is unaffected.

- **A forged wall sender could trigger an expensive real TTS synthesis request on every teammate's session (biff-2sw).** `refresh_wall`'s vox announcement (`Wall from {sender}: {text}`) bypassed `sanitized_sender` and passed `WallPost.from_user` — which has no `max_length` on the wire — through `terminal_safe` alone, straight into subprocess argv for `vox unmute`. A giant or forged `from_user` reached every vox-enabled teammate's TTS provider unbounded, alongside a risk of `OSError`/E2BIG on extreme input. It now routes through `sanitized_sender`, matching every other wall render site fixed above.

- **A forged identity field could blow up `who`/`last`/`read`/`finger`, not just `wall`/`talk` (biff-2sw).** The sender-capping fix above only reached `format_wall`/`format_wall_status_line`/`format_talk_line`; `format_who`, `format_last`, `format_read`, and `format_read_dual` still built their `FROM`/`NAME`/`HOST` fields from `UserSession`/`SessionEvent`/`Message`'s uncapped `user`/`tty_name`/`hostname`/`from_user`/`from_tty` fields with a bare `terminal_safe` call. `who` and `last` render every column `fixed=True` with no wrap column to absorb overflow, so one forged session or login event widened `NAME`/`HOST` for every row in the table, not just its own — O(rows × forged length) output from a single `/who` or `/last` call. `read`'s `FROM` column is fixed too, but `MESSAGE` is the shared variable/wrap column, so an oversized `FROM` instead collapsed the wrap budget toward its floor for every message in the unread backlog — the same O(label × body) amplification already fixed for `talk`, but multiplying across the whole inbox rather than one line. A new `sanitized_address` (a `user:tty`-shaped sibling of `sanitized_sender`, sharing its clip-the-whole-composed-string logic) now bounds the `NAME`/`FROM` address in all four functions, and a direct `clip_to_width` bounds `HOST` in `who`/`last`. `format_user_header`'s `Login:`/`Name:` line had the matching defect — `fmt_cell` pads to width but never truncates — and is fixed the same way.

## [1.12.1] - 2026-08-05

### Changed

- **`talk` orchestration lives once in `commands/talk.py`, ending the MCP/REPL duplication (biff-uin).** `talk` was the only biff command without a `commands/` module: its accept / invite / send / end decision logic was copied between the MCP tools (`server/tools/talk.py`) and the REPL modal loop (`__main__.py`), and the copies drifted (a trigger wired twice, biff-9la). The decision logic now lives in a single `commands/talk.py` behind a structural `TalkContext` protocol that both `CliContext` and `ServerState` satisfy — `resolve_target`, `accept_invite`, `invite`, `send_line`, `end_or_cancel`, `publish_auto_accept`, and the `talk` dispatcher, each a pure async action returning `CommandResult`. Both front-ends delegate to it: the MCP tools wrap each call with a `refresh_talk` description push; the REPL keeps its interactive prompt/plan/modal-loop shell but routes every state action through the shared kernel. Behavior-preserving except for two minor REPL notice-wording changes, now unified with the shared kernel's phrasing: a transient invite-publish failure prints "Could not reach X — invite not sent; try again." (was "talk not started."), and a transient connected-send failure prints "message not sent; try again." (was "not sent; try again.").

### Fixed

- **The `biff-notify.yml` CI-notification workflow now resolves its action and watches the right workflows in every repo (biff-9fb).** The template deposited by `biff enable` shipped two defects to all repos. It pinned `astral-sh/setup-uv@e58605a9` (a SHA that does not exist on GitHub — the API returns HTTP 422), so the notify job failed to resolve the action on first trigger; it is repinned to `c771a70e` (v9.0.0, verified resolvable). It also hardcoded `workflows: ["Lint", "Tests", "Docs"]` — biff's own workflow `name:` fields — but `workflow_run` matches a workflow's `name:` field, so in any repo whose workflows are named differently the trigger watched nothing or the wrong set (public-website's are Build/Docs/Lint). `biff enable` now renders the watched list from the target repo's own `.github/workflows/*.{yml,yaml}` top-level `name:` fields (sorted, unique; excluding the notify workflow itself), with an empty list plus an explanatory comment when there are no sibling workflows yet. A repo whose workflow names change re-renders on the next enable.
- **A `/tty` rename no longer leaves a later `talk` invite advertising a stale, unresolvable reply address (biff-uin).** The MCP `tty` rename tool updated the session row and the tool-description name but not the shared `TalkState`, so after a rename a `talk` invite embedded the pre-rename tty in its "reply with: talk user:ttyN" hint — and since DES-035 releases the old name, the peer could not resolve it. The rename now also syncs `state.talk` (matching the CLI `tty` command and session startup), so the invite hint and the outgoing frame's `from_tty` both carry the current name.

## [1.12.0] - 2026-07-26

### Changed

- **Enablement is committed repo policy — the `.punt-labs/biff/enabled` marker replaces the per-user `config.local.yaml` `enabled:` key (biff-qmd).** Biff is a whole-team tool, so whether it is on for a repo is a property of the repo, not of each contributor's machine. A single git-tracked marker file `.punt-labs/biff/enabled` is now the one source of truth (punt-kit `tool-enable-disable.md` §2.7): `is_enabled()` and all ten shell hook gates test the marker's presence **and** that `biff` is on `PATH`, so a fresh clone of a marker-enabled repo on a machine without biff installed is a graceful no-op, never a hook error (§2.11). The command surface standardizes on `enable | disable` verbs — `biff enable` / `biff disable` at the CLI and `/biff enable` / `/biff disable` in Claude Code, both writing/removing the same marker. The verbs never run git; commit the marker via a PR like any repo change so every contributor participates. The retired gitignored `enabled:` yaml key no longer turns biff on; `config.local.yaml` remains for other per-user overrides (relay auth, poll interval). `mesg y|n` is unchanged — it is the separate per-user "do I receive messages right now" layer, not repo enablement. See DES-052.

### Removed

- **Auto-activation is gone — biff no longer turns itself on at first tool use (biff-qmd).** The `lazy_activate` / `auto_enable` path (which wrote enablement config and returned a restart prompt the first time any tool ran in a dormant repo) is removed. Enablement is explicit only, via the `enable`/`disable` verbs above. Calling a tool in a disabled repo now returns a concise, actionable notice — "biff is disabled in this repo. Run `biff enable` (or /biff enable), then restart Claude Code." — instead of a silent no-op, so the agent learns why nothing happened and how to fix it (the `enable`/`disable` and relay/poll-config tools stay usable while disabled so you can turn biff on). The activity-tracking that `auto_enable` also performed (keeping the poller responsive) is preserved by a dedicated internal decorator.
- **The PreToolUse edit gate no longer depends on beads or `bd` (biff-84a).** The gate is now plan-only: an active session with no plan denies (`/plan <what you're working on>`, then retry); a set plan allows. The bead half — the `bead-active` marker, the `bd list` re-query in `check_bead_in_progress`, and the claim/close marker maintenance in the PostToolUse Bash hook — is deleted. Biff is a communication tool; coupling its edit gate to beads made every edit depend on `bd` being installed, reachable, and consistent, and created a phantom-claim staleness problem (biff-84a) that no cache fully closes. Removing the coupling deletes that problem by construction. The `claude-code-biff.tex` Z model is amended to match (`beadClaimed`, `ClaimBead`, `CloseBead` removed; `PreToolHookAllow` gates on `planSet = ztrue` alone; fuzz + ProB clean). The lux beads-board refresh nudge and `/plan` bead-id expansion — soft, optional integrations — are unaffected. See DES-051.

### Added

- `install.sh` accepts `--no-plugin` (and `BIFF_NO_PLUGIN=1`) to install the
  biff CLI and MCP server while skipping the Claude Code plugin, for non-Claude
  harnesses and plugin-blocked orgs. Missing `claude`/`git` auto-skips the
  plugin instead of aborting; the CLI still installs. Unknown flags exit 2 with
  usage. Per punt-kit `install-cli-only.md`.
- **`biff install` registers a user-scope agent guide and imports it into `~/.claude/CLAUDE.md` (biff-qmd).** As a global tool, biff now conforms to punt-kit `tool-enable-disable.md` §2.5/§2.6: `install` deposits `~/.punt-labs/biff/CLAUDE.md` (a static agent-facing guide — how to drive biff: slash commands, the passive/pull receive model, poll cadence, verbatim output) and adds the single bare import line `@~/.punt-labs/biff/CLAUDE.md` to `~/.claude/CLAUDE.md`, so the guide loads in every session without a per-repo edit. The import write follows the §2.4 contract — exclusive `flock`, atomic temp-file+rename, byte-preserving of the user's existing content and line endings (LF/CRLF/lone-CR), symlink-resolving, mode-preserving — and matches idempotently net of the line terminator while skipping any occurrence inside a fenced or indented code block. `biff uninstall` removes the import line and leaves the deposited guide dormant (§2.9); `biff doctor` reports whether the import is registered.

### Fixed

- **`biff enable` / `/biff enable` fully activate the current clone in one verb, and both surfaces are equivalent (biff-j5u).** The two enable front-ends had diverged (the CLI deployed the CI workflow and git hooks; the MCP `biff` tool wrote only the marker), breaking the DES-052 "two equivalent ways to one state" model. Both now route through a single `RepoEnablement` definition and, in one verb, write the committed marker `.punt-labs/biff/enabled`, deploy the committed CI workflow `.github/workflows/biff-notify.yml`, **and** deploy this clone's local `.git/hooks/` biff dispatchers — the beads `bd setup` model, so after `/biff enable` biff is fully active here with no separate `biff install`. `disable` removes exactly those three. The committed files are tracked (commit them via a PR so the whole team is on); the git hooks are per-clone, never committed, resolved worktree/`core.hooksPath`-aware. The marker is written **last**, so a failure deploying the CI workflow or the hooks leaves the repo cleanly OFF rather than half-activated. If the git hooks directory cannot be resolved at all (not a git repo, or `git` not on `PATH`), enable writes nothing and emits a NOTICE — identical on both surfaces — instead of silently reporting success with zero hooks. All three writes are hardened against a committed symlinked *parent* directory (e.g. a hostile `.github`, `.github/workflows`, or `.punt-labs`): a shared `ensure_real_dir` guard replaces any symlinked component with a real directory before writing, so `mkdir -p` can never follow a symlink and land outside the repo. Every hook/workflow read, write, and remove (deploy, remove, and check on both artifacts) operates on regular files only: a symlinked hook or workflow path is treated as not-ours — never followed to read, overwrite, or delete an arbitrary target — and a directory at a workflow path is left alone rather than misreported as removed. Claude Code's session/tool hooks are registered globally by the marketplace plugin and gate on the marker at runtime, so enable needn't touch them; `biff install` stays the superset entry point (plugin + CLI + hooks) and deploys the same hooks via the same code path. See DES-052.
- **`biff install` deploys git hooks correctly in linked worktrees and with `core.hooksPath` set (biff-j5u).** Hook deploy/remove/check hard-coded `<repo>/.git/hooks`, which does not exist in a linked worktree — there `.git` is a *file* and hooks live under the main repository's common git dir — and ignored a configured `core.hooksPath`. The result: `biff install` in a worktree silently deployed nothing. All three operations now resolve the hooks directory with `git rev-parse --git-path hooks`, the lookup git itself uses, so they honor worktree/submodule redirection and `core.hooksPath`. When no hooks directory resolves (not a git repo, or `git` missing), `biff install` emits a NOTICE instead of skipping silently.
- **The PreToolUse edit gate hard-denies again instead of whispering a reminder (biff-9n5).** `handle_pre_tool_use` was documented as a hard gate — the `claude-code-biff.tex` Z model proves file editing is reachable only through `PreToolHookAllow` — but the code had regressed (DES-031) to a non-blocking `additionalContext` nudge: the Edit/Write proceeded regardless and agents ignored the whisper across whole sessions. The gate now returns `permissionDecision: "deny"` with an actionable `permissionDecisionReason` (run `/plan <what you're working on>`, then retry), conforming the code to the model it always cited. A `deny` blocks the edit and feeds the reason back to the model without raising a user-facing permission prompt — unlike the `ask` mechanism that DES-031 rightly removed. The gate fails *closed*: if it cannot read the plan marker it denies rather than letting the edit through. No active biff session allows gracefully rather than strand the agent. See DES-051.

## [1.11.3] - 2026-07-25

### Changed

- **Addresses are bare `user:ttyN` — the `@` sigil is dropped (biff-5gb).** The canonical biff address is now `user:ttyN` (and bare `user`), rendered everywhere without a leading `@`: `/who`, `/finger`, `/last`, talk invite/connected hints, the wall attribution line, and every usage/error string. The input parser still tolerates a single leading `@` for muscle memory, but strips exactly one (via `removeprefix`, not `lstrip`), so `@@user` stays malformed rather than silently normalizing to a valid address. A single `tty.format_address` formatter is the one source of truth for how an address renders. Validation splits into `validate_tty_name` (the tight display-alias allowlist, `[A-Za-z0-9_-]{1,20}`, keeping the terminal-escape guard) and `validate_routing_id` (the routing token, `[0-9a-fA-F-]{1,64}`, admitting the session_id UUID shape).

### Fixed

- **`claude --resume` no longer strands or misroutes messages — biff routes on the Claude `session_id` (biff-7ak, P1).** The routing coordinate was `ttyN`, a name unique only among concurrently-live sessions and recycled lowest-free over time. On resume a session re-claimed a `ttyN` from scratch, so a teammate's earlier `/write user:oldtty` or `/talk user:oldtty` **stranded** (LOST) in an inbox no live session drained, and a recycled `ttyN` could deliver a prior occupant's messages to a different session (MISROUTED). Biff now routes on the Claude Code `session_id`, which is stable across `claude --resume`/`--continue` and fresh on `--fork-session`. The `session_id` — visible only to the SessionStart hook — is bridged to the MCP server (which cannot observe it) via a per-`claude`-PID hint file the server reads back by walking the shared process tree; the recycle guard is `(pid, process-start-time)` via `psutil.Process(pid).create_time()`, with no time-freshness window. `ttyN` becomes a pure display alias, resolved to the current session at send time and reclaimed across resume via a `session_id → ttyN` mapping in the names KV (3-day TTL). The companion (human) session's id is a deterministic per-role derivation of the same `session_id`, so it too is stable across resume and never volatile. The soundness of identity routing — LOST and MISROUTED unreachable, delivery keyed on identity with send-time alias resolution — is proven exhaustively in `docs/specs/session-model.tex` (ProB).

### Security

- **Bumped `mcp` 1.26.0 → 1.28.1 to patch three high-severity advisories** (GHSA-vj7q-gjh5-988w, GHSA-jpw9-pfvf-9f58, GHSA-hvrp-rf83-w775). `mcp` is a transitive dependency (via `fastmcp`); the lockfile now resolves to the patched release. No biff API change.

## [1.11.2] - 2026-07-18

### Changed

- **Talk conversation lines and the invite banner now render in the biff `▶` idiom (biff-7g7).** Incoming talk lines were off-idiom — a single unwrapped line with an infix arrow (`[09:14] eric:tty2 ▶ …`) that ran past the terminal width. They now match the `who`/`read`/`wall` convention: a leading `▶` prefix, the sender's `user:tty` address, then the message wrapped to the table width with continuation lines aligned under the body (ANSI-aware, so color and the optional `[HH:MM]` timestamp don't skew the hang). The talk invite banner changes from an indented `📞 eric: wants to talk` to `▶ eric:tty2 wants to talk` — dropping the emoji for the shared arrow glyph and adding the tty so the address is copy-pasteable into `talk @eric:tty2`. The rendering is centralized in `formatting.py` (`format_talk_line`/`format_talk_end`) and the `user:tty` label logic is deduplicated into a single `TalkNotification.sender_label`. The agent-facing `talk_read` output (`format_agent_drain`) shares the same `▶` idiom — dropping its `📞` invite prefix and reusing `format_talk_end` for hangups — but stays single-line on purpose: it is injected into the model's context rather than printed to a terminal, so it omits the terminal-only `textwrap` wrapping and hang-indent whitespace that would be alignment noise in model input.

### Fixed

- **A transparently-reconnected NATS client is no longer torn down by a stale force-reconnect (biff-xko, DES-049).** The proactive wedge detector (DES-042) schedules `_force_reconnect` off a runtime-timeout observation. If nats-py transparently recovered the same-object socket (subscriptions replayed) before that teardown acquired `_connect_lock`, the under-lock re-check read only `is_connected` — which is true for *both* the wedged client the caller saw and the healthy client nats-py just rebuilt — and force-closed the healthy one, dropping its replayed subscriptions (the loss DES-047 fights) and forcing a needless redial. The teardown is now guarded by a reconnect epoch: `(generation, reconnectEpoch)` is the complete transport identity, and a force-reconnect fires only when the client is still the wedged object *and* its epoch has not advanced. A transparent reconnect during the lock-wait turns the teardown into a no-op; a genuinely-wedged client is still closed. Wire review surfaced that nats-py's reconnect is *not* atomic (socket up → flush → epoch bump), leaving a ~20 ms window where neither signal distinguishes healed-from-wedged; that window is modelled explicitly in `docs/specs/nats-relay.tex` (`epochPending`, `ReconnectSocketUp`/`ReconnectEpochObserved`, `FlushWindowForceTeardown`) and **proven** (probcli, 147 states) to be bounded and self-healing — at most one wasted redial, never a strand or deadlock, with the DES-042 no-spurious-teardown and biff-tww wedge-liveness guarantees intact.
- **A malformed message frame is no longer silently deleted from the durable inbox (biff-cuy).** `NatsRelay._fetch_from_subject` acked every fetched frame *before* checking whether it parsed as a `Message`, so a frame that failed validation was removed from the WORK_QUEUE as if delivered — permanently destroyed with only a `WARNING`. A malformed frame is now `term()`ed instead of acked: `term()` is JetStream's poison-message signal, so the frame leaves the queue without a delivery ack, redelivery stops (no nak loop on a persistently-bad frame), and the server emits a `MSG_TERMINATED` advisory that makes the drop observable off-box. The event is logged at `ERROR` (byte length and validation error only — never the raw content). Valid frames still ack normally.

## [1.11.1] - 2026-07-16

### Fixed

- **Talk works across repositories and organizations — routed on the session identity, not the repo (biff-e9u, DES-048).** The talk NATS notify subject was keyed on the repository (`{prefix}.{repo}.talk.notify.{user}`), so a reply (accept / message / end / withdraw) published to the *sender's* repo while the peer subscribed on *theirs* — any talk that crossed a repo boundary silently stranded until TTL. `/talk @user:tty` now routes on the globally-unique session identity alone (`{prefix}.talk.notify.{user}:{tty}`, DES-035); neither repository nor organization is a routing coordinate — both are visibility attributes. A session reaches any peer its `peers`/`orgs` settings make visible, across repos and orgs, and cannot talk to a peer it cannot see (resolution refuses an unresolvable target — the only gate). The routing is modelled and model-checked in `docs/specs/talk.tex`: the delivery invariant proves a reply reaches the addressed `@user:tty` regardless of repo or org, with **both** the repo-keyed and org-keyed schemes reproduced as ProB counterexamples that strand a *visible* peer. Consent is unchanged — it keys on the ephemeral session key (DES-046), orthogonal to the subject. Verified live cross-org on the hosted relay.

## [1.11.0] - 2026-07-16

### Added

- **Agents receive talk — shared ephemeral `TalkState` + `talk_read` (biff-9la, DES-045).** The MCP server now holds one ephemeral `TalkState` — the same state machine the REPL uses — fed by an always-on NATS subscription started with the poller, so a fresh agent receives an *unsolicited* talk invite or message (previously only the REPL could). The new `talk_read` tool drains the held state and returns who wants to talk plus any queued messages. The `talk` and `read_messages` tool descriptions are marked `anthropic/alwaysLoad` so their `[TALK]` / `(N unread)` markers are never deferred behind ToolSearch — a deferred MCP tool returns a cached *base* description, so the runtime-mutated marker would otherwise be invisible to the model. The MCP server `instructions` block documents the pull/receive model.
- **`/biff:poll` unified into one arg-driven command (biff-9la).** `/biff:poll <duration>` sets the server-side poll cadence *and* schedules a recurring `/loop` model check at that interval; `/biff:poll` with no argument checks now — marker-gated, pulling `talk_read` / `read_messages` only when the tool description carries its marker. Replaces the prior interval-only setter.
- **Pending-invite withdrawal and TTL (biff-9la).** Talk gained an `ntWithdraw` frame: ending or cancelling an invite (MCP `talk_end` and the REPL invite-cancel) publishes a withdrawal that clears the invitee's `[TALK]` marker immediately, and the poller expires any pending invite after `PENDING_INVITE_TTL` (300 s) as a crash/disconnect backstop — so a stranded marker always self-heals.
- **`timestamps on|off` toggle in the REPL (biff-4uq).** A REPL-only display preference that prefixes incoming talk messages with a local `[HH:MM]` stamp. Off by default (matching prior timestamp-free talk output) and not persisted across sessions — it is a display preference, not config. Added to the REPL banner. Scoped to talk display for now; applying the toggle to `read` output is deferred pending a design decision (read timestamps live in the shared formatting layer used by the MCP tool and CLI).

### Changed

- **MCP talk now shares one implementation with the REPL (biff-9la, DES-045).** The MCP and CLI talk paths had diverged into two incompatible protocols — the REPL drained ephemeral core-NATS pub/sub into a live state machine while the MCP path read a durable JetStream inbox — which is why agent↔human talk silently dropped. Both frontends now compose the single shared `TalkState` and drain it in their own idiom (the REPL modally, the MCP server via `talk_read`), so what one side sends the other receives. The receive model and the marker→description→`tools/list_changed` lifecycle are modelled in `docs/specs/notification.tex` and model-checked.
- **`talk` is now session-scoped under the dual-session identity model (biff-sqc, DES-043).** A user now runs several concurrent sessions (agent primary + human companion + standalone REPL), so a bare `@user` talk address is ambiguous. Talk now requires a specific session (`talk @user:ttyN`); a bare `@user` errors with a hint to run `/who` and name a session. Every talk send — invite, accept, message, and end — carries a `to_key` equal to the target session key, so the shared per-user notify subject wakes exactly one session instead of broadcasting to all of a user's sessions. Talking to your own session is refused. Cross-repo talk (`target_repo`) is preserved. In the REPL handshake, a newer invite from the same user supersedes the older pending invite, and simultaneous mutual invites resolve deterministically — the lexicographically-lower session key stays the inviter and the higher auto-accepts — so neither side blocks forever. The Z model (`docs/specs/talk.tex`) is updated to match: session-scoped notification delivery, self-talk disallowed, invite supersession, and deterministic mutual accept. `/wall` remains the broadcast surface.
- **A half-open NATS connection now recovers in ~15s instead of the ~60-80s keepalive floor (biff-3hp).** The keepalive tuning from biff-tww (DES-041) detects a wedged connection via nats-py's PING loop in ~60-80s. A proactive detector now beats that floor: when `_tracked` records `_WEDGE_FORCE_RECONNECT_THRESHOLD` (3) consecutive runtime JS/KV timeouts on a still-connected socket — the half-open signature — the relay closes the socket and clears the cached JetStream/KV handles, so the next `_ensure_connected` dials a fresh client. Each timed-out request blocks for the nats-py JetStream request timeout (5s), so detection is bounded at ~3×5s = 15s, roughly 4-5x faster than keepalive. Three consecutive failures are required so a single slow request (which a following success clears) or a brief blip cannot force a reconnect; the counter resets on any success and the teardown fires once per wedge episode. The proactive path is skipped when nats-py's own keepalive has already declared the socket down (it owns recovery then), and is serialised on `_connect_lock` so it never races or double-tears-down a concurrent rebuild. Builds on the biff-6px consecutive-timeout counter.
- **Diagnostic logging across the NATS connection cluster (biff-6px).** A connection failure is now self-explaining in `~/.punt-labs/biff/logs/biff.log`. Connect/disconnect/reconnect lines carry connection lifetime and downtime, and a half-open wedge logs a single onset (WARNING, naming the operation, whether the socket is half-open or reconnecting, and the last-successful-request age) plus a single recovery (INFO, with wedge duration and timeout count) — replacing the previous per-tick "will retry" spam. The signal for how often and how long connections wedge is now in the log rather than requiring a source read.

### Fixed

- **Talk no longer dies silently after a NATS client replacement (biff-3hp x biff-9la).** The always-on talk subscription is bound to one `nats.connect` client. A wedge teardown (`_force_reconnect`, biff-3hp) or a give-up close drops that client and the next dial builds a fresh one with no subscription — the held handle is orphaned on the closed client. Both frontends only re-subscribed when their handle was `None`, but the orphaned handle stays non-`None`, so talk went silently dead for the rest of the session (unread/wall polling hid it by redialing every tick). At 243+ sessions the ~15s wedge detector fires routinely, so this permanently killed agent-facing talk per session — the exact channel biff-9la restored, undone by the biff-3hp force-reconnect. All three talk frontends — the MCP poller (`poll_inbox`), the REPL, and the standalone `biff talk` command (`_talk_loop`) — now track the connection generation the subscription is bound to and re-subscribe when the relay dials a new client (generation advanced), never on an in-place nats-py reconnect (same client, subscriptions replayed). The subscription-vs-generation lifecycle is modelled and model-checked as `talkSubGen` in `docs/specs/nats-relay.tex`; a new read-only `NatsRelay.connection_generation` is the race-free discriminator. The re-subscribe is crash-safe on every frontend: a transient failure during the reconnect window is caught and retried on the next tick rather than dumping a traceback and exiting the REPL, and a *persistent* re-subscribe failure surfaces exactly once at WARNING (transient attempts stay at DEBUG) via a shared onset/recovery latch — so an operator sees "talk isn't recovering" without a per-tick flood. The REPL reconciles on its *modal* talk paths too — the connected-conversation loop (`_repl_talk`) and the invite-accept wait (`_wait_for_talk_accept`) — not only the idle tick, so a client replacement *during* a live conversation or while waiting for an accept re-binds the subscription instead of silently stranding incoming partner messages for the rest of the session.
- **The MCP `poll_inbox` talk SUB now reconciles after the tick, not before (biff-3hp x biff-9la).** The poller reconciled the always-on talk subscription at the *top* of each tick, before `_safe_tick`. But the tick's relay calls are what can trigger the wedge teardown (`_force_reconnect` / `_on_closed`) that advances `connection_generation` — so a client swap detected *this* tick was not rebound until the *next* poll interval, minutes of dead talk on the agent-facing path. The reconcile now runs after `_safe_tick`, matching the REPL idle path's post-poll ordering, so a same-tick client replacement is rebound immediately. It runs on *every* tick — including cheap no-op nap ticks (which skip only the expensive `_safe_tick` relay poll) — because a wedge teardown can advance the generation from a *background* relay call (the heartbeat loop) during a nap; the reconcile is a cheap generation compare with no relay call when nothing changed, so an unsolicited invite to an idle, napping agent is never stranded.
- **The standalone `biff talk` per-tick fetch no longer crashes the session on a client swap (biff-3hp x biff-9la).** `_talk_converse` fetched the durable inbox each tick through an unguarded `relay.fetch` / `get_nc`, which raises `NatsError`/`TimeoutError`/`OSError` when a `_force_reconnect` lands mid-fetch — the traceback exited the whole `biff talk` command, killing the session on the exact client replacement the SUB reconcile is meant to survive. The fetch is now guarded with the same latched-onset discipline as the re-subscribe: a transient error logs at DEBUG and the loop paces on to re-fetch next tick, a persistent one surfaces once at WARNING.
- **Talk is no longer permanently disabled after a NATS outage at server startup (biff-9la).** The always-on talk subscription was established once at the start of `poll_inbox`; if that first attempt failed (NATS down at startup), it was never retried, so the talk channel was silently dead for the server's lifetime even after NATS recovered. `poll_inbox` now retries `subscribe_talk` on each tick while unsubscribed, self-healing once NATS is reachable.
- **Talk invite/accept bodies are bounded at publish (biff-9la).** Only `send_message` truncated its body to `MAX_BODY_LEN`; invite and accept bodies (which carry user input) were published unbounded, so an oversized body defeated the length bound (the queue caps message *count*, not byte size). `TalkState._publish` now truncates every frame body to `MAX_BODY_LEN` centrally, and the duplicated `_MAX_BODY` constant is folded into the single `MAX_BODY_LEN`.
- **Agent↔human talk no longer silently drops (biff-9la).** A talk invite or message sent from a CLI REPL to an agent's MCP session (or vice versa) was lost: the two sides used incompatible transports (ephemeral core-NATS vs a durable JetStream inbox), so the receiver's "No new messages" was reading the wrong store. Unified on the shared `TalkState` (see Changed); verified live in both directions.
- **The `[TALK]` accept hint now names the session (biff-9la).** The marker (and `talk_read` output) rendered a bare `talk @user`, which fails with *"Talk needs a specific session"* because talk is session-scoped. The pending-invite representation now retains the inviter's tty, so the hint is a runnable `talk @user:ttyN`. `PendingInvite` validates the key is a well-formed `user:tty` at construction, so a malformed or keyless frame is dropped rather than rendered.
- **The `[TALK]` marker no longer sticks after the invite is gone (biff-9la).** The server-held pending-invite set was grow-only — draining re-added it and hangup never cleared it, with no withdrawal or expiry — so the marker stayed lit after the invite ended. A withdrawal frame (clean case) and a TTL sweep (crash/disconnect) now clear it; the marker↔activity biconditional (`talkDesc ≠ base ⟺ pending ∨ queued ∨ connected`) and its liveness are model-checked in `docs/specs/notification.tex`.
- **Transient NATS errors no longer dump tracebacks into the interactive REPL (biff-9la).** A background heartbeat or relay hiccup printed a Python traceback (`CancelledError`, `SSL shutdown timed out`) straight to the operator's prompt. The CLI heartbeat and the `nats_relay` error-callback / connection-health transitions are demoted to INFO with `exc_info` (kept in `biff.log`), and the stderr floor is raised, so a self-healing blip stays off the terminal.
- **`/biff:poll` regained its disable path (biff-9la).** When `/biff:poll` was unified into one arg-driven command, the `n`/`off`/`stop` form that turns polling off and deletes the recurring `/biff:poll` cron was dropped — a duration started polling and a bare call checked now, but nothing could stop it. The disable branch is restored in `commands/poll.md` and `commands/poll-dev.md`: `n` (or `off`/`stop`) sets the server poll interval off and `CronDelete`s the matching recurring loop, confirming in one line.
- **A failed talk invite/accept publish no longer strands the session in a phantom state (biff-9la).** Both the REPL and MCP paths advanced the phase (`begin_invite`/`begin_connected`) — and the REPL set the session plan — *before* publishing the `send_invite`/`send_accept` frame. A transient relay failure on that publish left the session INVITING/CONNECTED with no peer (and, in the REPL, a stale `talking to …` plan), reachable only by `talk_end`. The publish is now wrapped: on failure the phase resets to idle, the REPL restores the prior plan, and both surfaces return a clear *"could not reach … — not sent"* message. The REPL mutual auto-accept publish retries once and, on persistent failure, warns that the partner may not have connected — the lower-key side connects *only* on receiving that accept (`talk.tex` `MutualAutoAccept` has no symmetric fallback), so a silently-dropped accept would strand it. Regression tests assert a `send_invite`/`send_accept` failure leaves the phase IDLE and the plan unchanged.
- **A best-effort talk withdraw/end failure no longer prints a traceback into the REPL (biff-9la).** The REPL invite-withdraw (`_withdraw_talk_invite`) and the MCP `talk_end` logged their best-effort core-NATS publish failure at `WARNING` with `exc_info`. The CLI raises the stderr handler to `WARNING`, so a transient relay hiccup still dumped a Python traceback onto the interactive prompt — the exact leak the surrounding INFO demotions were meant to close. Both are now `INFO` (kept in `biff.log`, off the terminal), consistent with the `biff.nats_relay` treatment; the local state still resets and the peer still clears via the TTL sweep.
- **The connected-talk reply hint and `/biff:poll` accept instruction now name the session (biff-9la).** The `[TALK] connected to …` marker rendered `talk @user` (bare) for the reply, and the no-arg `/biff:poll` told the model to accept with `/biff:talk @user` — both fail under session-scoped talk. Both now use the runnable `talk @user:ttyN` form that `talk_read` prints.
- **An undrained queued invite now ages out on the TTL sweep (biff-9la).** On the MCP path an invite sits in the bounded queue (lighting `[TALK]` via the queued count) until `talk_read` drains it; a never-drained invite from a crashed inviter that never withdrew was never reaped, so the marker could strand indefinitely. Queued invites are now timestamped on arrival and expired by the same `PENDING_INVITE_TTL` sweep (queued messages, which clear by draining, are untouched).
- **A `/write` mail wake-poke no longer surfaces as a phantom talk message (biff-9la).** The relay pokes the talk subject with a typeless frame (`{from, body, from_key, from_tty}`, no `type`) to wake the poller on mail arrival; `TalkNotification.from_payload` coerced a missing `type` to `message`, so `receive()` enqueued the poke and `drain_for_agent` surfaced a mail body as a talk message. `from_payload` now preserves the `type` verbatim, a frame whose type is outside the modeled set is treated as a wake poke (`is_wake_poke`) that wakes the poller *without* enqueuing, and `subscribe_talk` wakes on any non-dict payload — so a real message still enqueues, a wake poke only wakes, and nothing phantom is surfaced.
- **A pending invite is no longer lost when its target fails to resolve (biff-9la).** The MCP `talk` tool and the REPL responder consumed (popped) the pending invite *before* resolving the inviter's session; if resolution failed (inviter offline, ambiguous tty), the invite was gone and could never be accepted. Both paths now peek, resolve, and only consume the invite once resolution succeeds — a failed accept leaves the invite pending.
- **A transient failure sending a connected talk message no longer fails the whole tool call (biff-9la).** The connected-phase `send_message` publish was unguarded, so a NATS disconnect/timeout raised out of the `talk` tool. It is now wrapped like invite/accept/end: on a transient publish error it returns a *"message not sent; try again"* and leaves the connection intact (a live connection is not torn down for a transient blip).
- **The `talk` tool description recommends the right action for pending/queued activity (biff-9la).** When there were pending invites or queued messages but no active session, the dynamic description told the model to "Use `talk_end` to close" — but `talk_end` returns "No active talk session" and clears nothing. Both branches now direct `talk_read` (the action that actually reads the invite/messages).
- **`/biff:poll` no longer pulls on the bare connected marker (biff-9la).** `refresh_talk` uses the `[TALK]` prefix for connected sessions too (`[TALK] connected to …`), so the no-arg poll called `talk_read` every tick while merely connected — redundant churn. `commands/poll.md` and `commands/poll-dev.md` now pull only when the description signals new activity (`wants to talk` / `new message`), not on the connected form.
- **Starting a new talk while already in one no longer silently abandons the first (biff-9la).** When CONNECTED to peer A (or mid-invite), running `talk @B` fell through to `begin_invite` and overwrote the live session — no `end` sent to A, the local connection state discarded. The same clobber also reached the *accept* path: accepting a pending invite from B (`talk @B`, B having invited you) called `begin_connected(B)` unconditionally, overwriting the live A connection before the busy-guard on the new-invite fallthrough. Both the MCP `talk` tool and the REPL now refuse a new invite *or* a different-peer accept while busy with *"Already in a talk with {partner} — use talk_end (or 'end') first."* and send/consume nothing; sending to the connected partner, and the same-partner cases (a mutual-invite glare completing, an idempotent re-accept of the current partner), are unchanged. (This preserves the one-talk-at-a-time invariant without pre-deciding whether biff should ever support concurrent talks.)
- **`talk_listen` blocks for the next inbound frame instead of returning immediately (biff-9la).** The MCP `talk_listen` tool waited on a predicate that was true for any CONNECTED session, so during an active conversation with an empty queue it returned the idle sentinel at once rather than blocking for the partner's next message. It now waits on queued-or-pending traffic (`has_pending_traffic`), excluding the bare connected phase.
- **A partner hangup mid-batch no longer surfaces a forged frame to the agent (biff-9la).** `drain_for_agent` reset to idle *inside* its drain loop when the connected partner's `end` arrived, flipping the phase CONNECTED→IDLE for the rest of the batch — so the foreign-frame guard (which requires CONNECTED) stopped filtering, and a `message` from any sender queued after the `end` fell through and surfaced. The reset is now deferred until the whole batch drains (matching `drain_connected`), keeping the partner-key guard live so a forged frame trailing the hangup is dropped.
- **A wedged relay during a connected REPL talk no longer crashes the process (biff-9la).** The REPL connected-loop `send_message`/`send_end` were unguarded, so a `NatsError`/`TimeoutError`/`OSError` on a reconnecting relay escaped `asyncio.run`, dumped a traceback, and exited — losing the typed line. Both are now best-effort like the server twin: a failed send prints *"could not reach … — not sent; try again"* and the loop survives (a failed `end` still returns to idle).
- **A failed accept publish no longer discards the pending invite (biff-9la).** The MCP and REPL accept paths consumed the invite *before* publishing the accept; a transient publish failure lost it, so a retry sent a fresh *outbound* invite instead of re-accepting. The consumed invite is now restored on failure (`TalkState.restore_pending_invite`) so a retry re-accepts.
- **The MCP accept path no longer connects to a stale session key (biff-9la).** `talk` peeked the pending invite, then awaited target resolution; the always-on subscription or the TTL sweep could supersede or withdraw the invite during that await, after which the accept used the stale key and consumed whatever invite was now current. The invite is re-checked after the resolve await and the accept refuses with *"invite changed — try talk again"* on a mismatch.
- **The REPL now ages out stranded pending invites (biff-9la).** Only the MCP poller called `expire_stale_invites`; the REPL idle tick drained banners but never reaped, so a crashed inviter's `[TALK]` marker never cleared in the REPL until restart. The REPL tick now expires stale invites each poll, mirroring the server's active tick.
- **The agent mutual auto-accept now publishes its obligatory accept (biff-9la).** When a higher-key agent completed a simultaneous mutual invite via `drain_for_agent`, it transitioned to CONNECTED as pure local state and published nothing — but the lower-key partner connects *only* on receiving an accept (`talk.tex` `MutualAutoAccept`). `talk_read`/`talk_listen` now publish the accept the drain reports, so the partner is no longer stranded. The publish retries once and, on persistent failure, appends an agent-visible warning to the tool output (*"⚠ Couldn't confirm {partner} joined…"*) — the human path warns the operator, and the agent path must too, since an agent cannot see `biff.log`.
- **An unsolicited invite waiting in the queue no longer reads as "N new message" (biff-9la).** A fresh invite sits in the bounded queue until `talk_read` drains it into `pending_invites`; the dynamic `talk` description rendered any positive queued count as chat messages, so a new invite lit `[TALK] N new message` instead of "wants to talk." The description now inspects the queued frame types and labels a queued invite as an invite (directing `talk_read` to accept), distinct from queued chat.
- **A NATS request timeout is now charged only to the connection that owned it (`fix/tracked-timeout-race`).** `_tracked` read `self._nc` at *exception* time, so if a JS/KV request was pending when keepalive declared its client down and `_ensure_connected` dialed a fresh one, the timeout — and the resulting `_force_reconnect` — was charged to the new, live client, tearing down a healthy connection (`_force_reconnect`'s own guard captures `self._nc` too late to catch this). `_tracked` now captures the owning client *before* the await and only records the timeout / decides the force-reconnect (and, symmetrically, records success to clear the wedge latch) when `self._nc` still equals that client; a settle on a superseded client is a no-op for the live connection. The `error_cb` lifecycle callback — the only one not generation-guarded — now early-returns for a superseded generation like `disconnected_cb`/`reconnected_cb`/`closed_cb`, so a dead client's late error no longer logs as if from the live connection (the SSL-teardown suppression is retained). Regression tests assert a timeout or success on a superseded client neither reconnects nor clears the live wedge counter, that a current-client timeout still reconnects at threshold, and that a stale `error_cb` no-ops while a current one still logs.
- **Talk accept now enforces the consent boundary — only the invited session may accept (biff-sqc).** The REPL initiator's accept detector (`_check_for_accept`) flipped to "accepted" on *any* non-self `accept` frame that reached the session, ignoring who sent it. Because session-scoped talk targets a specific peer, a third party who could publish a targeted `accept` (`to_key` == the initiator's session) could make the initiator believe the addressed peer had accepted — bypassing consent. The detector now requires the accept's `from_key` to equal the invited `target_key`, which `_wait_for_talk_accept` already threads in; an accept from any other origin is ignored and the initiator keeps waiting, exactly as a mismatched `to_key` is. Regression test asserts a third-party accept does not flip the outcome.
- **A half-open NATS connection no longer wedges talk, presence, and wall inbound for ~4 minutes (biff-tww).** When the relay socket stays up but the server stops responding (a half-open connection), every JetStream/KV request raised `nats: timeout`, and the poller and heartbeat loops retried the same wedged connection indefinitely. nats-py's default keepalive (`ping_interval=120s`, `max_outstanding_pings=2`) only declares such a connection dead after ~240s, so recovery was blocked for the entire window. `nats.connect` is now tuned to `ping_interval=20s` / `max_outstanding_pings=3`, detecting a dead connection in ~60-80s and firing nats-py's own reconnect, which invalidates the cached JetStream/KV handles (DES-029) and rebuilds them on the live connection. `max_reconnect_attempts` is set to `-1` (infinite) so a prolonged outage never permanently strands an MCP server. Regression tests assert the connect keepalive stays within the detection budget and that the disconnect callback triggers handle rebuild instead of an endless retry loop.

### Security

- **A forged `end` can no longer cancel an outgoing talk invite (biff-9la, DES-043).** The MCP agent drain (`TalkState.drain_for_agent`) bound its foreign-frame guard to the connected phase, so an `end` frame arriving while *inviting* (or idle) fell through to the reset branch — a forged, targeted `end` (`to_key` == the inviter's session) would cancel the pending outbound invite, the `end`-side analog of the forged-invite-suppression that the withdrawal session-key guard closed. An `end` now drives a reset only in the connected phase, matching `talk.tex` `DrainEnd`/`DrainForeignEnd` (both guarded on `phase = tpConnected`): a non-partner `end` in any phase, and any `end` while inviting or idle, is dequeued and dropped, never a reset. Regression tests assert a forged/partner-keyed `end` while inviting leaves the invite pending and the accept still connects.
- **Talk withdrawal is session-key-guarded, and keyless control frames are dropped (biff-9la, DES-045).** The new `ntWithdraw` frame removes a pending invite only when the withdrawal's originating session-key matches the stored invite's key (`WithdrawArrive`), mirroring the accept consent boundary; a stale cross-session or foreign-keyed withdrawal is a no-op (`WithdrawForeign`). This closes two holes at once: a **non-adversarial reordering** (a user invites from session A, cancels, re-invites from session B; core-NATS gives no cross-session ordering, so a late session-A withdrawal would otherwise delete the live session-B invite — the exact stale-marker class) and a **forged targeted invite-suppression** — a forged withdrawal now requires the inviter's ephemeral session-key, the same bar as forging an accept, and only ever *removes* pending state, never connects (consent boundary intact). The receive filter also drops keyless/foreign control frames (`ReceiveNotForSession`) while preserving the keyless mail-wake poke. Modelled and model-checked in `docs/specs/notification.tex` (the reordering bad-state proved unreachable, marker liveness preserved) with the residual documented in the `docs/specs/talk.tex` threat model.
- **A forged frame can no longer impersonate the connected partner or hang up the call (biff-9la, DES-045).** While connected, the agent drain surfaced any targeted `message` and acted on any `end` without binding `nfrom_key` to the connected `partner_key` — so a third party who could publish to the victim's talk subject (`to_key` == the victim's session) could inject a chat line *as the partner* (every display field — `from`, `from_tty` — is wire-controlled) or force a hangup with a forged `end`, contradicting the `talk.tex` guarantee that no forged frame can "speak in another's place." Connected-phase `message`/`end` frames are now bound to the partner session key in both drain paths (`drain_connected` and `drain_for_agent`); a non-partner frame is dequeued and dropped (`DrainForeignMessage`/`DrainForeignEnd`). Modelled and model-checked in `docs/specs/talk.tex` (invariant 11 extended to the connected phase; the forged-frame bad-states proved unreachable at a three-session-key scope).
- **The pending-invite set is bounded against a forged-invite flood (biff-9la, DES-044).** `MAX_TALK_QUEUE` bounded the inbound queue, but draining moved invites into `_pending`, a dict keyed by the wire-controlled `nfrom` — so a publisher sending invites under many distinct forged `from` strings grew `_pending` without limit (the TTL is an eventual sweep, not a cap): a memory-exhaustion DoS, the `_pending`-side analog of biff-vr4. `_pending` is now capped at `MAX_PENDING_INVITES` (100) with drop-oldest-by-arrival eviction on a new inviter (superseding an existing inviter never evicts); the eviction picks the true oldest `PendingInvite.arrived`, not the oldest-inserted key. Modelled in `docs/specs/notification.tex` (`maxPending` bound + `TalkInviteArriveOverflow`, `#talkPending ≤ maxPending` proved across the reachable space).
- **A malformed talk frame whose `from` and session-key disagree is dropped (biff-9la).** `PendingInvite` validated that its session-key was well-formed `user:tty` but not that the key's user matched the frame's `from`. Because the accept path derives its target session from the stored session-key while the pending set is keyed by `from`, a frame with `from = A` but `from_key = B:tty` could resolve an accept addressed to `A` onto session `B` — a wrong-target connect. Construction now also rejects a `from`/key-user mismatch, so such a frame is dropped at record time and never enters `_pending`.
- **A keyless talk `message` is no longer delivered to every session (biff-9la).** The receive-side session-scope filter dropped a keyless frame only when it was a *control* frame, so a typed `message` with an empty `to_key` fell through and was enqueued for all of a user's sessions. Every modeled talk frame is session-scoped (`TalkState._publish` always sets `to_key`); `receive()` now drops any frame whose `nto` is not this session's key, matching `docs/specs/talk.tex` `ReceiveNotForSession`. The one keyless frame that still passes — the typeless mail wake-poke — is diverted to wake-without-enqueue *before* the filter, so it is unaffected.
- **The talk notification queue is bounded at 100 with drop-oldest overflow (biff-vr4).** The REPL's inbound talk notification queue was an unbounded `asyncio.Queue`: a peer (or a flood of targeted notifications) could enqueue faster than the 2s poll drains, growing process memory without limit — a DoS vector. The single NATS enqueue site now caps the queue at `MAX_TALK_QUEUE` (100) with drop-oldest semantics, retaining the newest 100 notifications and never blocking the event loop (`put_nowait`/`get_nowait` only). The Z model `docs/specs/talk.tex` (`ReceiveOverflow`) modelled a bounded queue the code did not enforce; it is corrected from drop-newest to state-changing drop-oldest and re-model-checked (all operations covered, all states visited, deadlock-free). Closes the talk.tex T2/T6 model-vs-code divergence found in the z-spec coverage audit.
- **Talk output sanitizes remote terminal-control sequences.** Talk message bodies and sender identifiers arrive from other users over the relay and were printed straight to the terminal. A malicious sender could embed ANSI/OSC escape sequences (cursor moves, prompt spoofing, line clears, OSC 52 clipboard writes). All talk render sites (`_drain_talk_messages`, `_drain_talk_notifications`, `_check_for_accept`) now strip non-printable characters from remote fields before display. Extended to every other render surface in biff-lbj (see below).
- **Terminal-escape sanitization extended to all render surfaces (biff-lbj).** The same class of injection existed wherever biff renders relay-sourced strings: `read` (message bodies + senders), `wall` (broadcast text + sender), `status` (wall line), `who`/`finger`/`last` (user, tty, plan, hostname, dir), the `talk` MCP tool, the REPL between-command wall banner, and wall content injected into dynamic tool descriptions and the spoken wall notification. A shared `terminal_safe` helper hoisted into `biff.formatting` is applied at every in-process render site — the output boundary — since a malicious client can bypass input-side sanitization. (The status line runs as a separate process and keeps its own equivalent escape-stripping.) Injection tests cover each site.
- **NATS connection log lines no longer emit the full relay URL (biff-6px).** A relay URL can embed `user:pass@` credentials; connection log lines now record host:port only (scheme, userinfo, path, and query stripped).

## [1.10.4] - 2026-07-04

### Fixed

- **`who` and `finger` hide dead sessions instead of showing them for up to 3 days (biff-mue).** A session's KV presence entry survives to the 3-day storage TTL, so a server that shut down, was killed, or wedged lingered in presence as `+` present (e.g. `idle 5h`) until the entry expired — because deregister depends on a signal-handler sentinel that a live peer must reap, which doesn't happen on SIGKILL or last-server shutdown. Presence liveness is now decoupled from storage retention: a shared `live_sessions` filter (new `UserSession.is_live` method + `PRESENCE_LIVENESS_SECONDS`, 2× the 60s heartbeat) is applied to **all** presence surfaces — the `who` and `finger` MCP tools *and* their CLI commands. The orphan-login detector reuses the same constant (previously an inline `120.0`).

## [1.10.3] - 2026-07-03

### Fixed

- **NATS disconnect no longer wedges every MCP server (biff-wr3).** When the relay connection dropped (`nats: unexpected EOF`), `_open_connection` re-provisioned JetStream/KV on the still-open-but-disconnected connection with no timeout, blocking forever while holding `_connect_lock` — so every heartbeat, poller tick, and tool call across all running MCP servers hung and presence froze. Provisioning is now bounded by a timeout (`_CONNECT_PROVISION_TIMEOUT`); on timeout the connection is torn down and handles reset so the next call reconnects fresh. Added a `closed_cb` that drops a permanently-closed client, and NATS errors now log their `repr` (message-less errors previously logged as an empty string, hiding the cause). Regression tests assert a blocked provision times out, releases the lock, and recovers on the next call.
- **REPL prompt no longer collides with command output (biff-1xt5).** The REPL printed output without flushing, then opened the prompt gate — letting the stdin thread's `input()` prompt (which flushes immediately) overtake the still-buffered output and land on the same line. Every gate release now routes through a `_release_prompt` helper that flushes stdout first, fixing the original command path plus the sibling talk-mode banners ("Connected to…", "Talk … ended.", "not online", handshake status) that shared the same defect. Regression tests assert the flush precedes the gate release.
- **`lock-clean` now re-resolves `punt-lux` from PyPI (biff-4uxk).** The Makefile target ran a bare `uv lock`, which reuses cached resolution and does not re-fetch `punt-lux` once the local `uv.toml` override is hidden — so a release could relock against a stale `punt-lux`. Added `--upgrade-package punt-lux` to both `uv lock` calls in the target. Hit during the v1.6.2 release.
- **`make check` no longer lints quarry transcript captures.** `.punt-labs/quarry/captures/` (machine-generated session transcripts) is now excluded from `markdownlint-cli2` and gitignored, so a local `make check` no longer fails on auto-captured scratch files. CI was unaffected — the directory does not exist on runners.

### Security

- **Least-privilege `GITHUB_TOKEN` in CI workflows.** Added a top-level `permissions: contents: read` block to `docs.yml`, `test.yml`, `lint.yml`, and `hosted-nats.yml`. These workflows only check out the repo and run linters/tests, so the token no longer defaults to the repository's broad write scope. Clears four CodeQL `actions/missing-workflow-permissions` code-scanning alerts (medium severity).

## [1.10.2] - 2026-05-29

### Fixed

- **Statusline fork bomb after data-dir migration (biff-ayc).** When `BIFF_DATA_DIR` moved from `~/.biff/` to `~/.punt-labs/biff/`, reinstalling the statusline stashed the current `biff statusline` command as the "original" — creating an infinite self-referential loop where each `biff statusline` invocation spawned another. Added a self-reference guard in `install()` (stashes `null` when the current statusLine is already biff) and a defense-in-depth check in `_resolve_original_command()` (refuses to return biff as the original command).

## [1.10.1] - 2026-05-10

### Changed

- **Agent-first identity resolution (biff-8fg3, DES-040).** The MCP server now resolves its primary identity from `.punt-labs/ethos.yaml` and `.punt-labs/ethos/identities/{agent}.yaml` at startup -- no subprocess, no race with the SessionStart hook on `claude --resume`. `load_config` is split into `load_mcp_config` (agent-first chain: disk → GitHub → OS) and `load_cli_config` (human chain: GitHub → OS). The biff CLI now consistently identifies as the human at the terminal. The companion (human) session is registered on the first heartbeat tick where `ethos session roster` becomes available, not at startup. The `get_ethos_roster()` subprocess runs on a worker thread via `asyncio.to_thread` so the heartbeat never stalls the event loop.

### Removed

- **`get_ethos_identity()` and `ResolvedConfig.root_identity`.** Both had no remaining caller after the agent-first split; per the project's no-shims rule they are deleted, not aliased.

## [1.10.0] - 2026-04-16

## [1.9.6] - 2026-04-16

### Added

- **Status bar shows human identity in dual-session (biff-uw6i)** -- when a companion session is active, the unread status file writes the human (root) identity and TTY name instead of the agent (primary). The human at the terminal sees their own address in the status bar.
- **`/read` groups messages by identity (biff-uw6i)** -- in dual-session mode, `read_messages` partitions messages into per-identity sections with `▶` headers. Human section listed first. Single-session output is unchanged.

## [1.9.5] - 2026-04-15

## [1.9.4] - 2026-04-15

### Fixed

- **Identity race on resumed sessions (biff-v4he)** — on `claude --resume`, the MCP server starts before the SessionStart hook runs `ethos iam`, so `config.user` resolves to the human identity instead of the agent. The late companion registration compared `roster.root.handle` against `config.user` and returned early when they matched (both were the human). Now compares `roster.root.handle` against `roster.primary.handle` to detect two distinct identities, then creates the companion for whichever identity `config.user` does not cover.
- **Frozen org_repos after startup (biff-v4he)** — `state.org_repos` was computed once at startup and never refreshed. Cross-repo sessions appearing after startup were invisible to `/who`. Now the heartbeat loop (60s interval) re-discovers org repos and updates `state.org_repos` when changes are detected.

## [1.9.3] - 2026-04-15

## [1.9.2] - 2026-04-15

### Fixed

- **Companion session missing on resumed sessions (biff-2mhb)** — when Claude Code resumes a session (`--resume`), the MCP server starts before the SessionStart hook populates the ethos roster. The companion was never registered. Now the first heartbeat tick re-reads the ethos roster and registers the companion if it was missed at startup.
- **Hosted NATS test assertions drift (biff-l9cl)** — two `test_hosted_e2e.py` tests asserted plan message text in `/who` output, but `/who` renders plan as a boolean `P` column. Updated assertions to check the `P` indicator and verify plan text via `/finger`.
- **Doctor NATS check fails on cold DNS cache (biff-dal2)** — `biff doctor` and `biff install` verification produced a scary traceback on first run when DNS resolver cache was cold. Now retries once after 500ms with suppressed nats.py ERROR log on the first attempt.

## [1.9.1] - 2026-04-15

## [1.9.0] - 2026-04-15

### Fixed

- **Dual-session registration drops `tty_name` (biff-dzqc)** — v1.8.0 introduced dual-session support via a two-write pattern (write row → claim TTY name → write row again with `tty_name` set). If anything failed between the two writes, the KV row was left with `tty_name=""` and `/who` rendered the raw hex TTY instead of `ttyN`. Observed in production as a companion row with `display_name="Claude Agento"` and no TTY name. The primary and companion registration paths now claim-then-write: the TTY name is reserved first, then the KV row is written exactly once with `tty_name` already populated. Extracted shared `register_session()` helper so both paths use identical logic. A claim failure now leaves no KV row behind (atomic under failure). Active-marker write failures (`~/.punt-labs/biff/active/`) no longer silently swallow `OSError` — they surface at WARNING level so missing markers can be diagnosed.

## [1.8.1] - 2026-04-14

## [1.8.0] - 2026-04-14

## [1.7.0] - 2026-04-14

### Added

- **Ethos identity resolution** — biff resolves identity from `ethos whoami --json` when available (handle, display name, kind). Falls back silently to `gh api user` then OS username. Net startup improvement: ~10ms local binary vs ~200ms GitHub API.
- **Ethos team resolution** — `ethos team for-repo --json` enriches team roster when no explicit YAML roster exists. Falls back to zero-config org discovery.
- **Kind tags in presence** — `/who` shows `[A]` in the K column for agents. `/finger` shows `[kind]` in login header. Powered by the `kind` field from ethos identity.

### Changed

- **`@` prefix removed from display output** — `/who`, `/finger`, `/read`, `/last`, `/wall` output no longer prefixes usernames with `@`. The `@` was triggering Claude REPL mention behavior. `/write` input still accepts `@user` for backwards compatibility.

## [1.6.7] - 2026-04-14

## [1.6.6] - 2026-04-11

## [1.6.5] - 2026-04-08

### Fixed

- **Wall fan-out duplicate speech (vox-0e9)** — `/wall` broadcasts fanning out to N Claude Code sessions in the same repo caused the user to hear the same sentence N times as each session spawned `vox unmute` independently. `speak_fire_and_forget` now passes `--once 600` to `vox unmute`, asking voxd to deduplicate identical text within a 10-minute window. The flag is feature-detected at runtime via `vox unmute --help`: on vox versions that do not support `--once` (pre-PR #171), biff drops the flag and falls back to the pre-dedup argv so audio still plays (with the original duplication). The default wall TTL is 1 h, so the dedup window is strictly shorter — a deliberately re-posted wall still plays.

## [1.6.4] - 2026-04-01

### Fixed

- **read_messages panel count** — PostToolUse hook showed "0 new" instead of the actual message count. The grep pattern in `suppress-output.sh` used `[a-zA-Z0-9]` but `format_read()` outputs `@user:tty` — the `@` prefix wasn't matched. Added `@` to the character class.

## [1.6.3] - 2026-04-01

### Fixed

- **PR announce hook** — removed invalid `/write @human` suggestion (not a valid biff identity). Now suggests `/wall "<message>" 10m` only, with 10-minute TTL for transient team awareness. Skips `/wall` suggestion when a wall is already active.

## [1.6.2] - 2026-04-01

## [1.6.1] - 2026-03-29

## [1.6.0] - 2026-03-29

### Fixed

- **Atomic TTY name reservation** — TTY names (`tty1`, `tty2`, etc.) are now globally unique across all repos sharing a NATS relay. Replaces optimistic write-yield-verify with NATS KV `create()` for atomic reservation. Fixes identity+tty collision that caused wrong repo attribution in `/who` and safety script misidentification. (DES-035)

### Changed

- **`biff-names` KV bucket** — new NATS KV bucket for TTY name reservations, provisioned alongside `biff-sessions`. Requires NATS state reset on first upgrade.
- **`Relay` protocol** — 5 new methods: `reserve_tty_name`, `release_tty_name`, `refresh_tty_reservation`, `list_reserved_names`, `get_tty_reservation_owner`.

### Removed

- `assign_unique_tty_name()` and `verify_tty_name()` — replaced by `claim_tty_name()` with atomic reservation.

## [1.5.1] - 2026-03-26

## [1.5.0] - 2026-03-26

### Added

- **Org-based peer discovery** — `[peers].orgs` config auto-discovers repos from NATS KV subject metadata. Eliminates per-repo peer listing for organizations. 3-10x faster than explicit per-repo queries at 15-repo scale. (DES-034)
- **Lux session status dashboard** — live dashboard showing repo, context window %, cost, and biff messaging status in the lux display surface. Statusline tees raw session JSON to `~/.punt-labs/biff/session-data/` for the applet to read. (DES-032)
- **`src/biff/unread.py`** — shared `SessionUnread`, `DisplayItemView`, and reader functions extracted from `statusline.py` for reuse by the lux applet.
- **`is_lux_enabled()` in `_stdlib.py`** — stdlib-only lux config check, extracted from `hook.py`.
- **`[lux]` optional dependency** — `punt-lux>=0.14.0` for typed element construction.

## [1.4.1] - 2026-03-15

## [1.4.0] - 2026-03-15

### Added

- **Cross-repo messaging** — `/write`, `/talk`, `/who`, `/finger`, `/last` now work across repos within an organization. Sessions in peer repos (configured via `peers` in `.biff`) are visible and addressable. (DES-030)
- **FROM_TTY column in `/read`** — sender's TTY name now appears in message inbox output for session disambiguation.
- **`display_repo_name()`** — `/who` and `/last` show repos as `owner/repo` instead of the sanitized `owner__repo` NATS form.
- **`is_notification_for_session()`** — shared helper for targeted notification filtering across all 4 receiver paths.
- **`validate_tty_name()`** — TTY names restricted to `[A-Za-z0-9_-]{1,20}` allowlist, preventing terminal escape injection.
- **62 cross-repo tests** — comprehensive test coverage for cross-repo session visibility, message delivery, authorization, and formatting.

### Changed

- **PreToolUse hook** — uses `"ask"` semantics instead of `"deny"`, so agents can proceed after setting their plan rather than halting entirely.
- **Stop hook schema** — `cc_stop` and `_hook_entry._cc_stop` both emit `{"decision": "block", "reason": ...}` instead of the old `hookSpecificOutput` wrapper.

### Fixed

- **Notification filtering by target TTY** — targeted messages (`@user:tty`) now only notify the intended session, not all sessions of that user.
- **Parallel per-repo queries** — reverted org-wide KV scan back to parallel per-repo queries to avoid cross-account permission failures.
- **Wall broadcast** — skips empty repo names instead of failing on NATS subject validation.
- **CLI talk cross-repo delivery** — interactive talk correctly resolves and delivers to sessions in peer repos.

## [1.3.6] - 2026-03-13

## [1.3.5] - 2026-03-12

### Fixed

- **Stale NATS handle recovery** — `_ensure_connected()` fast path returned cached JetStream/KV handles without checking if the TCP connection was alive. After a connection drop, all MCP tools failed permanently with `ConnectionClosedError`. Fix: fast path checks `_nc.is_closed`, `disconnected_cb` proactively invalidates cached handles, `asyncio.Lock` serializes connection creation (DES-029)

## [1.3.4] - 2026-03-10

### Fixed

- **Hook startup latency** — all hook shell scripts now invoke `biff-hook`
  (lightweight entry point) instead of `biff hook` (full CLI). The `biff`
  CLI entry point imports the entire application (nats, pydantic, fastmcp,
  typer, server, commands) before running any handler code. The new
  `biff-hook` entry point imports only the hook module and stdlib helpers.
  Measured cold improvement: 4.7s → 0.4s per SessionStart on M2 MacBook Air.

### Changed

- **Lazy `__init__.py`** — `biff/__init__.py` no longer eagerly imports the
  full package. Uses PEP 562 `__getattr__` for deferred loading. Library
  consumers (`from biff import BiffConfig`) are unaffected — imports resolve
  on first access.
- **Extracted `biff._stdlib`** — pure-stdlib helpers (`find_git_root`,
  `get_repo_slug`, `sanitize_repo_name`, `expand_bead_id`, `is_enabled`,
  session lifecycle helpers) moved from heavy modules (`config`, `server/app`,
  `server/tools/plan`) to `biff._stdlib`. Hook handlers import from here to
  avoid pulling in pydantic, nats, and the server dependency tree.

## [1.3.3] - 2026-03-10

## [1.3.2] - 2026-03-09

### Fixed

- **Session resume hang** — `_read_hook_input()` called `sys.stdin.read()`
  which blocks until EOF. When Claude Code does not close the stdin pipe
  for SessionStart resume/compact hooks, this caused an infinite hang at
  "resuming session." Fixed with non-blocking `os.read()` in a `select`
  loop (50ms inter-chunk timeout) and by removing unnecessary
  `_read_hook_input()` calls from four handlers that never used the data
  (`session-start`, `session-resume`, `session-end`, `stop`).

## [1.3.0] - 2026-03-09

### Fixed

- **Hook enabled-gate bypass** — all 10 shell hooks (pre-tool gate,
  post-bash, PR announce, session init/end/resume, stop, git post-checkout,
  git post-commit, git pre-push) now check `.biff.local` with
  `enabled=true` before dispatching to Python. Previously hooks only
  checked for `.biff` existence, causing them to fire in repos where biff
  was installed but not enabled via `biff y`.
- **POSIX grep portability** — replaced GNU `\s` extension with
  `[[:space:]]` in all hook enabled-gate patterns. `\s` is not POSIX ERE
  and was treated as literal `s` on macOS/BSD grep.

## [1.2.0] - 2026-03-09

### Added

- **Lux beads board refresh** — when lux and beads are both active, biff
  nudges Claude to refresh the beads board after `bd create`, `bd update`,
  `bd close`, and `bd dep` commands. Double-gated: no nudge if either lux
  or beads is absent.
- **Lux PR dashboard** — when lux is active and a PR is created, biff
  nudges Claude to render a PR dashboard showing status, CI checks, and
  review state via `/lux:dashboard`.
- **Bead status marker cache** — `PreToolUse` gate now reads a marker file
  instead of spawning a `bd list` subprocess on every `Edit`/`Write` call.
  Marker is written on `bd update --status=in_progress` and cleared on
  `bd close` or any status transition away from `in_progress`. Marker
  persists across sessions; first check without a marker falls back to
  subprocess and caches the result.
- **Lux and beads availability detection** — `_is_lux_enabled()` reads
  `.lux/config.md` frontmatter; `_has_beads()` checks for `.beads/`
  directory. Both are file-based (<1ms).

## [1.0.1] - 2026-03-09

### Fixed

- **install.sh missing VERSION pin** — install script now declares
  `VERSION="X.Y.Z"` and uses `uv tool install punt-biff==$VERSION` per
  distribution standards. The `punt release` CLI bumps this automatically.
  Previously, the script installed whatever version PyPI returned, which
  could lag behind during CDN propagation.
- **Python 3.14 SSL error on NATS close** — suppress
  `APPLICATION_DATA_AFTER_CLOSE_NOTIFY` raised by Python 3.14's stricter
  SSL implementation during TLS teardown. Affects `biff doctor`, relay
  disconnect, and relay close paths.
- **PreToolUse hook deny reason invisible to agents** — the hook used
  `"reason"` in hook output but Claude Code requires
  `"permissionDecisionReason"`. Agents saw a generic denial with no
  actionable instructions on how to unblock (set plan + claim bead).

## [1.0.0] - 2026-03-09

### Added

- **PreToolUse workflow gate** — Edit/Write tools are denied unless a plan is
  set (`/plan`) and a bead is claimed (`bd update --status=in_progress`). The
  gate returns actionable deny messages telling the agent what to do first.
  Implements the core Z spec invariant: no file editing without plan + bead.
- **Wall loading at SessionStart** — active wall broadcasts are injected into
  session startup context so newly joining agents see team announcements.
- **Stop hook unread reminder** — soft gate injects "You have N unread messages.
  Run /read before finishing." into context when the agent stops with unread
  messages. Never blocks — just reminds.
- **PR announce wall dedup** — `handle_post_pr` checks for an active wall before
  suggesting `/wall`. When a wall is already active, only suggests `/write`.
- **`biff.markers` module** — shared marker file infrastructure for bridging
  async relay state to synchronous hooks. Plan and wall markers enable the
  PreToolUse gate and SessionStart wall injection without async relay queries.

### Changed

- **`_hint_dir` refactored** — hint directory computation extracted to
  `biff.markers.hint_dir()` shared by both hook handlers and MCP tools.
- **Plan tool side effect** — `/plan` writes/clears a `plan-active` marker file
  for the PreToolUse gate.
- **Wall tool side effect** — `/wall` writes/clears a `wall-active` marker file
  with JSON payload including expiry timestamp.

### Fixed

- **Stale plan marker on new session** — `handle_session_start` clears the
  plan-active marker to prevent a crashed session's marker from bypassing the
  PreToolUse gate.

- **CI notifications via `biff enable`** — `biff enable` deploys a standalone
  `biff-notify.yml` workflow using GitHub's `workflow_run` trigger. Fires on
  any workflow failure (push only), posts `biff wall` with a link to the broken
  run. `biff disable` removes it. `biff doctor` reports workflow status.
- **`--user` global flag** — identity override for CI bots and headless
  environments (`biff --user github-actions wall "CI failed"`)
- **`github-actions` auto-enrolled** — `biff enable` adds `github-actions` to
  the `.biff` team roster automatically so CI wall messages are accepted

## [0.17.0] - 2026-03-08

### Added

- **Interactive REPL** — `biff` with no args launches a persistent interactive
  session with full BSD command vocabulary. Unified session lifecycle (connect,
  register in KV, auto-assign ttyN, wtmp login/logout, clean shutdown) replaces
  the ephemeral 5-minute TTL session hack. All CLI modes (REPL, inline, talk)
  share one `cli_session()` context manager. (#biff-vrk)
- **REPL readline** — line editing (arrow keys, Home/End, Ctrl-A/E), command
  history persisted to `~/.punt-labs/biff/repl_history`, and tab completion for command
  names. Detects libedit (macOS) vs GNU readline for correct binding syntax.
  (#biff-x6s)
- **REPL inline notifications** — real-time NATS-driven message alerts and wall
  broadcasts while idle at the prompt. Self-notification prevention via state
  sync. Prompt gate prevents output/prompt interleave. Session prompt shows
  `user:ttyN>`. (#biff-02y)
- **REPL talk mode** — `talk @user` enters modal conversation mode (like BSD
  talk). Typed lines deliver to target, `end` returns to REPL. Incoming messages
  display as banners via NATS notification queue. Talk invitation includes tty
  for easy reply. (#biff-q07)
- **Two-phase talk handshake** — BSD-style talk protocol: inviter waits for
  accept before entering talk mode, responder detects pending invite via
  persistent set, mutual hangup ends both sides. Talk messages use NATS core
  publish (no inbox pollution). Cyan color for incoming, `user:tty >` prompt
  style. (#biff-1di)
- **Z specifications** — formal Z specs for talk handshake (`docs/specs/talk.tex`,
  565K states) and REPL state machine (`docs/specs/repl.tex`, 509K states), both
  verified with ProB (no counter-examples). Makefile targets for fuzz
  type-checking and ProB animation/model-checking. (#biff-1di)
- **CLI multi-user test tier** — tier 2b integration tests: two CLI users
  sharing a local NATS relay exercise who, finger, write, read, wall, plan,
  talk, and last via `cli_session`. 102 new tests total across talk partition
  tests, REPL loop control flow, and NotifyState boundary tests. (#biff-s8d,
  #biff-1di)
- **Session identity model** — Z specification (`docs/specs/session-model.tex`)
  modeling the full organizational hierarchy from orgs to processes, with design
  documents exploring dual identity for human+agent sessions.
- **Wall broadcasts voiced via vox** — when vox is installed, wall messages are
  spoken aloud with emoticon-to-vibe mapping (`:D` becomes excited, `!!` becomes
  urgent). L0/L1 peer integration: graceful degradation when vox is absent.
  (#biff-a4d)

### Fixed

- **PostToolUse hook matches standalone MCP tool names** — the matcher
  `mcp__plugin_biff(-dev)?_tty__.*` only matched plugin-namespaced tools.
  Standalone MCP servers use `mcp__tty__*` which didn't match. Fix:
  `mcp__(plugin_biff(-dev)?_)?tty__.*` matches both patterns. (#biff-hv5)
- **TTY name race condition** — two sessions starting simultaneously could both
  compute the same ttyN name (TOCTOU between get_sessions and update_session).
  Fix: two-phase write-then-verify approach. `assign_unique_tty_name()` computes
  the name, caller writes to KV, `verify_tty_name()` re-reads and reassigns on
  collision. (#biff-1rn)
- **suppress-output.sh counts data rows not wrapped lines** — `wc -l` inflated
  row counts due to 80-char line wrapping. Each handler now uses format-specific
  grep patterns matching actual output rows. (#biff-1hn)

### Changed

- **Makefile gains Z spec targets** — `make fuzz SPEC=...` for type-checking,
  `make prob SPEC=...` for ProB animation and model-checking,
  `make prob-session` for the session identity model. `clean-tex` covers
  `docs/` artifacts.

## [0.15.1] - 2026-03-06

### Fixed

- Show help when `biff` is invoked with no command
- Fire-and-forget MCP tools no longer block on NATS publish; argv hoisting removed
- Test suite respects TMPDIR for config isolation

### Changed

- Add Makefile per makefile.md standard

## [0.15.0] - 2026-03-06

### Added

- **CLI parity with MCP tools** — every MCP product tool is now available as `biff <command>`:
  `who`, `finger`, `write`, `read`, `plan`, `last`, `wall`, `mesg`, `tty`, `status`
- **`--json` global flag** — machine-readable JSON output on all CLI commands
- **`biff status`** — connection state, active session, unread count, wall posts
- **Library API** — `from biff import commands, CliContext, CommandResult` for programmatic use;
  each CLI command is a pure async function that takes context + args and returns `CommandResult`
- **Testable command functions** — `biff.commands` module with 10 pure async functions
  (`who`, `finger`, `write`, `read`, `plan`, `last`, `wall`, `mesg`, `tty`, `status`);
  callable directly with `LocalRelay` for unit testing without NATS
- **Shared formatting module** — `biff.formatting` extracts domain-level format functions
  from MCP tool closures for reuse by both CLI and MCP surfaces
- **CLI session manager** — pseudo-ephemeral NATS sessions with 5-minute TTL for
  consecutive CLI commands (`biff.cli_session`)

### Fixed

- **Notification deferral** — NATS talk callbacks and KV wall watchers no longer fire MCP
  notifications directly (unreliable from background coroutine contexts). Both now wake the
  poller via `ActivityTracker.wake()`, which resets `_last_nap_poll` to epoch so `_active_tick`
  runs on the next 2s tick even during napping. Worst-case notification latency: ≤2s.
- **KV watcher survives snapshot-done** — `_run_kv_watch` uses explicit `updates()` loop
  instead of `async for`, surviving `None` snapshot-done markers and `TimeoutError` without
  restarting the watcher
- Suppress asyncio `eof_received` warning on NATS SSL disconnect
- Suppress nats.py deprecation warnings and disconnect noise in CLI
- Standards compliance — CLI flags, hooks, commands, suppress-output

### Changed

- CLI product commands now delegate to `biff.commands` pure async functions via a `_run()` adapter,
  replacing inline `_*_async` implementations with one-liner delegations
- `CliContext.relay` widened from `NatsRelay` to `Relay` protocol, enabling `LocalRelay` in tests
- Moved primitive formatting layer from `biff.server.tools._formatting` to `biff._formatting`
  to break circular import between `biff.formatting` and the server tools package
- Adopt dev/prod plugin namespace isolation: `plugin.json` name is `"biff-dev"` on main,
  release scripts swap to `"biff"` on tagged commits only. Dev commands (`*-dev.md`) route
  to `mcp__plugin_biff-dev_tty__*` to avoid collisions with the installed production plugin.
- Z specification amended: `KVWallReceive` and `NatsTalkCallback` defer notification to
  `PollTick`; formally verified with ProB (550K+ states, no counter-examples)

## [0.13.0] - 2026-03-02

### Fixed

- Talk push notifications from CLI now reach MCP session — `_session` is eagerly captured during `initialize` via `SessionCaptureMiddleware`, fixing the suspenders notification path for NATS callbacks (biff-8g0)

### Changed

- Status line shows dim `/biff y to enable team communication` hint when biff is not enabled for the repo, replacing the unhelpful bare `biff` label

## [0.12.2] - 2026-02-28

### Fixed

- `gh` CLI check in `biff doctor` is now optional — users without `gh auth login` no longer see a required failure or a non-zero exit code
- Installer uses `doctor || true` so diagnostic failures don't abort the install script under `set -eu`

## [0.12.1] - 2026-02-28

### Fixed

- Installer auto-installs Python 3.13 via `uv python install` when system Python is too old (Ubuntu 24.04 ships 3.12)
- Installer checks for git before marketplace operations, failing fast with a clear message instead of opaque errors
- Installer uses uninstall-before-install for idempotency (`claude plugin update` is unreliable)
- Installer adds read-after-write verification after plugin install

## [0.12.0] - 2026-02-27

### Added

- **SessionStart collision detection** — when multiple Claude Code sessions are
  active in the same worktree, the SessionStart hook emits an advisory suggesting
  `/who` and worktree usage to avoid conflicts. Active session files now include
  worktree root for precise matching.

### Fixed

- Installer now refreshes marketplace clone before plugin install, ensuring existing users get the correct `source.ref` pins

## [0.11.4] - 2026-02-26

### Fixed

- **Installer now installs from PyPI** — `install.sh` installs the released
  `punt-biff` package instead of building from git source. Faster installs,
  tested artifacts.
- **Re-running installer upgrades the plugin** — `biff install` now calls
  `claude plugin update` when the plugin is already installed, so existing
  users get new versions without manual intervention.
- **SSH-less users can install** — `install.sh` detects missing SSH keys and
  temporarily rewrites git URLs to HTTPS for `claude plugin install`.
- **Install failures show error messages** — `biff install` and `biff doctor`
  are now wrapped in `if !` guards so `set -eu` doesn't cause silent exits.

## [0.11.3] - 2026-02-26

### Fixed

- **MCP server launch no longer requires `uv`** — production `plugin.json`
  now invokes `biff serve` directly instead of `uv run biff serve`. Users
  who install via `uv tool install punt-biff` have the binary on their PATH;
  the `uv run` wrapper was an unnecessary dependency that could also pick up
  wrong project environments.

## [0.11.2] - 2026-02-26

### Fixed

- **Dev commands no longer ship to marketplace users** — moved `*-dev.md`
  commands from `commands/` (plugin-shipped) to `.claude/commands/`
  (project-local). Dev commands now only load when working in the biff repo.

## [0.11.1] - 2026-02-26

### Fixed

- **Wall messages now actually rotate** — each wall post gets a unique source
  key (`wall:{posted_at}`) so multiple walls accumulate in the display queue
  instead of replacing each other. Old walls expire naturally based on their
  original duration.
- **Statusline reads all display items** — unread file now contains a
  `display_items` array (replacing single `display_text`/`display_kind`).
  The statusline does time-based rotation (`int(time / 15) % n`) — stateless,
  deterministic, no persisted index needed.

### Added

- **`DisplayItem.expires_at`** — optional monotonic timestamp for automatic
  expiry. Expired items are purged on `current()` and `advance_if_due()`.
- **`DisplayQueue.expires_from_now()`** — helper for computing monotonic expiry
  from wall-clock remaining seconds.

## [0.11.0] - 2026-02-26

### Added

- **Display queue for status bar rotation** — wall and talk items now rotate on
  status bar line 2 (15s per turn). Wall items cycle indefinitely until they
  expire or are cleared. Talk items show once then discard. Multiple wall
  broadcasts rotate so none are hidden. (#biff-j8b)

### Changed

- **Talk messages coalesce per sender** — rapid messages from the same sender
  replace the previous queue item instead of growing the queue without bound.
- **Talk queue clears on partner switch** — changing talk partners removes stale
  messages from the previous conversation immediately.
- **Unified unread file schema** — `display_items` array replaces
  separate `wall`/`wall_from`/`talk_partner`/`talk_message` fields.
- **Injected clock for DisplayQueue** — `clock` parameter (defaults to
  `time.monotonic`) enables deterministic testing without `time.sleep`.
- **Dev/prod namespace isolation** — plugin commands and MCP server names are
  namespaced for dev/prod isolation per punt-kit plugins.md standard. (#81)
- **Repository URL in project metadata** — `pyproject.toml` now includes
  `project.urls` per punt-kit standard. (#80)

## [0.10.6] - 2026-02-25

### Fixed

- **Talk status bar updates are now instant** — the `talk` tool description is now
  mutated when talk messages arrive (e.g. `[TALK] @sender: message...`), mirroring
  the wall pattern. Previously, `notify_tool_list_changed()` fired but Claude Code
  saw no tool description change and skipped the UI re-render. (DES-020)

### Changed

- **`refresh_talk()` added** — mirrors `refresh_wall()`. Mutates the talk tool
  description, fires `notify_tool_list_changed()`, and rewrites the unread file.
- **`_sync_talk_to_file` deleted** — replaced by `refresh_talk()` which handles
  both tool description mutation and file write.
- **`_notify_tool_list_changed` → `notify_tool_list_changed`** — made public
  since it is called from `refresh_talk()` and `refresh_wall()`.

## [0.10.5] - 2026-02-25

### Fixed

- **Status bar latency regression fixed** — wall and talk updates now arrive within
  0-2s on idle sessions instead of 2+ minutes. Root cause: nap mode disconnected the
  NATS TCP connection, killing all KV watches and subscriptions. Now nap mode keeps the
  connection alive and reduces polling frequency instead. (DES-019)

### Changed

- **KV watcher detects wall changes** — `_run_kv_watch` now routes wall key updates
  through `refresh_wall()` → `_notify_tool_list_changed()` for instant push notifications
  to Claude Code. Previously wall changes were only detected by the 2s poller.
- **Heartbeat fires during nap** — idle sessions maintain heartbeat on schedule
  regardless of nap state, preventing session liveness gaps.
- **POP-mode connection cycling eliminated** — `_pop_fetch()` removed, `disconnect()`
  no longer called during nap. NATS connection persists for the full server lifetime.

## [0.10.4] - 2026-02-25

### Fixed

- **Talk push notifications are immediate** — incoming talk messages now trigger
  `_sync_talk_to_file()` and `_notify_tool_list_changed()` directly in the NATS
  callback instead of waiting for the 2s poller tick. Status bar updates appear
  within 0-2s instead of 4-6s (or never, if the poller was napping).

### Changed

- **Release process updated in CLAUDE.md** — both channels (marketplace + PyPI)
  now ship together on every version bump. Removed "milestone only" PyPI policy.
  Documented that local editable installs must never be used and that `twine upload`
  must never be run manually.

## [0.10.3] - 2026-02-25

### Fixed

- **Heartbeat no longer overwrites session metadata** — the heartbeat error path
  created a bare `UserSession(user, tty)` when KV reads failed, destroying
  `tty_name`, `plan`, `hostname`, and other fields. On hosted NATS, transient
  network issues triggered this regularly, wiping session identity. Now heartbeat
  skips missing or corrupt sessions instead of overwriting them.
- **Talk resolves tty_name before delivery** — `/talk @user:tty1` now maps
  friendly tty names to hex session keys via `resolve_session` before message
  delivery. Without this, messages addressed to tty_name failed to route.
- **Validate sender_key in deliver()** — `_validated_sender_key()` checks format
  (`user:tty`) and user-part consistency before embedding in talk notifications.
  Invalid keys are silently dropped.

### Changed

- **POP interval lowered to 10s** — idle sessions now check for messages every
  10 seconds (was 10 minutes). Idle threshold restored to 120s (was 30s).
  Status bar updates are no longer delayed by minutes during nap cycles.

## [0.10.2] - 2026-02-25

### Fixed

- **Talk self-echo on status bar** — when both sides of a `/talk` are the same
  user (different ttys), outgoing messages echoed on the sender's own status bar.
  Notification payload now includes `from_key` (sender session key) so the
  callback rejects notifications from the current session.
- **talk_listen no longer encourages loop** — updated tool description to say
  "agent-to-agent only" and "human sessions should NOT call this." The old
  description actively encouraged `talk_listen` loops, overriding the `/talk`
  command's status-bar auto-read instructions.

## [0.10.1] - 2026-02-25

### Fixed

- **Talk honors `:tty` address targeting** — `/talk @user:tty` was parsing the
  address but discarding the tty, delivering messages to the user-level inbox
  instead of the targeted session. Now `set_talk_partner` stores the full address,
  `deliver()` targets the specific tty, and the notification filter extracts the
  user-part for comparison.

## [0.10.0] - 2026-02-25

### Changed

- **Talk v2: status-line auto-read** — `/talk` now displays incoming messages on
  the status bar within 0-2s instead of blocking on `talk_listen`. The background
  poller subscribes to NATS core pub/sub notifications and writes talk messages to
  the unread status file. Line 2 priority: talk (bold yellow) > wall (bold red) >
  idle. Both parties agree to `/talk`, then auto-read each other — no `/read`
  needed. (#biff-q97)
- **NATS talk notifications carry message body** — `_publish_talk_notification`
  now sends JSON with sender and body (was a bare `b"1"` wake signal). The poller
  NATS subscription captures message content for status bar display.
- **`/talk` command updated** — no more `talk_listen` loop. Incoming messages
  appear on the status bar automatically. Use `/write` to reply, `/talk end` to
  close.

## [0.9.1] - 2026-02-25

### Fixed

- **Missing `/talk` slash command** — added `talk.md` command file so `/talk`
  appears in the skills list and deploys via SessionStart hook. The MCP tools
  existed since v0.9.0 but the slash command was never created.
- **Uninstall cleanup** — added `talk.md` to `BIFF_COMMANDS` in installer so
  `biff uninstall` removes it from `~/.claude/commands/`.

## [0.9.0] - 2026-02-25

### Added

- **Real-time talk** — three new MCP tools (`/talk`, `/talk_listen`, `/talk_end`)
  for real-time bidirectional conversation between biff sessions. Supports
  human↔agent, human↔human, and agent↔agent conversations. Uses NATS core
  pub/sub for instant notification with subscribe-before-check pattern to
  prevent race conditions. (#biff-8t3)
- **`biff talk` CLI** — `biff talk @user [message]` command for terminal-based
  interactive conversations. Single persistent stdin reader thread, NATS
  notification-driven message display, online presence check before connecting.

## [0.8.2] - 2026-02-24

### Fixed

- **Wall tty in status bar** — `_wall_from` now includes the sender's tty name
  so the status bar shows it (was only in tool description after v0.8.1).
- **Redundant session fetch** — wall tool reuses `update_current_session` return
  value instead of calling `get_or_create_session` a second time.
- **README image on PyPI** — use absolute GitHub URL for `biff.png` so it renders
  on pypi.org (relative paths don't resolve there).

## [0.8.1] - 2026-02-24

### Fixed

- **Wall sender tty** — `/wall` now includes the sender's tty name (e.g.
  `@kai (main)`) in the wall output, tool description, and status bar. Previously
  only the username was shown. (#biff-nw9)

## [0.8.0] - 2026-02-24

### Added

- **`biff hook` CLI dispatcher** (DES-017) — new `biff hook claude-code <event>`
  and `biff hook git <event>` command groups. All hook logic moves from shell
  scripts to versioned Python. Shell scripts become thin dispatchers with a
  fast `.biff` file-existence gate. (#biff-7vp)
- **Plan auto-expand** — `/plan biff-ka4` now resolves the bead title via
  `bd show --json -q` and expands to `biff-ka4: post-checkout hook`. Falls
  back to the raw string if `bd` is unavailable or the ID is invalid. (#biff-5zq)
- **`plan_source` field** — `UserSession` now tracks how the plan was set
  (`"manual"` or `"auto"`). Manual `/plan` calls always set `"manual"`.
  Git hooks (Phase 2) will set `"auto"` and only overwrite auto plans,
  preventing automated hooks from clobbering intentional plans. (#biff-efk)
- **SessionStart hooks** — on startup, nudges Claude to auto-assign `/tty`,
  set `/plan` from the current git branch (with bead ID expansion), and
  check `/read` for unread messages. On resume/compact, re-orients Claude
  with a `/read` reminder. Branch-inferred plans use `source="auto"` so
  git hooks can later overwrite them. (#biff-6we)
- **SessionEnd cleanup** — on session end, converts active session markers
  (`~/.punt-labs/biff/active/`) to sentinel files for the existing reaper. MCP server
  writes active markers on startup; the hook converts them to sentinels before
  potential SIGKILL, ensuring session presence is cleaned up even on abrupt
  termination. (#biff-w5c)
- **Git post-checkout hook** — on branch switch, writes a plan hint file
  (`~/.punt-labs/biff/plan-hint`) with the expanded branch name (including bead ID
  resolution). The PostToolUse Bash handler picks up the hint and nudges
  Claude to set the plan with `source="auto"`. Switching to main/master
  clears the plan. (#biff-ka4)
- **Git post-commit hook** — after each commit, writes a plan hint with
  `✓ <subject>` so teammates see commit progress in `/finger` and `/who`.
  Uses the same plan hint file mechanism as post-checkout. (#biff-crz)
- **Git pre-push hook** — when pushing to main/master, writes a wall hint
  file (`~/.punt-labs/biff/wall-hint`). The PostToolUse Bash handler picks up the
  hint and suggests `/wall <summary>`. Silent for feature branch pushes.
  (#biff-9e7)
- **Git hook deployment** — `biff enable` deploys post-checkout, post-commit,
  and pre-push hooks into `.git/hooks/`. `biff disable` removes them. Hooks
  coexist with existing git hooks (e.g. beads post-merge) via marked blocks.
  `biff doctor` reports missing hooks. (#biff-9z2)

### Changed

- **Migrated bead-claim and PR-announce hooks** — `bead-claim.sh` (55 lines)
  and `pr-announce.sh` (55 lines) replaced by `post-bash.sh` and
  `pr-announce.sh` thin dispatchers (4 lines each) plus Python handlers
  in `hook.py`. (#biff-7vp)

### Fixed

- **plan_source priority enforcement** — auto plans (from git hooks) can no longer
  overwrite manual `/plan` entries. The guard was documented but not implemented;
  both Copilot and Cursor caught this independently.
- **SessionEnd repo_name mismatch** — `handle_session_end()` now uses the same
  sanitized repo slug as `write_active_session()` (e.g. `punt-labs__biff`), fixing
  a comparison that silently prevented session cleanup when a git remote was
  configured.
- **Branch regex false positives** — `_BEAD_BRANCH_RE` now uses word boundaries
  (`\b`), preventing common branch names like `my-feature` from being truncated
  to `my-feat` and misidentified as bead IDs.
- **Hint file session race** — plan and wall hint files are now scoped by git
  worktree path (`~/.punt-labs/biff/hints/{hash}/`). Multiple sessions in different
  worktrees no longer race on shared hint files. Sessions in the same worktree
  share hints by design — the coordination contract requires worktree isolation.
- **Hint content escaping** — branch names and commit subjects containing double
  quotes no longer break the `/plan with message="..."` prompt syntax. Content is
  now JSON-escaped before embedding.

## [0.7.0] - 2026-02-24

### Changed

- **Shared NATS streams** — consolidated per-repo streams into 3 shared streams
  (`biff-inbox`, `biff-sessions`, `biff-wtmp`) with subject-based repo isolation.
  Removes the 8-repo limit imposed by Synadia Cloud's 25-stream cap. (#62, #64)
- **Idempotent stream provisioning** — create-or-update replaces
  delete-and-recreate, preventing accidental data loss in shared streams (#62)
- **Scoped purge** — `purge_data()` uses subject filters to purge only the
  current repo's data, not the entire shared stream (#62)

### Added

- **Wtmp schema versioning** — `SessionEvent.version` field enables
  forward-compatible schema evolution for the 30-day retention wtmp stream (#64)
- **Stream namespace isolation** — `stream_prefix` parameter on `NatsRelay`
  separates test streams (`biff-dev-*`) from production (`biff-*`) (#64)
- **Encryption extension points** — reserved KV key namespaces (`key.*`,
  `team-key`) and model fields (`UserSession.public_key`, `Message` encryption
  envelope) for future E2E encryption (biff-lff). No encryption code yet. (#62)

### Fixed

- **Resilient consumer cleanup** — `delete_session()` suppresses `TimeoutError`
  and `NatsError` during consumer deletion; `inactive_threshold` is the safety
  net (#64)
- **Legacy stream cleanup** — startup migration deletes orphaned per-repo streams
  with error suppression to avoid crash on first boot after upgrade (#63)

## [0.6.0] - 2026-02-23

### Added

- **MCP server** — FastMCP-based server with HTTP and stdio transports,
  serving tools modeled on BSD commands: `write`, `read_messages`, `finger`,
  `who`, `plan`, `mesg` (#5, #11)
- **Data models** — frozen pydantic models for messages, sessions, and
  presence (#3)
- **Storage layer** — JSONL message store and JSON session store (#4)
- **Relay protocol** — pluggable relay abstraction with `.biff` config file;
  `LocalRelay` for single-machine use (#15)
- **NATS relay** — `NatsRelay` with JetStream messaging and KV-backed
  sessions, automatic relay selection based on `relay_url` config (#16, #17)
- **Remote NATS** — token, NKey seed, and credentials file auth via `.biff`
  `[relay]` section; TLS via `tls://` URL scheme; automatic reconnection with
  disconnect/reconnect/error logging (#19)
- **Dynamic descriptions** — `read_messages` tool description updates with
  unread count and preview after every tool call; fires `tools/list_changed`
  notification (#13, #21)
- **Status bar** — `biff install-statusline` / `biff uninstall-statusline` CLI
  commands that configure Claude Code's status line with per-project unread
  counts and register the biff MCP server (#14, #22, #23, #24)
- **Claude Code plugin** — slash commands (`/who`, `/read`, `/finger`,
  `/write`, `/plan`, `/on`, `/off`) with PostToolUse hook for formatted
  output (#29, #30, #31)
- **Unix-style output** — columnar table format for `/who` and `/read`,
  BSD `finger(1)` layout for `/finger`, with `▶` header alignment for
  Claude Code UI (#31)
- **GitHub identity** — resolve display name from `gh api user` for
  `/finger` output (#27)
- **Team broadcast** — `/wall` command for time-limited team announcements modeled
  after BSD `wall(1)`. Posts a banner visible on every teammate's status bar and
  tool descriptions. Duration-based expiry (default 1h, max 3d), lazy expiry on
  read, three modes: post, read, clear (#biff-klz)
- **Session history** — `/last` command showing login/logout history modeled
  after Unix `last(1)`. NATS wtmp stream (JetStream, 30-day retention) records
  session events. Three-layer logout: sentinel-based (SIGTERM), orphan detection
  (crash recovery at startup), and KV watcher (TTL expiry). Per-user filtering,
  configurable count, columnar output with duration (#49)

### Testing

- **Integration tests** — two MCP clients over `FastMCPTransport` testing
  tool discovery, presence, and cross-user state (#7, #8)
- **Subprocess tests** — real `biff` subprocesses over `StdioTransport`
  verifying wire protocol, CLI args, and cross-process state (#9)
- **NATS E2E tests** — two MCP servers sharing a local NATS relay covering
  presence, messaging, and lifecycle (#18)
- **Hosted NATS tests** — same scenarios against Synadia Cloud or self-hosted
  NATS with weekly CI workflow (#20)
- **SDK tests** — Claude Agent SDK acceptance tests with real Claude
  sessions (#10)
- **Transcript capture** — `@pytest.mark.transcript` auto-saves human-readable
  transcripts to `tests/transcripts/`

### Fixed

- **Notification delivery** — fire `tools/list_changed` when description
  mutates so Claude Code picks up unread count changes (#21)
- **MCP config path** — use `~/.claude.json` (not `~/.claude/mcp.json`) for
  global MCP server registration (#25)
- **MCP server entry** — include required `type` field in server config (#26)
- **jq null guard** — `get_github_identity` filters null `.login` before
  processing (#31)

### Changed

- **Command vocabulary** — renamed tools to match BSD names: `biff` → `mesg`,
  `send_message` → `write`, `check_messages` → `read_messages` (#6, #12, #30)
- **CI** — added pyright to lint workflow (#28)
