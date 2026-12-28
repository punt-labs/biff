# Biff for OpenCode V2

The OpenCode agent sends and receives Biff mail. The manager can inspect
the same mailbox in the terminal. Use OpenCode 2.6.4, Node 22.23 or newer,
and a local Biff daemon with `/session`, `/events`, `/commands` and `/mcp`.
Older 1.28.1 releases lack these interfaces. Use a trusted single-user
server on Linux or macOS and a Biff-enabled Git checkout. The checkout
must include `.punt-labs/ethos/identities/opencode.yaml` with `kind: agent`.
The plugin never enables a checkout, grants access or changes the shell's
default mailbox.

## Install from a Biff release

Run `biff install --plugins opencode` with OpenCode, Node and curl on PATH.
The CLI verifies `biff-opencode-<version>.zip` from the matching GitHub
release before extracting it. The archive includes the locked runtime
dependencies. The installer links the verified directory into
`~/.config/opencode/plugins/` as `punt-biff-<version>-<digest>`. Each release
gets a new link name because a running OpenCode unloads a plugin whose link
changes its target. The installer removes its own older links, including the
`punt-biff` link of Biff 1.32.0 and earlier. It honors `OPENCODE_CONFIG_DIR`
and `XDG_CONFIG_HOME`.
Before you install Biff 1.32.0 or earlier over a newer release, run
`biff uninstall --plugins opencode`; the older installer cannot remove the
newer link. If you skipped that step and then uninstalled with the older
release, delete the leftover `punt-biff-<version>-<digest>` link by hand.
It leaves your JSONC files untouched. If you have a manually configured
copy, remove its entry before switching to the managed installation.

Run `biff doctor` and `opencode plugin list` to check registration.
When OpenCode supplies `OPENCODE_SESSION_ID`, `biff doctor` also checks the
MCP connection and requests a fresh snapshot of the current attachment.
It reports binding, freshness, wake and delivery separately. An unavailable
or denied probe leaves session state unverified. It never grants permission,
opens a mailbox or consumes a message. A connected MCP server can still
deny a tool call. Match `write *` for all destinations or `write kai:tty2`
for a single address.
`biff uninstall --plugins opencode` removes the owned links and receipt.
Cached versions remain under `~/.local/share/punt-labs/biff-opencode`
for rollback. Repository activation is a separate `biff enable` step.

## Develop from a local package

In `plugins/opencode`, run `npm ci`, then `npm pack`. Copy the absolute path
of the `.tgz` file that `npm pack` prints. In an empty install directory,
run `npm install` followed by that path.
Append the absolute path of `node_modules/@punt-labs/biff-opencode` there to
`plugins` in your OpenCode `opencode.json` or `opencode.jsonc`. One entry
loads both parts. Keep your other entries. Remove that entry to uninstall.
The package also exports its typed RPC contract at `./rpc`.

## Agent tools

The plugin contributes `biff` to the running MCP configuration and respects
an existing entry of that name. Remove conflicting legacy entries separately.
The first authorized tool call binds this top-level session. Two sessions
have distinct addresses even when they share the same server. Use `who`,
`finger`, `last`, `write`, `read_messages`, `plan`, `mesg`, `tty`, `wall`,
`talk`, `talk_read`, `talk_end` and `status`. In Code Mode, for example,
`return await tools.biff.who({})` lists the roster. The model cannot choose
its caller identity. An HTTP read is confirmed on the next identified tool
call from the same run. Always check delivery before retrying a write.

## Terminal controls

Type `/biff/` to browse commands. `/biff` opens the picker. Submit a complete
command to execute it once and see the result inline. No shell quoting is
needed. Missing arguments show usage. The picker and panel offer guided input.

```text
/biff/connect
/biff/who
/biff/finger kai:tty2
/biff/write kai:tty2 Ready for review?
/biff/inbox
/biff/read
/biff/talk kai:tty2
/biff/talk kai:tty2 Let's review the tests.
/biff/talk_read
/biff/talk_end
/biff/plan Reviewing the installer
/biff/plan --clear
/biff/mesg n
/biff/mesg y
/biff/last
/biff/wall
/biff/status
```

1. Run `/biff/connect` once per checkout and terminal profile. Joining an existing agent mailbox also
   requires a pairing approval. Approve only a request you just initiated.
   A mailbox from the earlier CLI-based plugin stays a separate human session.
2. `/biff/status` shows your user, terminal name and unread count.
   `/biff/who` lists teammates and supplies recipient choices for the picker.
3. `/biff/write` requires a full address such as `kai:tty2`. On uncertain
   delivery, check with the recipient before sending again.
4. `/biff/panel` opens the keyboard panel. Use `i` to inspect without marking
   mail read, `w` for people, `t` for talk, `a` for wall and `p` for plan.
   Use arrows to scroll, `f` for full screen and Escape to go back.
   Mail and Talk reads wait for the active session view or focused panel to
   accept the result. If interrupted, read again in the same session. Biff
   keeps unconfirmed Talk lines in memory for that run. Ending the session
   or restarting the daemon discards them.
5. `/biff/detach` clears automatic connection for this checkout and profile
   and ends the current agent session. Biff forwards unread mail to the
   shared agent account on end or expiry. Check pending mail before detaching.
   Closing a tab keeps the binding.

OpenCode evaluates the `biff` action for each request. Resources are the verb
or `write user:tty`. Use only trusted clients on a private server. OpenCode
2.6.4 supplies no caller identity in the RPC handler. On first connection the
terminal saves a random credential in its plugin storage. The server stores
its digest with the Biff session ID. A session ID alone cannot reopen mail.
Other profiles cannot reuse the binding. Protect local OpenCode data and use
an encrypted connection for remote access. An authorized client can claim an
unbound session, so this package is unsuitable for multi-user servers.

### Shared session history

Manager commands and results, including sent and received messages, become
part of the OpenCode session. Anyone with access to its history can see them.
OpenCode shows the result immediately and delivers it to the agent on the
next model step without starting another turn. Drafts, credentials and
background status checks stay out of the transcript.

Agent tools use OpenCode's native history. At low verbosity the host groups
activity. Medium adds a summary of Biff calls above the prompt. High shows
the current turn's arguments and output there. Use Alt+↑ and Alt+↓ for long
results. The panel and expanded agent results adapt tables to narrow screens.

The sidebar shows the agent
address, subscription state, unread count and active talk peer. A green dot
means the subscription is live. `mesg off` means messaging is disabled.
The unread count remains visible even when notifications are off.
The online count excludes this session. The time beside it is the local
time of the last roster snapshot, taken when attaching or running `/biff/who`.
Opening the sidebar does not poll the roster or read private mail.

Click the Biff heading to collapse or expand the section. The keyboard
equivalents are `/biff/toggle` and **Toggle Biff sidebar section** in the
command palette. The collapsed heading retains the unread count. OpenCode
remembers this preference across sessions.

An active broadcast has a two-line preview. Use `/biff/wall` for the full
announcement. The preview and count respect wall and roster permissions.
With the sidebar hidden, Biff uses one line above the prompt and shows only
an indicator for a wall. OpenCode's built-in footer stays intact. The server
can add a fixed unread reminder to the next model request. No private message
text appears in a status display or reminder.

### Automatic wake

Wake starts off. Use `/biff/wake-on` and `/biff/wake-off` for explicit choices.
Run `/biff/wake` or press `b` in the panel to toggle the saved choice.
Check `/biff/status` or the sidebar. This choice applies to the paired session,
including other terminals viewing it. Restarting restores the choice.
Disconnect pauses it until you reconnect. A different session or owner
does not inherit permission to spend model turns.

**Anyone on the relay can spend model turns.** Sender names are unverified.
Each new mail, Talk invitation, Talk line or other session's wall post can
start an idle turn. Biff groups bursts and rechecks pending activity before
delivery. The daemon limits attempts to one per kind in 30 seconds and ten
total in ten minutes. `mesg off` pauses delivery. A busy agent finishes its
work first. Biff does not resume an interrupted session.

If push disconnects, wake pauses. While opted in, Biff checks status at
most once every 30 seconds during reconnect attempts. Polls cannot start
turns. `/biff/status` shows delivery and retry times. `/biff/wake-off` stops
both automatic turns and fallback polling. Background checks require
noninteractive permission for `wake`, `snapshot` and `status`.

The turn receives a fixed reminder to call `read_messages`, `talk_read` or
`wall`. The next Biff MCP tool call on the same run confirms
a mail read. After receiving the final batch, call `biff.status` separately
before ending the turn. This confirms delivery without sending a reply.
A terminal preview leaves mail unread.

If access is denied, check the session, permission rules and checkout markers.
Run `biff doctor` and `biff session ls` on the server to diagnose failures.
Use `biff who` for agent presence and `biff session ls` for CLI sessions.

### Reconnecting

After a service reload, the server plugin looks for paired conversations
in this checkout. It restores the original mailbox and wake choice without
waiting for a terminal or starting a model turn. A disconnected session
stays disconnected. The server must load the checkout before recovery can
begin. When you switch projects, Biff uses the selected conversation's
directory for commands and sidebar updates.

Use `/biff/connect` to stay connected. An older paired session migrates
when the original terminal supplies its stored credential. When you
open a session in that checkout, Biff reconnects to its original mailbox or
creates a separate mailbox for a fresh session. An existing unpaired mailbox
still requires explicit pairing. Automatic connections need noninteractive
permission for `snapshot`, `connect` and `status`. They restore a saved wake
choice only for the paired session. `/biff/mesg on` and `/biff/mesg off`
set notifications independently of wake.

If `biffd` is unavailable, Biff retries the connection with exponential
backoff capped at 30 seconds, including on first connection. Attempts continue
until you disconnect. `/biff/disconnect` and `/biff/detach` are equivalent.
If saving fails, Biff retries the save. Restarting before it succeeds may
restore the prior setting. Writes and Talk
messages are never replayed automatically. Other live sessions stay connected
when you detach the current one.

## Evidence and limits

Release target: Tier 3 (full native). Release tier remains unverified.
Child sessions and remote workspaces are refused. The local transport uses
daemon proof and one-use tickets. Client certificates, signed sender grants,
and live cross-host delivery remain separate checks.

Use `make check-plugin-opencode` in the Biff repository for the complete
adapter checks. With Node 22.23 or newer, `npm run check` checks types and `npm test` runs
unit tests. `npm run test:installed` packs and installs in a temporary home,
starts isolated `opencode serve` and `biffd` processes, then checks activation,
permission prompts, two mailboxes, delivery, detach and session execution.
It requires Git, npm registry access and the host binaries on PATH.
Set `BIFF_TEST_TUI=1` to exercise `/biff` in a private tmux terminal too.
Set `BIFF_TEST_NATS=1` with `nats-server` on PATH to exercise Talk turns
using a private loopback relay with disposable credentials.
Set `BIFF_TEST_PEER=1` to run the packaged Devin hooks and stdio launcher
against the same private daemon. This also requires `sh`, `python3` and
`mcp-proxy` 0.7.0 or newer on PATH. The checkout defaults to Claude.
The packaged start hook opens `devin` through the installed Biff client.
An observer joins only after MCP reports the address. The fixture checks
the hook's handle, the MCP roster,
two-way mail, next-prompt notices in both directions and OpenCode wake.
The Devin hook must announce the reply once without exposing or reading it. Reads by
Claude and a second Devin session must leave the directed reply unread.
This tests routing after attachment, not account authorization. A
signed-in Devin client still needs to establish its own attachment.
For a local-only check without an OpenCode server, run
`make test-devin-mail` from the repository root with `/usr/bin/git`
and the candidate `biffd` and `biff` in the repository's `.venv/bin`.
An OpenCode observer checks numbered events on the private service.
The test checks both directions against Claude and OpenCode attachments
and a human CLI account. Two simulated Devin clients check directed mail,
prompt fallback while disconnected, shared mail after read confirmation
and unread mail returned at session end. A recording host revokes a
test grant during an authenticated lookup. It checks that a sibling
cannot grant permission and that a fresh grant permits one body-free
reminder. The message must remain unread. This does not start Devin,
or verify a real user grant. Concurrent shared reads must return one
copy. A NATS refusal is reported separately from an empty inbox. The
test checks both inboxes again after confirmation.

Run `node test/probe.mjs` for per-call routing and
`node test/notice-host.mjs` for controlled wake and interruption cases.

## Dependency advisory

The OpenCode SDK depends on `pacote`, which requests `tar` 7 through its
dependency chain. Versions through 8.0.1 are affected by
[GHSA-9239-v992-p74f](https://github.com/advisories/GHSA-9239-v992-p74f).
The release uses the package lock and overrides for `tar`, `glob` and
`minimatch`. Check `npm ls tar --omit=dev` after dependency updates.
