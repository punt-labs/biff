# Installing Biff

## Requirements

- **macOS or Linux** (Windows is not supported)
- A shell, `curl` and access to GitHub and PyPI
- Optional: Claude Code, Devin, Pi or OpenCode on PATH for the selected integrations
- Optional: an authenticated GitHub CLI for GitHub identity. The human CLI
  can also use your operating system username.

## One-Line Install

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/febea621/install.sh | sh
```

The commit hash pins the installer to an auditable snapshot. It is updated on each release.

The installer supplies [uv](https://docs.astral.sh/uv/) and a compatible
Python when needed, installs Biff and its daemon, and checks all four hosts.
It updates an older Biff plugin and an older `mcp-proxy` without asking, and
prints each change. Preview them with `--dry-run`. Biff runs its health checks
before reporting which integrations it verified.

New sessions load the installed plugins. Running shells retain their original
PATH. If a user-local tool directory is missing from PATH, the installer adds
it to supported shell startup files. Repository access stays under your control.

### Verify before running

```bash
curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/febea621/install.sh -o install.sh
shasum -a 256 install.sh
cat install.sh
sh install.sh
```

## Manual Install

If you already have `uv`:

```bash
uv tool install punt-biff
biff install
biff doctor
```

Or with pip:

```bash
pip install punt-biff
biff install
biff doctor
```

Or with Homebrew (macOS/Linux):

```bash
brew tap punt-labs/tap
brew install punt-labs/tap/biff
biff install
biff doctor
```

## What `biff install` Does

The CLI wheel includes the Pi extension. The OpenCode release archive
includes its dependencies. The CLI checks the archive against its packaged
SHA256 before installation. For development packages, follow the
[harness catalog](../../plugins/README.md).

```sh
biff install --dry-run
biff install --plugins none --non-interactive
biff install --plugins opencode
BIFF_PLUGINS=claude,devin biff install --dry-run
biff uninstall --plugins pi,opencode
```

1. Biff verifies host identities, versions and native inventories. With no
   list it checks every supported host on each run. The explicit
   flag overrides `BIFF_PLUGINS`. `--no-plugin` and the bootstrap's
   `BIFF_NO_PLUGIN=1` remain transition aliases for `--plugins none`.
2. The installer previews the selection. The shell bootstrap's `--dry-run`
   shows the package plan and calls a compatible installed CLI, when available,
   to check host eligibility.
   No command grants trust or enables a checkout during installation.
3. Claude and Devin use MCP Proxy 0.7.0 or newer. The installer provisions a
   missing proxy via Homebrew or a checksum-verified download on Intel and Arm
   Macs and Linux machines. It verifies separate `biff` and `devin` profiles
   and checks two concurrent callers per integration. Pi and OpenCode use
   native packages and do not need the proxy.
4. Biff verifies the selected integrations and runs doctor. A selection limits
   only the current command. A later plain install can reinstall a removed
   integration. Set `BIFF_PLUGINS` in your shell for a lasting choice.
   Omitting a host leaves existing integrations installed. `biff doctor`
   still checks managed installations and requires an exact CLI/daemon version.

Biff updates an older official Devin plugin, which may be registered to your
personal Devin account. It never signs in to Devin or updates the Devin
application. If either is needed, it skips Devin and names the command to run:
`devin auth login` or `devin update`. A verified official plugin can use the
local profile without giving Biff permission to remove the registration.

No option declines updates for a selected host. Leave the host out with
`--plugins`. An integration that cannot be used is skipped, and the installer
continues with the others. `--non-interactive` only disables Git prompts. An
explicitly requested host that cannot be installed makes the command fail. Local
checkouts, managed registrations and disabled integrations stay under their
original manager's control.
Check the verified integrations with `biff doctor`. For the full diagnostic
report, including individual channel results, use `biff doctor --verbose`.

Doctor checks each recorded host independently. A failed required check
sets a nonzero exit status after the remaining checks finish. If a receipt
differs from the current package, preview the selected host's repair with
`biff install --plugins pi --dry-run` (replace `pi` with the reported host).
Check the source and version before applying the change. Keep manually
installed packages under their original manager.

In an OpenCode session, doctor reports the MCP connection separately from
the mailbox binding, snapshot freshness, wake setting and delivery mode.
These session checks are informational. An inactive binding can mean you
disconnected deliberately. Run `/biff/connect` only if you want to connect.
For an unverified probe, check `/biff/status`, checkout activation and
permission for `snapshot` and `status`.

Remove disabled Devin registrations through Devin itself. Biff refuses to
remove them because a rollback could reactivate the plugin.

Re-run the same selection to repair an installation. A failed native step
or final verification triggers rollback of the changes recorded in that run.
After an interruption, run `biff install --recover` to restore the managed
proxy profile, its backup and saved exclusions. Install and uninstall also
attempt recovery automatically. If Biff detects a concurrent edit, compare
the named file against your intended configuration before retrying. Keep
`~/.punt-labs/biff/install-recovery.json` until recovery succeeds.

Recovery does not reverse native package or service changes after a crash.
Inspect the host inventory
and `~/.punt-labs/biff/plugins/` before retrying. If a host is missing,
restore it before retrying removal. Changes to the native configuration
directory require restoring the original path. A Claude version change
without a recoverable previous package requires a manual marketplace upgrade.

The status bar is opt-in: run `biff install-statusline` to wrap your existing
status line (`biff uninstall-statusline` restores it). Neither `biff install`
nor the SessionStart hook touches it, and SessionStart grants no permissions --
`biff enable` grants permissions in `.claude/settings.local.json`; project scope
uses `.claude/settings.json`.

Each host manages its own files. Claude Code starts the MCP server when it loads the plugin.

## Enabling Biff in a Repo

Biff is dormant in repos without an active marker. To enable it just in your
checkout:

```text
> /biff enable
```

Or from the CLI:

```bash
biff enable
```

Local scope writes ignored checkout files only and installs no CI workflow or
Git hooks. To enable Biff for everyone who clones the repository, use
`biff enable --scope project` or `/biff enable project` and commit the resulting
changes. Bare enable and disable affect only this checkout. Use `biff status` or `biff doctor` to see which marker is in effect.

The per-clone git hooks (deployed by `biff enable --scope project`) live in `.git/hooks/`, are never committed, and each clone deploys its own. They are resolved worktree/`core.hooksPath`-aware:

- **post-commit** --- updates your plan with the latest commit message
- **pre-push** --- suggests a `/wall` announcement when pushing to main

All hooks coexist with existing git hooks, use the effective checkout marker,
and are silent when biff is off.

## Team Configuration

Commit `.punt-labs/biff/config.yaml` in your repo root:

```yaml
team:
  members: ["kai", "eric", "priya"]

relay:
  type: nats
  url: "tls://your-nats-server:4222"
```

The `members` list controls who appears in `/who`. The `relay` section chooses how sessions find each other; leave it out to stay on the local relay.

## Relay Configuration

With no `relay` section, biff uses the **local relay**: sessions on this machine find each other and exchange messages through files in the repo's private zone, `.punt-labs/local/biff/relay/` in the main checkout. It needs no network, no server and no credentials. The directory and its files are private to you (directories `0700`, files `0600`), and biff ignores `.punt-labs/local/biff/` in git so relay state never enters shared history. `biff doctor` and `biff status` print the directory.

A linked worktree resolves to its main checkout, so every worktree of one checkout shares one relay. Separate clones each have their own relay, even when they share a directory name; sessions in two clones of one repo reach each other only through a NATS relay.

To reset a repo's local relay, delete `.punt-labs/local/biff/relay/` in its main checkout. The relay is real time on the machine only; it never leaves it.

Choose another relay with `relay.type` in `config.yaml` (shared) or `config.local.yaml` (yours). These are advanced setups, for sessions that must see each other across machines.

| `relay.type` | Relay | Needs |
|--------------|-------|-------|
| `local` (the default) | Files on this machine | Nothing |
| `demo` | The shared public NATS relay on Synadia Cloud, with credentials bundled in the package | Network access; it is shared with every other demo user |
| `nats` | A NATS server you run: the [self-hosted Docker relay](self-hosted-relay.md) or any other | `relay.url`, and usually credentials |

```yaml
relay:
  type: demo
```

To use your own NATS server, set the type and URL in the committed `config.yaml`:

```yaml
relay:
  type: nats
  url: "tls://your-nats-server:4222"
```

A `relay` section with only `url` still means `type: nats`. A bare `url: ""` means the local relay.

**Which file decides.** The relay is chosen per file, not key by key: the highest-precedence file that sets `type` or `url` (`config.local.yaml` over `config.yaml`) decides which relay it is. So a personal `url: nats://mine` (no `type`) beats a committed `type: demo`, a personal `url: ""` gives the local relay whatever is committed, and a personal `type: local` beats a committed `url`. Credentials (`token`, `nkeys_seed`, `user_credentials`, `auth`) and `tls_handshake_first` come from the file that chose the relay or one above it, so a personal token applies to a committed relay but a committed token never follows you to a personal relay.

**Errors.** Biff stops with a message naming the file and the problem, and never falls back silently, when: `relay` is not a mapping; `url` is not a string; the section has an unknown key (allowed: `type`, `url`, `auth`, `token`, `nkeys_seed`, `user_credentials`, `tls_handshake_first`, `allow_env_override`); `tls_handshake_first` or `allow_env_override` is not `true` or `false`; the top level has `relays:`; `type: nats` has no `url`; the type is unknown; `type: local` or `type: demo` is combined, in one file, with `url` or any credential (`type: demo` also with `tls_handshake_first`, since your own credentials must never go to the public demo relay); or credentials are set with no relay chosen. `config.local.yaml` that is malformed YAML is ignored, as it always was.

**Upgrading from a version that defaulted to the demo relay.** A repo that set no relay used to connect to the demo relay. It now uses the local relay, and its sessions no longer see sessions on other machines. To keep the demo relay, add this to `.punt-labs/biff/config.yaml` (or to `config.local.yaml` for yourself only; a personal `url` or `type` there beats the committed one):

```yaml
relay:
  type: demo
```

Repos that already set `relay.url` are unchanged.

Authentication goes in the gitignored `.punt-labs/biff/config.local.yaml` instead — never in the committed file (pick at most one):

```yaml
relay:
  auth:
    token: "s3cret"                          # shared secret
    # nkeys_seed: "/path/to/user.nk"          # NKey seed file
    # credentials: "/path/to/user.creds"      # JWT + NKey creds (Synadia Cloud)
```

Any token length works, and the `"s3cret"` above is only an example. Use at least 8 characters for a real relay. For a token set in the `BIFF_RELAY_TOKEN` environment variable, biff masks a longer token wherever an error message would show it and warns once at startup about a shorter one, naming the setting. A token written in `config.local.yaml` gets neither the masking nor the warning.

Use `nats://` for unencrypted local connections, `tls://` for encrypted remote connections.

If your relay sits behind a TLS-terminating load balancer or proxy (rather than a `nats-server` doing its own native TLS), also set `relay.tls_handshake_first: true` in `config.yaml` — without it, connections hang indefinitely. See [self-hosted-relay.md](self-hosted-relay.md#tls-behind-a-load-balancer) for why.

### Environment-variable relay overrides (CI, containers, systemd)

For headless invocations — a CI runner, a container, a systemd unit — where committing `config.yaml`/`config.local.yaml` isn't practical, five environment variables override the relay config for that process only:

| Variable | Maps to | Notes |
|---|---|---|
| `BIFF_RELAY_URL` | `relay.url` | e.g. `tls://relay.example.com:4222`. Never embed `user:pass@` — it is not masked in most CI variable UIs. |
| `BIFF_RELAY_TOKEN` | `relay.auth.token` | mutually exclusive with the next two |
| `BIFF_RELAY_NKEYS_SEED` | `relay.auth.nkeys_seed` | path to a `.nk` file, must exist at run time |
| `BIFF_RELAY_USER_CREDENTIALS` | `relay.auth.user_credentials` | path to a `.creds` file |
| `BIFF_RELAY_TLS_HANDSHAKE_FIRST` | `relay.tls_handshake_first` | `1`/`true`/`yes` → `true`; `0`/`false`/`no` → `false`; unset → unchanged |

Precedence, lowest to highest: `config.yaml` < `config.local.yaml` < `BIFF_RELAY_*` env vars.

**Repo-scoping gate.** Env vars only take effect when the SHARED `config.yaml` has no committed `relay.url` of its own, or that same shared file explicitly opts in:

```yaml
relay:
  url: "tls://your-nats-server:4222"
  allow_env_override: true   # required for BIFF_RELAY_* to override the line above
```

Without `allow_env_override: true`, a committed `relay.url` always wins — an ambient env var (a stray `export`, a misconfigured systemd unit) cannot silently redirect a team's traffic to a different relay. A personal relay entry in the gitignored `config.local.yaml` does **not** close this gate — only a relay committed in the shared `config.yaml` does.

**Auth requires a URL.** Setting one of the three auth vars without a resolved relay URL (from `BIFF_RELAY_URL` or the file layers) fails fast with a clear error, rather than silently ignoring that credential on the local relay.

**Human interactive use:** put `BIFF_RELAY_*` in that repo's `.envrc.local` (gitignored, direnv-scoped — unloaded automatically on `cd` out of the repo), not in a bare shell `export` or a shell profile such as `~/.zshrc`. A bare export is ambient for the rest of that shell session across every repo you `cd` into, which can leak one team's credential to another team's relay. See [relay-env-overrides.md](../design/relay-env-overrides.md) for the full design rationale.

**Through biffd.** biffd, the per-user daemon, resolves every session in its own process, so it serves the `BIFF_RELAY_*` settings of the environment it was started in. A `biff` command that finds biffd down starts it from its own environment where the host has no service manager (a container), and every process of one container shares that environment. A later command is accepted only if its `BIFF_RELAY_*` equal biffd's: the same variables with the same values, compared by digest and never printed. Any other command, including one that sets none while biffd was seeded, is refused with a message naming the variables biffd was started with and the ones that differ. biffd refuses to start with a credential and no `BIFF_RELAY_URL`, with more than one credential, or with a key or credentials path that is not an absolute path to an existing file, and it sends the credentials only to that URL. `biff daemon status` and `biff doctor` show the variable names and relay host biffd was seeded with, and warn when a restart came up with other relay settings; sessions opened under the old ones are kept dormant until biffd is started with them again. Under a systemd user unit or a macOS LaunchAgent biffd does not inherit a command's environment, so such a command is refused: put the relay in `.punt-labs/biff/config.local.yaml`, or stop the unit and run `biff daemon serve` from an environment that sets it.

## Updating

Run the [one-line installer](#one-line-install) for the current release.
It checks the Claude marketplace source, user scope and enabled state before
updating the plugin. It also updates an older user-owned `~/.local/bin/mcp-proxy`
or a linked Homebrew installation from `punt-labs/tap`. It preserves unknown
executables. Successful updates made through external managers remain in
place if a later Biff installation step fails.

## Uninstalling

```bash
biff uninstall
uv tool uninstall punt-biff
```

This removes the MCP server registration, slash commands, hooks, and status bar integration. Your messages on the relay are ephemeral and expire automatically.

## Verifying Your Installation

Run `biff doctor` at any time to check:

```bash
biff doctor
```

The report covers the daemon, relay and managed harnesses. Use
`biff doctor --verbose` for individual checks, including GitHub CLI access,
user commands, agent guide imports, checkout activation, Git hooks, the CI
workflow and status line where applicable.

The CI runner can inherit `BIFF_RELAY_URL` from a GitHub organization or
repository variable. A local check cannot see the runner's environment.
If CI delivery is unverified, check a **Biff CI Notifications** run for a
failed push. `Wall posted` confirms the post. A skipped job says nothing
about relay availability.
