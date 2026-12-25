# biff

> Unix-style messaging and presence for people and coding agents.

[![License](https://img.shields.io/github/license/punt-labs/biff)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/punt-labs/biff/test.yml?label=CI)](https://github.com/punt-labs/biff/actions/workflows/test.yml)
[![PyPI](https://img.shields.io/pypi/v/punt-biff)](https://pypi.org/project/punt-biff/)
[![Python](https://img.shields.io/pypi/pyversions/punt-biff)](https://pypi.org/project/punt-biff/)
[![Working Backwards](https://img.shields.io/badge/Working_Backwards-hypothesis-lightgrey)](./prfaq.pdf)

<img src="https://raw.githubusercontent.com/punt-labs/biff/main/docs/biff.png" alt="The original biff mail notification app" width="116" align="right">

Biff lets software teams and their coding agents see who's online, share plans
and exchange messages from a terminal, Claude Code, Devin, OpenCode or Pi.
It adapts Unix commands such as `who`, `finger`, `write` and `talk` and takes
its name from Berkeley's 1980 mail notification program.
By default, sessions exchange messages through private files in your Git checkout.
To reach other machines, configure a shared NATS message server.

**Platforms:** macOS, Linux

## Quick Start

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/78c7d2e9/install.sh | sh
```

Run the same command to update. The installer sets up the CLI, the background
service (`biffd`) and plugins for supported coding harnesses it finds on your `PATH`.
It asks before updating shared tools or account plugins. Open a new shell if
your current one cannot find `biff`.

In a trusted Git checkout, enable Biff for yourself:

```bash
biff enable
```

List active sessions:

```bash
biff who
```

Start a new session in your coding harness. Use `/who` in [Claude Code](#claude-code-connection),
`/biff connect` then `/biff who` in [Pi](#pi), or `/biff/connect` then
`/biff/who` in [OpenCode](#opencode). OpenCode and [Devin](#devin) require
agent identities in the checkout. In Devin, verify `/biff:status` before
using `/biff:who`.

<details>
<summary>Choose Plugins or Install the CLI Only</summary>

For a plain terminal, a shell-capable agent or a machine that forbids
plugins, install the CLI and service without registering any plugins:

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/78c7d2e9/install.sh | sh -s -- --plugins none
```

Or set the environment variable on the shell that runs the installer:

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/78c7d2e9/install.sh | BIFF_PLUGINS=none sh
```

Replace `none` with a comma-separated list such as `claude,pi,opencode`
or use `devin` for local Devin. The flag overrides `BIFF_PLUGINS` for
one run. Export `BIFF_PLUGINS` to keep your choice across updates.
The deprecated `--no-plugin` and `BIFF_NO_PLUGIN=1` mean `--plugins none`.

With no selection, each run checks all eligible harnesses again. To add Claude
Code later, run `biff install --plugins claude`. Omitting a harness leaves its
plugin installed. Use `biff uninstall --plugins pi` to remove just Pi.

</details>

<details>
<summary>Manual Install</summary>

See [Manual Install](docs/guides/INSTALLING.md#manual-install) for uv, pip
and Homebrew. Once the CLI is on your `PATH`, preview the integrations:

```bash
biff install --dry-run
```

```bash
biff install
```

</details>

<details>
<summary>Verify the Installer and Installation</summary>

Before running the command, inspect the [pinned installer](https://github.com/punt-labs/biff/blob/78c7d2e9/install.sh).
After installation, check the service and plugins:

```bash
biff doctor
```

On `main`, a failed plugin check leaves the other plugin, relay and service
checks running. For a version mismatch, preview the repair for the named
harness. For example:

```bash
biff install --plugins pi --dry-run
```

Check which activation setting applies in your checkout:

```bash
biff status
```

See [installation and recovery](docs/guides/INSTALLING.md#what-biff-install-does)
for prerequisites and release limitations.

</details>

## Features

- **Claude Code slash commands** --- use `/who`, `/write`, `/read`, `/talk` and `/wall` through Biff's Model Context Protocol (MCP) server
- **CLI and interactive shell** --- `biff` on its own starts a shell with history, tab completion and live notifications
- **Mailboxes** --- check shared account mail and mail addressed to your session in the CLI, Claude Code, Devin, OpenCode or Pi
- **Local by default** --- with no relay configured, your agents on one machine message each other through files under the repo's `.punt-labs/local/biff/relay/`, with no network
- **Cross-machine presence and messaging** --- choose the shared demo relay, a self-hosted Docker relay or your own NATS server; use TLS for remote connections
- **Agents and humans in one list** --- agent sessions appear in `/who` next to people, set a `/plan`, and send and receive `/write` and `/talk`
- **Status bar** --- an opt-in addition to your Claude Code status line showing unread count, wall broadcasts and talk messages
- **Activation** --- enable Biff privately in a checkout or commit the project settings to share a default with your team

## What It Looks Like

A **mailbox** holds unread messages for an account or one of its sessions
in a repository. `/who` lists sessions. Each has a full address such as
`claude:tests`, where `claude` is the account and `tests` is the session
name (tty). You won't see a separate row for `claude`.

- **One session:** While `claude:tests` is active, only that session can
  read mail sent to `claude:tests`. It never reads another live tty's mail.
- **Any session on the account:** Send to `claude` to leave one shared copy
  in the destination repository. The first session to confirm receipt takes
  it. Other sessions won't see it in their next read.

Each read checks both mailboxes. Use the address shown by `who`. Here
`claude` is the configured agent account and `kai` is a person. A harness
name alone doesn't tell you the account. The CLI and Claude Code accept
either address for mail. OpenCode's `/biff/write` requires `user:tty`.

| Where | Check mail | Which session reads it |
|-------|------------|------------------------|
| [Claude Code](#claude-code-connection) | `/read` | The Claude Code session connected through MCP |
| [Devin](#devin) | `/biff:read` | The `devin` session shown by `/biff:status` |
| [OpenCode](#opencode) | `/biff/read` | The `opencode` session paired with `/biff/connect` |
| [Pi](#pi) | `/biff read` | The named CLI session Pi creates with `/biff connect` |
| [Terminal](#named-sessions) | `biff read` | The selected CLI session; use `biff -s review read` to choose `review` |

The examples show Biff's tool results for Claude Code (`> /…`) and terminal
output (`$ biff …`). Machine names, paths and times are illustrative.
Session history and live Talk require NATS.

### See Who's Online

```text
> /who

▶  NAME           K    MGR  REPO   IDLE  S  P  HOST
   claude:tests   [A]  kai  myapp  0m    +  +  devbox
   kai:review               myapp  0m    +  +  devbox
   claude:tty2    [A]  kai  myapp  0m    +  -  devbox
   opencode:tty1  [A]  kai  myapp  0m    +  -  devbox
```

| Column | Meaning |
|--------|---------|
| `NAME` | Address to use with `/write` and `/talk` (`user:tty`) |
| `K` | `[A]` marks an agent session; blank for people |
| `MGR` | On agent rows, the person behind the agent (from `git config user.name`, or the OS user); hidden when no row has a value |
| `REPO` | Repository where the session is working |
| `IDLE` | Time since the session's last tool use |
| `S` | `+` notifications on, `-` muted (`/mesg n`); mail still arrives |
| `P` | `+` the session has a plan; `/finger` shows it |
| `HOST` | Machine running the session |
| `NPUB` | Abbreviated public key, shown when one is available |

### Send a Message

```text
> /write kai:review "Ready for review?"

Message sent to kai:review.
```

Kai reads the message in the `review` CLI session and replies twice:

```text
$ biff read
▶  1 new message
   FROM          DATE              MESSAGE
   claude:tests  Fri Dec 25 15:09  Ready for review?

$ biff write claude "Build passed."
Message sent to claude.

$ biff write claude:tests "Please check reconnects."
Message sent to claude:tests.
```

### Check Your Inbox

Back in Claude Code, `claude:tests` reads first and sees both replies:

```text
> /read

▶  2 new messages
   FROM        DATE              MESSAGE
   kai:review  Fri Dec 25 15:09  Build passed.
   kai:review  Fri Dec 25 15:09  Please check reconnects.
```

Now `claude:tty2` sees neither reply. If it had read first, it would have
seen only `Build passed.` and left `Please check reconnects.` for `claude:tests`.

When a session ends, Biff can forward its unread mail to the account.
If you write to an inactive tty and Biff can locate the account, it tells
you where it delivered the message:

```text
$ biff write claude:gone "Please check reconnects."
gone has no active session; delivered to claude's mailbox in myapp (their next session there will see it).
```

On the local relay, one session can read shared mail while another
confirms a different batch. Biff reserves each shared message for up
to 30 seconds while the first reader confirms receipt. If confirmation
fails, the message can appear again. Directed mail stays separate.

<details>
<summary>More examples: /finger, /plan, /last, /wall, /talk, /mesg</summary>

### Check What Someone Is Working On

```text
> /finger kai

▶  Login: kai                            Messages: on
   On since Fri Dec 25 15:09 (UTC) on review, idle 0:00
   Launched by: kai
   Host: devbox  Dir: "/home/kai/myapp"
   Plan:
    "Reviewing the auth fix"
```

`Launched by:` names the OS user who started the session. If the repository
has ethos team data (`.punt-labs/ethos/teams/*.yaml`), `/finger` also shows
the agent's role, such as `coo (engineering) — reports to ceo (jfreeman)`,
or a `Roles:` block for several roles. Here's the CLI output without team data:

```text
$ biff finger claude
▶  Login: claude [agent]                 Name: "claude"
   Messages: on
   On since Fri Dec 25 15:09 (UTC) on tests, idle 0:00
   Launched by: kai
   Host: devbox  Dir: "/home/kai/myapp"
   Plan:
    "Checking reconnects"
```

### Set Your Status

```text
> /plan "Checking reconnects"

Plan:
   Checking reconnects
```

For an issue in beads, Linear, Jira or GitHub Issues, write the ID and its title as `ID: title`; biff publishes the plan as written:

```text
> /plan "PL-2211: remove the Lux beads hint"

Plan:
   PL-2211: remove the Lux beads hint
```

When the agent moves an issue to in progress, biff reminds it to set that plan:
after `bd update <ID> --claim` (or `--status in_progress`), after a Linear
`save_issue` whose `state` is In Progress or `started`, and after any Jira
`transitionJiraIssue`, worded "if it is now in progress". The reminder names
the tracker's tool that gives the title. A failed call never reminds.

### Session History

This example uses a separate NATS run with three sessions.

```text
> /last

▶  NAME           REPO   HOST    LOGIN             LOGOUT           DURATION
   kai:tty1       myapp  devbox  Fri Dec 25 15:08  still logged in  -
   opencode:tty1  myapp  devbox  Fri Dec 25 15:08  still logged in  -
   claude:tty1    myapp  devbox  Fri Dec 25 15:08  still logged in  -
```

The login records show the original names, before Kai and Claude renamed
their sessions `review` and `tests`. Use `/who` for current addresses.

### Broadcast to the Team

```text
> /wall "Release freeze" 2h

Wall posted (1h 59m):
   Release freeze
```

Biff shows the time remaining. Teammates with the Biff status bar installed
see the sender and announcement in bold red until the wall expires.

### Talk in Real Time

```text
> /talk kai:review "Can you review PR #42?"

Invite sent to kai:review. Your first line goes to them when they accept; talk_read shows replies.
```

Talk works like BSD `talk`: you send an invite, and the conversation starts when the other side accepts. Either side can end the conversation.

Talk has no offline mailbox. During a relay outage, Biff keeps up to 100 unsent lines in memory per conversation. When the queue is full, Biff tells you the next line was not queued. Read Talk to retry the queued lines before sending that line again.

In a terminal, `biff talk user:tty` (or `talk user:tty` in the `biff` shell) opens the same conversation: it invites, or accepts an invite, and then you type lines and `end` hangs up. biffd holds the conversation, so it needs a NATS relay; on the local relay `biff talk` says so and exits 1.

Agent sessions in Claude Code receive Talk invites and messages too: `/talk claude:tests` reaches the agent above. With [Channels](#channels-claude-code), Claude Code can receive an invitation as an event. Otherwise, run `/read 1m` in the agent's session to have it check every minute, or `/read` to check now. See [Agent Workflow](docs/guides/AGENT_WORKFLOW.md#real-time-agent-conversation) for details.

### Mute Notifications

```text
> /mesg n

is n
```

Your status bar shows `(n)` instead of the unread count. Messages still arrive.
Use `/read` to check now or `/mesg y` to resume notifications.

</details>

## Commands

### Claude Code

| Command | Origin | What it does |
|---------|--------|--------------|
| `/who` | BSD `who` | List active sessions |
| `/finger user` | BSD `finger` | Show a user's sessions, status and plan |
| `/write user "text"` | BSD `write` | Send to an account, or use `user:tty` for one session |
| `/read [duration \| n \| status]` | BSD `from` | Check this session's mail, shared account mail and Talk; a duration such as `5m` checks on that interval, `n` stops, `status` shows the interval |
| `/plan "text"` | BSD `.plan` | Set your status line |
| `/tty name` | BSD `tty` | Name the current session |
| `/last [user] [count]` | BSD `last` | Show session login/logout history |
| `/wall "text" [duration]` | BSD `wall` | Broadcast to the team; `/wall clear` removes it |
| `/talk user ["message"]` | BSD `talk` | Start a real-time conversation |
| `/mesg y` \| `/mesg n` | BSD `mesg` | Resume or mute notifications |
| `/biff enable` \| `/biff disable` | --- | Turn biff on or off for this repo (same as `biff enable` / `biff disable`) |

Each command is also available with the plugin prefix, for example `/biff:read`.

### CLI

Run these commands from a terminal or SSH session. Biff starts the per-user
daemon on demand. If it cannot start, the command exits with status 1 and
explains why. See [Relay Settings for CI and Containers](#relay-settings-for-ci-and-containers)
for the exception to this rule.

| Command | What it does |
|---------|--------------|
| `biff` | Start the interactive shell |
| `biff who` | List active sessions |
| `biff finger kai` | Show what kai is working on |
| `biff write kai "review the PR"` | Send to Kai's account; use `kai:review` for the `review` session |
| `biff read` | Check the selected CLI session's mail and shared account mail |
| `biff plan "debugging websocket reconnect"` | Set your status (`--clear` removes it) |
| `biff last kai --count 10` | NATS session history, optionally filtered by user (default 25 entries) |
| `biff wall "deploy freeze" --duration 2h` | Broadcast to the team |
| `biff wall` | Show the active wall |
| `biff wall --clear` | Remove the active wall |
| `biff mesg off` | Mute notifications (`on` to resume; `y`/`n` also work) |
| `biff tty dev` | Name this session `dev` |
| `biff status` | Connection state and unread count |
| `biff watch` | Print one JSON line per arrival (unread count, mail, wall) until interrupted |
| `biff talk kai "can you review?"` | Real-time conversation over NATS |

Setup and maintenance commands:

| Command | What it does |
|---------|--------------|
| `biff install` | Install biffd's user service and selected plugins. Preview with `--dry-run`; use `--non-interactive` to close plugin installer input. Use `--plugins devin --devin-scope local` for Devin. Changes nothing in any repo. |
| `biff install --recover` | Restore interrupted proxy and preference writes without starting a new installation. |
| `biff enable` | Turn biff on for this checkout (see [Setup](#setup)) |
| `biff disable` | Turn biff off for this checkout without changing shared activation |
| `biff doctor` | Summarize health and advisories. Use `biff doctor --verbose` for all checks and individual channel results. |
| `biff daemon serve` | Run biffd, the per-user daemon, in the foreground. It serves commands, hooks, MCP and notifications on one loopback port. See [environment-variable relay overrides](docs/guides/INSTALLING.md#environment-variable-relay-overrides-ci-containers-systemd). |
| `biff daemon install`, `uninstall` | Install or remove biffd's user service alone (systemd user unit, macOS LaunchAgent) |
| `biff daemon start`, `stop`, `restart`, `status` | Control the service; `status` shows whether it is installed and running, and its version. `install`, `start` and `restart` wait up to 30 seconds for biffd to answer `/health` (set `BIFF_DAEMON_HEALTH_WAIT` to a number of seconds up to 600) and print one line to stderr when the wait passes 3 seconds; a biffd that is running but not yet answering exits 4 with `still starting`, not a failure; `status` also prints biffd's pid |
| `biff install-statusline` | Add biff to your Claude Code status line |
| `biff uninstall-statusline` | Restore your original status line |
| `biff uninstall` | Remove managed integrations, profile and backup, biffd's service and this clone's biff git hooks. `--plugins LIST` removes only the named managed integrations and preserves shared resources. |
| `biff version` | Print the package version, and the plugin version if installed |

The MCP server remains available for initialization and tool discovery when the
relay is unreachable or rejects authentication. Tool calls report a relay
connection failure until connectivity is restored; established connections keep
reconnecting indefinitely after a disconnect.

Global flags go before the subcommand:

| Flag | What it does |
|------|--------------|
| `--json` | Print JSON instead of text, e.g. `biff --json who` |
| `--verbose`, `-v` | Debug logging to stderr |
| `--quiet`, `-q` | Suppress output from messaging and presence commands |
| `--session name`, `-s name` | Use an existing CLI session by name or ID; overrides `BIFF_SESSION` |
| `--user name` | Act as another identity, e.g. `biff --user github-actions wall "CI failed"` for a bot |
| `--no-telemetry` | Disable local usage capture for this invocation |
| `--version` | Print the version and exit |

On a Devin VM, GitHub may not return a user for its integration credentials.
Run `biff --user devin who` (and pass `--user devin` to other biff commands)
to use the team handle instead of the VM's OS username. GitHub remotes
rewritten through Devin's Git proxy still use the GitHub owner and repo for
presence and peer discovery.

### Diagnostics and Usage

The CLI (including the interactive shell and status line), MCP server
and hooks (including detached session cleanup) write diagnostics to the
same private file, `~/.punt-labs/biff/logs/biff.log`. The file records INFO
and above and rotates at 5 MiB with five backups. Terminal diagnostics go to
stderr (WARNING and above by default).
Sessions that stopped responding without deregistering are not shown by
`/who`; it logs them there as one INFO line, `N sessions stopped responding
(last seen ...)`.

Local usage capture is on by default. It records supported CLI command
names and MCP tool names, durations and protocol outcomes in a separate
private SQLite store, `~/.punt-labs/biff/telemetry.db`, for 90 days. It
does not record command arguments, tool results, identities, or messages,
and Biff does not send usage data over the network. Set `PUNT_TELEMETRY=off`
or `BIFF_TELEMETRY=off`, or pass `biff --no-telemetry <command>` to disable
capture. Any off switch wins.

### Interactive Shell

Run `biff` with no arguments:

```text
biff 1.31.0 — kai:review
Commands: finger, last, mesg, plan, read, status, tty, wall, who, write, talk, timestamps, exit

kai:review ▶ who
▶  NAME           K    MGR  REPO   IDLE  S  P  HOST
   kai:review               myapp  0m    +  +  devbox
   claude:tests   [A]  kai  myapp  0m    +  +  devbox
   opencode:tty1  [A]  kai  myapp  0m    +  -  devbox
kai:review ▶ timestamps on
Timestamps on.
kai:review ▶ talk claude:tests
Waiting for claude:tests to respond... (type 'end' to cancel)
Connected to claude:tests. Type 'end' to return to REPL.

kai:review ▶ Can you check the auth fix?
▶  [15:11] claude:tests  Checking now.
kai:review ▶ end
Talk with claude:tests ended.
kai:review ▶ exit
```

The shell logs your session in and out, keeps your presence current, and prints wall broadcasts and new-message alerts while you sit at the prompt. It has line editing, history (kept in `~/.punt-labs/biff/repl_history`) and tab completion. `timestamps on` / `timestamps off` adds a local `[HH:MM]` stamp to incoming talk messages for the current shell only.

### Named Sessions

Commands from one shell share one durable session with one `ttyN`: the session, its presence row and its tty name outlive each `biff` process. biffd keeps the session records. It sweeps them once at start and every 10 minutes: a session unused for 8 hours goes dormant (name and inbox kept; the next command revives it), and a dormant session is removed after 3 days.

| Command | What it does |
|---------|--------------|
| `biff session new --tty main` | Create `main` and make it the default; fails if the name is taken |
| `biff session ls` | Show this machine's CLI sessions with name, user, repository, state and ID |
| `biff session use main` | Select `main` as this repository's default without attaching |
| `biff -s main write kai "hi"` | Run one command as `main` |
| `biff session end main` | End the session and forward unread mail to your user mailbox |

Without `-s`, a command runs as the first of: `BIFF_SESSION`; this repo's default (`biff session use`, or the last `session new`); a fresh session. The `session` verbs run as that session too; in a repo with no session a verb makes one to run as and ends it before the verb runs, so `session ls` there lists nothing and `session new --tty tty1` may take the first name. A shell is always a CLI session, even when run from Claude Code. An explicit `-s` naming an unknown or ended session is an error and never creates one; an ended session is never revived, but `biff session new --tty <name>` may reuse the name.

### Keys and Agent Attestation

Run owner commands from your own shell. Biff refuses them when it sees
`CLAUDECODE`, `OPENCODE`, or `DEVIN_TRACEPARENT` set to a nonempty value.
These markers can prevent mistakes. They do not prove identity or
replace the vault's check for your presence.

Each person and each agent has one Nostr key. You sign each agent's public key, and the signature expires: 24 hours by default, 7 days with `--image` for an agent image, or set `BIFF_ATTESTATION_HOURS`. A receiver checks the expiry on its own clock.

| Command | What it does |
|---------|--------------|
| `biff key init` | Create your owner key and print its public key (`npub`) |
| `biff key agent claude` | Create an agent key and publish its `npub` |
| `biff key attest claude --hours 24` | Sign the agent's key in person for 24 hours |
| `biff key attest claude --npub npub1...` | Confirm a directory key using the full public key you verified independently |
| `biff key show claude` | Check the agent's public key and your signature |

When this machine holds the agent's key, `attest` signs it. When only the shared directory has it (an agent image holds the key), `attest` prints the npub and refuses until you pass `--npub` with that same value: the directory is unauthenticated, so you confirm the key out of band first.

When public keys are available, `biff who` shows abbreviated keys in the
NPUB column. A published key alone cannot prove that a session holds it.
`biff key show` checks the signature against the owner key saved on this
machine. `unpinned` means the signature verifies against the published
key but no local record confirms that key.

**Any program running as your user can change the local owner key.** An
agent could replace both that record and the directory entry, producing a
match. `show` and `who` display only validated public keys and strip control
characters from directory data.

<details>
<summary>Key Storage and Verification Results</summary>

Keys are published and looked up under your GitHub login, the same name `biff who` shows; `--owner` overrides it. Public keys go in `~/.punt-labs/biff/nostr.yaml`. When the `ethos` command is installed they go in that name's ethos `nostr` ext namespace instead, and ethos refuses a name that no identity has. biff does not map a GitHub login to a different ethos handle.

Private keys never enter the repository or an ethos ext file. Agent keys rest in the OS keyring when the machine has one, and in passphrase-sealed files under `~/.punt-labs/biff/keys/agent` when it has none. The first `biff key` command on a machine records which of the two it chose, in `~/.punt-labs/biff/keys/agent-backend` (`keyring` or `file`). That choice stays: a machine that chose files keeps using them after a keyring appears, and a later session that cannot reach a keyring the machine chose refuses to create or sign anything, with a message naming the keyring, rather than starting a second key store. `biff key show` reads only public data and opens no private vault, so it still works in that session. To move agent keys to another backend, edit that file after moving the keys yourself; biff does not migrate them. The public half of your owner key is pinned in the clear in `~/.punt-labs/biff/keys/owner/<handle>.pub` (directory 0700, file 0600), so `biff key show` verifies an attestation from that record without a passphrase, a keyring or any private vault. It reports "unverified" only when the record cannot be read (for example, permission denied), and "invalid" when the record is damaged. `biff --json key show` reports the verdict and where the owner key stands: `valid` or `expired` only when the owner key matched the local pin; `unpinned` or `unpinned-expired` when the signature verifies but this machine holds no pin for the owner; `unverified` when the pin cannot be read; `invalid` when the pin contradicts the published key, is damaged, or the attestation does not verify; `no-owner-key` when no key is published for the owner. Your owner key rests in a macOS keychain item that trusts no application, or on Linux in a file sealed by a passphrase that biff reads only from `/dev/tty`. An agent process cannot create the owner key or sign with it.

**When macOS asks to let `security` read the owner key, click Allow. Never click Always Allow.** Always Allow adds `/usr/bin/security` to the item's access list, and from then on any program you run, an agent included, reads the key with no prompt. biff checks the access list before every read and refuses an item that trusts an application; the fix is to delete the item, run `biff key init` again and re-attest your agents.

</details>

## Setup

Use a Git repository. The CLI uses your GitHub login when available through
the authenticated `gh` command and can fall back to your operating system username.

`--user <handle>` (or `BIFF_USER`) overrides it; when the repo registers that handle as a `kind: agent` ethos identity, the session is flagged `[A]` in `/who`. `BIFF_OWNER` names the human behind an agent for the MGR column when `git config user.name` is the bot's.

Without a configuration file, biff uses the local relay: sessions on this machine find each other and nothing leaves it. Add a configuration file when you want a fixed team roster, cross-machine presence through a NATS relay, or a different set of peer repos. Commit it as `.punt-labs/biff/config.yaml`:

```yaml
team:
  members: ["kai", "eric", "priya"]

relay:                          # optional: omit it to use the local relay
  type: nats                    # local (the default), demo or nats
  url: "tls://relay.example.com:4222"

peers:
  orgs: ["my-org"]              # find repos with active sessions in this GitHub org
  repos: ["my-org/other-repo"]  # repos that are always visible
```

The `peers:` key makes `/who`, `/write` and `/finger` reach sessions in other repos. `orgs` finds repos with active sessions; `repos` lists repos that are always visible. Both are optional.

Mail stays in the destination repository. A read checks only that repository's
mail for your session and account. For `/write user` (no tty), Biff prefers
your repository if the recipient has a session here. Otherwise it uses their
most recently used visible repository. With no visible session, Biff leaves
the message for that account in your repository.

Put per-user relay credentials (a token, NKeys seed or credentials file path) in the gitignored `.punt-labs/biff/config.local.yaml`, never in the committed file. See [Installing](docs/guides/INSTALLING.md) for the schema, [relay configuration](docs/guides/INSTALLING.md#relay-configuration) to choose the demo relay, the Docker relay or your own NATS server, and [environment-variable relay overrides](docs/guides/INSTALLING.md#environment-variable-relay-overrides-ci-containers-systemd) for the five `BIFF_RELAY_*` variables used in CI and containers.

### Relay Settings for CI and Containers

In CI, `biff wall` with `BIFF_RELAY_*` settings contacts the relay directly,
without a session or daemon. Posting and clearing reach the configured repo
and every repository in the configured organizations. Reading shows only the
configured repo's wall. A refusal exits with status 1.

GitHub Actions can supply `BIFF_RELAY_URL` through a repository or
organization variable. When the committed settings leave this choice to
Actions, `biff doctor` reports CI delivery as unverified. Check the latest
**Biff CI Notifications** run that actually ran the `biff wall` step.
Look for `Wall posted` in its log. Successful builds skip this notification.

Without a service manager, the first command starts `biffd` with its own
`BIFF_RELAY_*` settings. Later commands must supply the same names and values.
The daemon reports differing variable names and shows the active names in
`biff daemon status`. It requires `BIFF_RELAY_URL` with credentials and sends
them only to that address. Under systemd or launchd, use
`.punt-labs/biff/config.local.yaml` instead. Those services reject commands
with `BIFF_RELAY_*` overrides.

### Installation and Repository Activation

- **`biff install`** (once per machine) provisions Biff and biffd without enabling any repo. With no eligible harnesses, it installs the CLI and service only. The Claude Code plugin provides the MCP server, slash commands and Claude Code hooks for your user account.
  - Run `biff install --dry-run` to see detected harnesses, versions and prerequisites. Biff checks executables on `PATH`. Set `BIFF_CLAUDE_BIN`, `BIFF_DEVIN_BIN`, `BIFF_PI_BIN` or `BIFF_OPENCODE_BIN` to override a path. Overrides still undergo identity and version checks.
  - Choose a comma-separated subset of `claude,devin,pi,opencode` with `--plugins`, or use `--plugins none` (legacy alias: `--no-plugin`). Omitting a harness leaves its plugin installed. A later plain install detects all eligible harnesses again, including those removed with a selective uninstall.
  - An unavailable explicit request stops installation before service or plugin changes. Automatic discovery skips unavailable binaries, signed-out Devin and disabled or managed integrations. A conflicting installation requires manual reconciliation.
  - Devin uses `--devin-scope local` by default. The shipped policy blocks `--devin-scope cloud`.
  - After an interruption, run `biff install --recover`. Inspect native packages and the user service separately. See [recovery instructions](docs/guides/INSTALLING.md).
- **`biff enable --scope project`** (once per repo, same as `/biff enable project`):
  - writes `.punt-labs/biff/enabled` (the on switch), `.punt-labs/biff/CLAUDE.md` (a guide for agents) and `.github/workflows/biff-notify.yml` (a CI workflow); commit these
  - adds an `@.punt-labs/biff/CLAUDE.md` import line to the repo's `CLAUDE.md`
  - adds biff's permission rules to the repo's `.claude/settings.json`; biff commands that change settings still ask for your approval
  - installs git hooks in this clone's `.git/hooks/` that suggest a plan after each commit and a /wall after a push to the default branch; the hooks are not committed, so each clone that wants the hooks runs `biff enable --scope project` once

  `biff disable --scope project` removes the shared activation, leaving the deposited guide dormant.

- **`biff enable`** (same as `/biff enable`, or explicit `--scope local`) activates just
  this checkout. It writes an ignored marker and guide in `.punt-labs/local/biff/`,
  adds the import to `CLAUDE.local.md` and grants to `.claude/settings.local.json`.
  It installs no Git hooks or CI workflow and changes no tracked files.
  If necessary Biff adds the ignore rules to Git's local `info/exclude`.

Bare `biff enable` and `biff disable` default to **local**. Use `--scope project`
for team activation and in shared rollout scripts. Local disable leaves the
team's settings and guide in place but turns integration off in this checkout.
Use `biff disable --scope project --opt-out` to keep both scopes off, and
`biff enable --scope project --clear-opt-out` to lift that policy.
Existing guides are pinned until `enable --refresh`; an occupied notify workflow
that differs from Biff's render is left alone unless given `--replace-workflow`.

Run `biff status` or `biff doctor --verbose` to check activation.
[Installing](docs/guides/INSTALLING.md) has the full guide.

### Devin

Check the plugin source before updating. The [pinned release CLI](https://github.com/punt-labs/biff/blob/78c7d2e9/packages/punt-biff-cli/src/biff/cli/devin_install.py)
uses `punt-labs/biff#devin-plugin`. The [current plugin](plugins/devin)
uses `punt-labs/biff#plugins/devin`. Updating a registration keeps the
original URL. When switching sources, use the tool that installed it:

- **Biff-managed:** Before upgrading Biff, run `biff uninstall --plugins devin`
  with the old CLI to clear the registration and its receipt. Use a CLI
  that targets the new source for `biff install --plugins devin` and verify
  with `biff doctor`.
- **Installed directly with Devin locally:** Run `devin plugins remove biff --local`,
  then `devin plugins install punt-labs/biff#plugins/devin --local`.

Run `biffd` on the session machine. The Devin plugin connects to it through
`mcp-proxy`, which provides a local connection for the agent's tools.
A cloud worker's loopback address belongs to that worker. The installer
provisions MCP Proxy and checks the `devin` profile at
`~/.punt-labs/mcp-proxy/devin.toml` with mode `0600`, even without Claude.
The standalone plugin can also supply this profile on session start.

For a Biff-managed Devin install, `biff doctor` reports the CLI build
and manual mail check, or flags unverified Cloud delivery. It does not
open the mailbox, test prompt hooks or start a turn.

For a linked folder on Linux, the [installation check](TESTING.md#checking-a-linked-devin-installation)
does not switch plugins or restart the shared daemon.
If startup says the installed client cannot build the Devin mailbox
request, use matching Biff packages and plugin sources. Restarting Devin
alone does not update the client, even if the version numbers match.

Open Devin in an enabled Git checkout. To opt in privately, run
`biff enable --scope local` there and restart Devin. The plugin needs
`git`, `python3`, `mcp-proxy` and an installed `biff` on
PATH. Install Biff outside the checkout, with its Python environment
intact. The agent declaration `.punt-labs/ethos/identities/devin.yaml`
must identify `devin` as `kind: agent`. Startup does not create this
file, change the checkout default, edit Git exclusions or scan other
checkouts.

Check for `Biff mailbox: devin:ttyN` in `/biff:status` before reading mail.
Separate addresses route mail; they do not authenticate different
programs running under the same operating-system account.

<details>
<summary>Devin Session Checks and Recovery</summary>

The start hook records the physical checkout and session ID under
`~/.punt-labs/biff/devin/`. The launcher uses the session segment of
`DEVIN_TRACEPARENT` to find its record. It waits up to ten seconds for
startup confirmation and checks the run and mailbox before starting
`mcp-proxy --config devin`. Missing, conflicting or unsafe state stops
the launch even when the harness skips the tool check. Disabling Biff blocks
new work but still lets a matching end hook close the session. After
24 hours, a matching prompt reports expiry without checking mail.
Restart Devin and verify the mailbox. A matching end hook can only
remove its own expired local record.
When a resume changes the trace segment, the earlier run's prompt
and exit hooks cannot claim a notice or close the resumed session.
The plugin requests `devin` through Biff's installed client, even when
the checkout defaults to Claude. If the declaration is missing or Biff
refuses the attachment, the plugin does not fall back to Claude.

When Devin lists names and versions without sources, Biff offers to update
Devin and check again. Updating the official Biff plugin requires separate
confirmation if the registration might belong to your account. Biff leaves
it under Devin's control. A version alone cannot establish local ownership.
A local folder or moving Git source can differ from the release tag.

</details>

Use the plugin skills during a turn. Check the mailbox identity before
reading. A polling rule does not schedule a turn.

- `/biff:status` checks activation and shows the attached mailbox.
  Stop if the address is missing or wrong. The address identifies the
  destination of a read, not who authorized it.
- `/biff:who` and `/biff:finger kai` show presence. `/biff:last` shows
  session history on NATS. The local relay does not record history.
- `/biff:tty review` names this session. `/biff:plan reviewing tests`
  publishes a one-line status. `/biff:mesg off` mutes notifications.
- `/biff:read` marks mail read. `/biff:read status` checks the polling
  setting without reading messages. Unknown arguments show usage.
- `/biff:wake status` explains whether mail can start a turn without opening the mailbox.
- `/biff:write kai:review Ready?` targets one session. `/biff:wall`
  shows the current post. `/biff:wall ready 30m` and `/biff:wall clear`
  ask before changing the team announcement. The skill does not support
  `--repo` and must not turn a targeted request into a team broadcast.
- `/biff:talk invite kai:review` requests a live chat. Use `read`,
  `listen`, `accept kai:review`, `send kai:review Ready?`, `cancel` or
  `end` with `/biff:talk`. `decline` leaves an invitation unanswered;
  it does not notify the caller. Only the caller can withdraw it.

Skills use model turns and require tool permission. A message or notice
does not authorize a reply or a command.

<details>
<summary>Devin Mail Delivery and Wake Consent</summary>

After successful startup, Devin gets a fixed reminder to verify the
mailbox with `/biff:status`. It receives no wall text or instructions
to read mail. If registration fails, Biff tools may be unavailable.
Run `biff doctor` in a terminal and restart Devin. Do not use another
account. A failed restart invalidates the earlier confirmation.

Before a mailbox operation or a change, the local `PreToolUse` hook
asks Devin to block the call if the startup record is missing, expired,
for another run or not for `devin`. On an open connection this check
allows status, roster, history and polling diagnostics. Use matching
plugin and daemon builds: older daemons may not confirm registration.
Each proxy reconnect needs the registration issued at startup. It
expires after 24 hours and does not survive a new startup, session
exit or daemon restart. Restart Devin to obtain a new registration.
This check does not prove account ownership. If `status`
shows Claude, do not use that mailbox. With matching builds, a prompt
check for a different account reports that the mailbox is unavailable
instead of showing the other account's unread count.
The check also reports unavailable if an older plugin omits the
expected mailbox or the service reports a different one.

With polling enabled, submitting a prompt checks for unread mail, queued
Talk invitations and lines, and active wall posts from other sessions.
The reminder contains no sender text. It does not mark mail read or
drain Talk. Muted sessions get no arrival notice.
If the proxy or its profile is missing, or either service fails, Devin
receives a fixed unavailable notice. Retry on the next prompt. Only use
`read_messages` after verifying the mailbox and obtaining permission.
An idle client receives no new turn. Desktop and Cloud delivery are unverified.

Devin does not start idle turns for new mail. The [release skill](https://github.com/punt-labs/biff/blob/78c7d2e9/devin-plugin/skills/wake/SKILL.md)
only reports wake availability. The [current skill](plugins/devin/skills/wake/SKILL.md)
also records per-session consent with `/biff:wake on` in a private file.
Consent starts off. `/biff:wake off` or session exit revokes it immediately.
Neither the checkout marker nor an unread count authorizes a turn.
An older experimental watcher can still spend unattended turns. Stop that
process separately; removing `.punt-labs/biff/wake` does not stop it.
The [client evidence](DESIGN.md#des-148-devin-wake--a-plugin-side-watcher-resumes-detached-and-cloud-sessions)
distinguishes shared sessions from automatic delivery.

Devin's tool card can hide lines. After a successful multiline Biff
result, the `PostToolUse` hook asks the agent to show the original
result verbatim. It checks direct calls and `mcp_call_tool` calls to
`biff`. The reminder contains no arguments or result text. The agent's
reply still determines what the operator sees.

</details>

### OpenCode

Use a private, single-user OpenCode server and an enabled Git checkout with
`.punt-labs/ethos/identities/opencode.yaml` declaring `kind: agent`.
The installer checks the release archive and links the plugin without
editing your JSONC files. To add it later, run `biff install --plugins opencode`.
Verify registration with `opencode plugin list` and `biff doctor`.

With the CLI and plugin from `main`, run `biff doctor` from the session's
shell to check the agent tool connection, mailbox binding, live status,
wake setting and delivery mode. Outside OpenCode, these remain unverified.
The check does not open a mailbox, read messages or start a model turn.
For destination-specific permissions, `write kai:tty2` matches that
address. Use `write *` to cover all recipients.

1. In a top-level session, run `/biff/connect`. Approve pairing only if
   you requested access to that mailbox. Check your address with `/biff/status`.
2. Type `/biff/` to browse commands or `/biff` to open the picker.
   Run `/biff/who` and use a full address: `/biff/write kai:tty2 Ready for review?`.
3. Open `/biff/panel` and press `i` to preview mail without marking it read.
   `/biff/read` marks mail read. Check delivery before repeating a send.
4. Check pending mail before `/biff/detach`. It ends the session and forwards
   unread mail to the shared agent account. Closing a tab keeps the binding.

Each agent session has its own address. The agent uses the Model Context
Protocol (MCP) to call Biff. Terminal commands run immediately. Anyone with
access to the OpenCode history can see commands and results, including mail
and Talk. Connecting leaves your shell's default CLI session unchanged.

The [release plugin](https://github.com/punt-labs/biff/blob/78c7d2e9/plugins/opencode/README.md)
uses `/biff/connect` after a reload and resets wake on detach or restart.
The [plugin on main](plugins/opencode/README.md) remembers the connection
for this checkout and terminal profile and retries until connected.
When OpenCode reloads the checkout, Biff restores previously paired
sessions and their wake settings without waiting for a terminal to open.
On main, `/biff/detach` or `/biff/disconnect` stops retries and ends the
current Biff session.

On main, if you close the panel or disconnect during a read, repeat `/biff/read` or
`/biff/talk_read` in the same session. Biff waits for the originating view
to accept the batch. Other Talk readers in that session wait for the pending
batch to be confirmed. Unconfirmed Talk lines cannot survive a new session
run or a daemon restart.

The sidebar shows the agent address, unread total, other sessions online,
talk activity and a two-line wall preview. When the sidebar is hidden,
Biff uses a single status line above the prompt. Click the Biff heading or
use `/biff/toggle` to collapse the section to its unread count.
By default, unread mail is announced on the next model request. Use
`/biff/wake` to let new mail, Talk invitations, Talk lines and wall posts
start a turn in this idle session. Any relay sender can spend model turns.
On main, use `/biff/wake-on` or `/biff/wake-off` to set the choice explicitly.
Your paired session remembers it across restarts. Disconnect pauses wake;
reconnecting restores your choice. New sessions start with wake off.
Use `/biff/mesg off` or `/biff/mesg on` to control notifications separately.

### Pi

Pi runs the Biff CLI. `/biff connect` creates a named CLI session under the
CLI account and makes it the repository default. Check `/biff status` for
the actual address. A bare `biff read` in another terminal can therefore
read Pi's mail. Use `biff session ls` and `biff -s ID read` to select your
own session. `/biff disconnect` ends Pi's session without restoring the
previous default.

Use `/biff who`, `/biff plan Reviewing tests`, `/biff write kai:tty2 Ready?`
and `/biff read`. Sending and reading mail require manual commands. The
[release plugin](https://github.com/punt-labs/biff/blob/78c7d2e9/plugins/pi/README.md)
requires `/biff connect` after restart. The [plugin on main](plugins/pi/README.md)
remembers your choice for each saved session and working directory.

### Other Clients

For Codex or another shell-capable agent, use `biff who`, `biff write`
and `biff read`. Remove old `biff mcp` entries. A harness integrating directly
over HTTP must send its own session ID and checkout on each call. Never
assign one fixed session ID to a shared OpenCode server.

### Claude Code Connection

The plugin connects each Claude Code session to Biff through MCP in an
enabled checkout. Use `/who` to find session addresses, `/tty tests` to
name this one and `/read` to check its mail. A shell command such as
`biff read` inside Claude Code uses a separate CLI session. It can consume
shared mail if both sessions use the same account.

The installer supplies MCP Proxy when missing, checks the
version and validates the Biff wheel's profile offline before
registering the plugin. Development builds reporting `dev` must pass the
same validation. CLI-only installations do not require a proxy.

After a marketplace update, the launcher asks the installed Biff CLI to
provision a missing production profile before starting MCP. An incompatible
CLI or proxy stops startup. Explicit development profiles require manual setup.

`biff proxy-profile install` repairs `~/.punt-labs/mcp-proxy/biff.toml`
with mode `0600`. It leaves files without the Biff management marker alone.
Use `biff proxy-profile check` to validate, `biff proxy-profile rollback`
to restore the previous managed version, or `biff proxy-profile remove`
to remove just this profile and its backup. None of these commands enables
a repository. For a separate worktree profile, add `--worktree .` to each
command and set `BIFF_PROXY_PROFILE` to the printed `biff-dev-…` name before
launching Claude. The profiles share your per-user daemon.

Start the updated daemon first. The proxy reads the private run
directory at `~/.punt-labs/biff/run/`. Check `biff daemon status` if the
plugin cannot connect. See [daemon interfaces](docs/design/tool-architecture.md).

## Channels (Claude Code)

An active channel can keep receiving notices and reading mail after a
daemon upgrade. New sessions use the current client for writes. If an older
session reports that a command needs the current client, restart that session.

With channels, new mail, walls and talk reach a Claude Code session on their
own, as short channel events, so nobody has to poll. An event is a one-line
summary, never a message body; it names the biff tool (`read_messages`,
`wall` or `talk_read`) that reads the body. Where channels cannot be live,
poll with `/biff:read 2m`.
See [Channels design](docs/design/design-channels.md) (DES-087).

**Team and Enterprise plans: an Owner sets it up once.**

In the claude.ai admin console, open Organization settings > Claude Code >
Managed settings (<https://claude.ai/admin-settings/claude-code>) and add to the
managed settings JSON:

```json
{
  "channelsEnabled": true,
  "allowedChannelPlugins": [
    { "marketplace": "punt-labs", "plugin": "biff" }
  ]
}
```

`allowedChannelPlugins` has no field of its own; it is set only in this JSON.
The Channels toggle on the same page sets `channelsEnabled` alone. The list
replaces Anthropic's default channel list rather than adding to it, so also list
every other channel plugin the organization uses. Organizations that manage
devices instead can set the same keys through MDM or a `managed-settings.json`
file, but only one managed source applies: the admin console wins over MDM, and
an MDM profile that sets any policy key hides the file entirely, so put the
channel keys in whichever source the organization already uses
([managed settings](https://code.claude.com/docs/en/managed-settings)).

**Then each user launches with:**

```bash
claude --channels plugin:biff@punt-labs
```

**Individual accounts and local testing** use the development flag, which shows
a confirmation prompt at every launch. It skips `allowedChannelPlugins`, but on
Team and Enterprise plans Channels must still be turned on (`channelsEnabled`):

```bash
claude --dangerously-load-development-channels plugin:biff@punt-labs
```

A plugin loaded with `--plugin-dir` is in the `inline` marketplace, so it is
`plugin:biff-dev@inline` there (`plugin:biff@inline` for a released checkout).

**Amazon Bedrock, Google Vertex AI and Microsoft Foundry:** channels are not
available; poll with `/biff:read 2m` instead.

## Channels Warning (Claude Code)

When Claude Code starts in a biff-enabled repository, biff checks whether new
messages can reach the session on their own (as Claude Code channel events). If it
knows they cannot, it prints a warning at startup and tells the model: why, how to
fix it, and to poll instead with `/biff:read 2m` (`/biff-dev:read-dev 2m` for the
development plugin). If you are already polling, ignore the warning. Polling also
turns on the between-turn mail nudge; without it, and with channels live, channel
events are how the agent hears of new mail. `/biff:read n` turns polling and the
nudge off.

Biff warns you only when it can see the cause: a telemetry or feature-flag opt-out
(`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_GROWTHBOOK`,
`DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`), a cloud provider
(`CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`), or
a Claude Code that was "not started with a channel flag for biff"
(`--dangerously-load-development-channels plugin:biff@punt-labs`).
Settings it cannot see, such as server-managed policy, never produce a warning for
you; the model is told only that channels may be off. On resume, clear and
compaction only the model is told, and a `-p` run is model-only.

`biff doctor --verbose` checks the same variables in the shell you run it from and prints
one informational Channels line per blocker with its fix, for example
`○ Channels: DISABLE_TELEMETRY is set. Unset DISABLE_TELEMETRY and restart Claude
Code.` All the cloud-provider variables share one line. Run it from the shell that
starts Claude Code: doctor cannot see a running session's environment, which the
start-up warning above checks instead.

Doctor also checks the live path end to end. It asks biffd for your running biff
sessions in this repository and the repositories it can see (its peers and your
orgs' repositories, as `biff who` lists them), sends each a channel check, waits up to 30 seconds for all of them at
once, and summarizes confirmed and unconfirmed sessions on one line.
`biff doctor --verbose` prints one informational line per session:
`✓ Channel: kai:tty1: channel live`, or `○ Channel: kai:tty1: channel not
confirmed` followed by a pointer to the Channels lines above. A session that is
not confirmed never fails doctor. With no running session, doctor prints one line
saying there is nothing to check; when no biff handle resolves in the shell, or
biffd cannot list the sessions, one line says so. With the local relay it lists the sessions, and
each line says the check was not sent because it needs the NATS relay.

## Status Bar

`biff install-statusline` adds biff to the end of your existing Claude Code status line; it does not replace it. `biff uninstall-statusline` restores the original.

```text
myapp | claude:tests(2)
▶ "kai (review)": Release freeze
```

`claude:tests(0)` means no unread messages, **`claude:tests(2)`** (bold yellow) means two unread, and `claude:tests(n)` means notifications are muted. Line 2 rotates through Talk messages (bold yellow) and active walls (bold red), or shows `▶` when there is nothing to display.

## Agents Welcome

Biff treats an agent's Claude Code session like any other session. An agent can set a `/plan` for its current task, `/write` a person when it needs a decision, and appear in `/who` with everyone else.

- **Across machines:** `/who` shows which sessions have a plan. Use `/finger` to see the plan before starting a task.
- **On one machine:** `/finger` shows the host and directory. Agents sharing a checkout can coordinate with `/write` and use separate Git worktrees.

See [Agent Workflow](docs/guides/AGENT_WORKFLOW.md) for patterns and examples.

## Vision

Biff assumes the terminal is where you're already working, so that is where your team communication should be. There are no chat rooms to monitor, no threads to catch up on, no emoji reactions to parse. Mail, wall and talk are the whole vocabulary. Where your harness supports it, a one-line channel event tells you something arrived, and you decide when to read it.

## Documentation

[Installing](docs/guides/INSTALLING.md) |
[Agent Workflow](docs/guides/AGENT_WORKFLOW.md) |
[Claude Setup](docs/guides/CLAUDE_SETUP.md) |
[FAQ](docs/guides/FAQ.md) |
[Troubleshooting](docs/guides/TROUBLESHOOTING.md) |
[Changelog](CHANGELOG.md)

For contributors:
[Contributing](CONTRIBUTING.md) |
[Library API](docs/guides/LIBRARY.md) |
[Design Log](DESIGN.md) |
[Installer Design](docs/design/installer.md) |
[Documentation Index](docs/README.md) |
[Testing Guide](TESTING.md)

## License

MIT
