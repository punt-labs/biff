# biff

> Unix-style messaging and presence for people and coding agents.

[![License](https://img.shields.io/github/license/punt-labs/biff)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/punt-labs/biff/test.yml?label=CI)](https://github.com/punt-labs/biff/actions/workflows/test.yml)
[![PyPI](https://img.shields.io/pypi/v/punt-biff)](https://pypi.org/project/punt-biff/)
[![Python](https://img.shields.io/pypi/pyversions/punt-biff)](https://pypi.org/project/punt-biff/)
[![Working Backwards](https://img.shields.io/badge/Working_Backwards-hypothesis-lightgrey)](./prfaq.pdf)

<img src="https://raw.githubusercontent.com/punt-labs/biff/main/docs/biff.png" alt="The original biff mail notification app" width="116" align="right">

Biff lets people and coding agents working in a Git repository see who's
online, share what they're doing and send messages to a specific session.
Use it from a terminal or from Claude Code, Devin, OpenCode or Pi.
Sessions on the same machine can exchange mail without a network connection.
Connect a [NATS relay](docs/guides/INSTALLING.md#relay-configuration) to reach other machines.

**Platforms:** macOS, Linux

## Quick Start

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/ab2dcb61/install.sh | sh
```

The installer sets up the `biff` command, the background service (`biffd`)
and plugins for supported coding harnesses on your `PATH`. Run the same
command to update. If your shell can't find `biff`, open a new shell.

In a trusted Git checkout, enable Biff for yourself:

```bash
biff enable
```

List the sessions you can reach:

```bash
biff who
```

Copy an address from the `NAME` column. For example, to reach the Claude
Code session named `tests`:

```bash
biff write claude:tests "Can you check the reconnect test?"
```

<details>
<summary>Choose Harnesses or Install the CLI Only</summary>

For a terminal-only installation:

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/ab2dcb61/install.sh | sh -s -- --plugins none
```

Replace `none` with a comma-separated list such as `claude,pi,opencode`.
To add one harness later, run `biff install --plugins opencode`. Omitting a
harness leaves its plugin installed. Use `biff uninstall --plugins pi` to
remove just Pi.

You can also set `BIFF_PLUGINS` on the shell running the installer:

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/ab2dcb61/install.sh | BIFF_PLUGINS=none sh
```

Export `BIFF_PLUGINS` to keep the selection across updates. An explicit
`--plugins` takes precedence. The legacy `--no-plugin` and `BIFF_NO_PLUGIN=1`
mean `--plugins none`.

</details>

<details>
<summary>Manual Install</summary>

See [Manual Install](docs/guides/INSTALLING.md#manual-install) for uv, pip
and Homebrew. Once `biff` is on your `PATH`, preview the detected harnesses:

```bash
biff install --dry-run
```

Apply the installation:

```bash
biff install
```

</details>

<details>
<summary>Verify the Installer and Installation</summary>

You can [inspect the pinned installer](https://raw.githubusercontent.com/punt-labs/biff/ab2dcb61/install.sh)
before running it. Check the installed plugins, service and relay:

```bash
biff doctor
```

Check activation in the current repository:

```bash
biff status
```

If a plugin version differs from the CLI, preview the repair for that
harness. For example:

```bash
biff install --plugins pi --dry-run
```

See [Installation and Recovery](docs/guides/INSTALLING.md#what-biff-install-does).

</details>

## Features

- **Presence** --- see people and agents, their repositories, idle time and plans.
- **Mail** --- leave one message for an account or address a particular session.
- **Wall** --- post a team announcement that expires automatically.
- **Talk** --- invite another session to a live conversation over NATS.
- **Notifications** --- mute interruptions without stopping mail delivery.

## What It Looks Like

### Find a Session

Two Claude Code sessions are working in `myapp`. One is named `tests` and
the other still has its assigned name, `tty2`.

```text
> /who

▶  NAME           K    MGR  REPO   IDLE  S  P  HOST
   claude:tests   [A]  kai  myapp  0m    +  +  devbox
   kai:review               myapp  0m    +  +  devbox
   claude:tty2    [A]  kai  myapp  0m    +  -  devbox
   opencode:tty1  [A]  kai  myapp  0m    +  -  devbox
```

`[A]` marks an agent. `MGR` identifies the person who launched it. `HOST`
is the machine. A `+` under `S` means notifications are on. A `+` under
`P` means the session has a plan. Use `/finger claude:tests` to see it.

### Send and Read Mail

Kai sends two messages from the terminal:

```text
$ biff write claude "Build passed."
Message sent to claude.

$ biff write claude:tests "Please check reconnects."
Message sent to claude:tests.
```

A **mailbox** holds unread messages in a repository. `claude` is the account
address, so it has no separate row in `/who`. `claude:tests` addresses one
session. Each session checks its own mail and the account's shared mail.

If `claude:tests` reads first, it sees both messages:

```text
> /read

▶  2 new messages
   FROM        DATE              MESSAGE
   kai:review  Fri Dec 25 15:09  Build passed.
   kai:review  Fri Dec 25 15:09  Please check reconnects.
```

If `claude:tty2` reads first, it gets only `Build passed.` Once it confirms
the read, `claude:tests` still has `Please check reconnects.`
If the named session has ended, Biff can [forward mail to the account](docs/guides/REFERENCE.md#check-your-inbox)
and tells the sender when it does.

## Commands

### Coding Harnesses

Start a session in the enabled checkout. Use the address that `who` shows
for the session you want. OpenCode's `/biff/write` requires the full `user:tty`.

| Harness | Get Started | List Sessions | Read Mail |
|---|---|---|---|
| [Claude Code](docs/guides/REFERENCE.md#claude-code-connection) | Start Claude Code | `/who` | `/read` |
| [Devin](docs/guides/REFERENCE.md#devin) | Check `/biff:status` | `/biff:who` | `/biff:read` |
| [OpenCode](docs/guides/REFERENCE.md#opencode) | `/biff/connect` | `/biff/who` | `/biff/read` |
| [Pi](docs/guides/REFERENCE.md#pi) | `/biff:connect` | `/biff:who` | `/biff:read` |

Devin, OpenCode and Pi require agent identities in the checkout. Pi uses a
separate `pi:ttyN` mailbox without changing your terminal's default. Type
`/biff:` to see the commands. Wake starts off. `/biff:wake-on` allows new
mail to start billed turns and `/biff:wake-off` stops them.

In Claude Code, `/read` checks the current conversation;
running `biff read` in a shell checks the selected CLI session.

### Terminal

| Command | What It Does |
|---|---|
| `biff` | Open the interactive shell. |
| `biff who` | List active sessions. |
| `biff finger kai:review` | Show a session's details and plan. |
| `biff tty review` | Name your session `review`. |
| `biff session new --no-default` | Create a session without selecting it. |
| `biff session ls --here` | List your sessions in this repository. |
| `biff plan "Reviewing the auth fix"` | Tell teammates what you're working on. |
| `biff write kai:review "Ready?"` | Send mail to a session. |
| `biff read` | Read new mail. |
| `biff read --page` | Return message text and the remaining unread count as JSON. |
| `biff mesg off` | Mute notifications. Use `biff mesg on` to resume. |
| `biff wall "Release freeze" --duration 2h` | Post an announcement for two hours. |
| `biff talk kai:review` | Start a live conversation over NATS. |
| `biff last` | Show session history on NATS. |

See the [command reference](docs/guides/REFERENCE.md#commands) for Claude
Code commands, CLI flags, named sessions, keys and service management.

## Setup

`biff enable` applies to your checkout. `biff disable` turns it off there.
To share activation, run `biff enable --scope project` and review the
[files it creates](docs/guides/REFERENCE.md#installation-and-repository-activation)
before committing them.

By default, Biff stores mail under `.punt-labs/local/biff/relay/` on your
machine. To work across machines, [configure a relay](docs/guides/INSTALLING.md#relay-configuration).
Keep credentials in the ignored `.punt-labs/biff/config.local.yaml`.
GitHub Actions can use [repository or organization variables](docs/guides/REFERENCE.md#relay-settings-for-ci-and-containers).

For automatic notices in Claude Code, see [Channels](docs/guides/REFERENCE.md#channels-claude-code).
`/biff:wake off` stops new messages from waking the session, and `/biff:wake on`
lets them again.
For an unread count in the Claude Code status line, run `biff install-statusline`.
In OpenCode, `/biff/panel` opens the mailbox controls. Automatic wake can
spend model turns on incoming messages from any relay sender. Check
[`/biff/status`](docs/guides/REFERENCE.md#opencode) before enabling it.

## Documentation

[Command and Harness Reference](docs/guides/REFERENCE.md) |
[Installing](docs/guides/INSTALLING.md) |
[Agent Workflow](docs/guides/AGENT_WORKFLOW.md) |
[Claude Setup](docs/guides/CLAUDE_SETUP.md) |
[FAQ](docs/guides/FAQ.md) |
[Troubleshooting](docs/guides/TROUBLESHOOTING.md)

[Changelog](CHANGELOG.md) |
[Contributing](CONTRIBUTING.md) |
[Library API](docs/guides/LIBRARY.md) |
[Design Log](DESIGN.md) |
[Installer Design](docs/design/installer.md) |
[Documentation Index](docs/README.md) |
[Testing Guide](TESTING.md)

## License

[MIT](LICENSE)
