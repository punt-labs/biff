# The layout split: where each module goes and what stands in the way

`docs/design/module-split.csv` assigns every module of the `biff` namespace to a distribution and a subpackage (PL-2066, step 1). This page says how the assignment was made, what it shows, and which imports and modules must change before the code can move. The target layout is in [tool-architecture.md](tool-architecture.md); `tests/test_module_split.py` keeps the list equal to the source tree. All eight distributions have moved. Besides the ones described below: the harness contract (`punt-biff-harness`, 8 modules), the Claude Code harness (`punt-biff-claude-code`, 39 modules) and the command line (`punt-biff-cli`, 57 modules, with the entry module `biff.__main__` staying in the root `punt-biff` distribution) and the test helpers (`punt-biff-testing`, 4 modules). The root package holds only `biff.__main__`. The wire distribution's 82 modules are in `packages/punt-biff-wire/src/biff/wire/`: the domain-ring modules, the `supervision` subpackage, and the adapters, ports and signing modules the other distributions share (`_entry`, `_stdlib`, `atomic_file`, `git_repo`, `process_run`, `lifecycle`, the `session_*` modules, `nostr_attest`, `nostr_crypto`, and the service-manager modules under `supervision`). The client distribution's 31 modules are in `packages/punt-biff-client/src/biff/client/`. The daemon distribution's 169 modules are in `packages/punt-biff-daemon/src/biff/daemon/`, in the subpackages `app`, `domain`, `operations` and `stores`. The MCP distribution's 55 modules are in `packages/punt-biff-mcp/src/biff/mcp/`; `biff.server` is now `biff.mcp`. Two modules, `biff.relay` and `biff.nats_relay`, keep their names inside it: each composes the concern mixins in `biff.daemon.stores` (`local_*` and `nats_*`) into the relay callers import.

## How a module was assigned

- A module in a component other than `core` goes to the distribution of its component: `daemon` to `punt-biff-daemon`, `link` to `punt-biff-client`, `cli` and `setup` to `punt-biff-cli`, `mcp` to `punt-biff-mcp`, `plugins_claude_code` to `punt-biff-claude-code`, `testing` to `punt-biff-testing`. The daemon's ring picks the subpackage: entry `app`, application `operations`, adapters `stores`, domain `domain`.
- A `core` module goes by the programs that import it, directly or through other `core` modules. Only the daemon: `punt-biff-daemon`. The daemon and at least one client: `punt-biff-wire`. Clients only: the one client program that uses it, or `punt-biff-client` when several do.
- A harness is a program Biff plugs into: Claude Code, Devin, pi, opencode. Each harness is one distribution: `punt-biff-claude-code` today, and `punt-biff-devin`, `punt-biff-pi` and `punt-biff-opencode` when their bridges move into this repository. The contract every harness implements (`biff.harness.contract`, the activation journal, the artifacts and deployments ports, the undo for configuration edits in `biff.harness.rollback`, and `incomplete_restores`) is `punt-biff-harness`. A harness distribution depends on `punt-biff-harness`, the client and the wire. No harness distribution imports another harness, and none imports the daemon. Today `punt-biff` depends on every distribution; once a second harness lands, each harness becomes an optional extra and `punt-biff` installs the core only.
- `punt-biff-mcp` is transitional. The plugin move (PL-2069) deletes it. `setup` stays in the command line until enable goes through biffd (PL-2073).
- A row marked `judgement` says why the placement was not the obvious one.

## The assignment

| Distribution | Modules |
|---|---:|
| `punt-biff` | 1 |
| `punt-biff-claude-code` | 39 |
| `punt-biff-cli` | 57 |
| `punt-biff-client` | 31 |
| `punt-biff-daemon` | 169 |
| `punt-biff-harness` | 8 |
| `punt-biff-mcp` | 55 |
| `punt-biff-testing` | 4 |
| `punt-biff-wire` | 82 |

The 28 shared modules that are not pure rules or types (24 adapter modules and 4 application modules among the 79 in `punt-biff-wire`) cannot stay there, because the wire distribution is generated types with no I/O. They are the configuration loader, identity, the run directory, the process runner, the service manager under `supervision` and similar. Each needs one of three outcomes: it moves into the daemon and the clients reach it through biffd, it is split into a type that goes to the wire and an implementation that stays on one side, or it is duplicated until the REST move removes the client's use of it. The list is in `module-split.csv`: the `punt-biff-wire` rows whose ring is not `domain`.

## Imports that cross a boundary

Under the target rules (`punt-biff-wire` imports nothing; the client and the daemon import the wire; the command line, `mcp` and each harness import the client and the wire; no one imports the daemon) 16 imports cross a boundary. Crossings out of the command line stay until the command line stops importing the daemon, `mcp` and the harnesses directly; the move carries them as open debt.

| From | To | Importer | Imported |
|---|---|---|---|
| cli | daemon | `biff.__main__` | `biff.daemon.app.cli_direct_wall` |
| cli | daemon | `biff.cli.app` | `biff.daemon.app` |
| cli | claude-code | `biff.__main__` | `biff.claude_code.statusline` |
| cli | claude-code | `biff.cli.runtime` | `biff.claude_code.installer` |
| cli | claude-code | `biff.cli.app` | `biff.claude_code._hook_cli` |
| cli | mcp | `biff.cli.app` | `biff.mcp.entrypoints` |
| daemon | cli | `biff.nostr_event` | `biff.nostr_attest` |
| daemon | cli | `biff.nostr_event` | `biff.nostr_crypto` |
| claude-code | cli | `biff.claude_code._hook_entry` | `biff.caller_stamp` |
| claude-code | cli | `biff.claude_code.channel_check_report` | `biff.harness.contract` |
| claude-code | cli | `biff.claude_code.claude_md` | `biff.harness.rollback` |
| claude-code | cli | `biff.claude_code.claude_permissions` | `biff.harness.rollback` |
| claude-code | cli | `biff.claude_code.doctor_checks` | `biff.harness.contract` |
| claude-code | cli | `biff.claude_code.hook_daemon` | `biff.session_handle` |
| claude-code | cli | `biff.claude_code.installer` | `biff.harness.contract` |
| claude-code | cli | `biff.claude_code.launch_flag` | `biff.caller_stamp` |

The package root `biff` has no code: the namespace is shared by every distribution, so `from biff import X` no longer works. The sixteen imports are:

- `claude-code` to `cli` (eight): modules the Claude Code harness and the command line both use. `biff.harness.contract` and `biff.harness.rollback` are in `punt-biff-harness`; `caller_stamp` and `session_handle` are in `punt-biff-client`.
- `cli` to `claude-code`, `mcp` and `daemon` (six): the command line's entry points mount the status line, the hook command, the MCP server and biffd's own commands. They leave with the entry points (PL-2078) or become separate programs.
- `daemon` to `cli` (two): `nostr_event` imports the attestation and crypto code. That code moves into the daemon or the wire.
