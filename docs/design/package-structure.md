# Biff Package Structure

Status: ratified 2026-11-22 (DES-088); the component x ring grid below amends
it (DES-109).

This document says where code goes in `src/biff/`, which layers may import
which, and how that is enforced. It follows the platform package standard Lux
is migrating to (`lux/docs/architecture/target/target.md`) and the org rules in
`punt-kit/standards/python.md` and `.claude/rules/python-package-architecture.md`.

## The rule

Every module belongs to one cell of a grid. The grid has two axes:

- **Component**: who runs the code.
  - `core`: code shared by every component.
  - `client`: the per-session `biff mcp` process and the code that talks to
    biffd.
  - `daemon`: biffd (the relay, the sessions, the commands and the MCP tool
    logic).
  - `tools`: the `biff` command line, the hooks, the installer, `biff doctor`
    and the per-tool plugins.
- **Ring**, from the inside out: `domain`, `application`, `adapters`, `entry`.
  - `domain`: data types and rules that touch no file, socket or process.
  - `application`: the operations built from those rules.
  - `adapters`: the code that does IO: files, sockets, NATS, subprocesses,
    the MCP and keyring libraries.
  - `entry`: the code that starts a process and wires the rest together.

A cell is a layer named `<component>_<ring>`. Only cells that hold modules
exist. `biff.testing` is one more layer, `testing`.

**A layer may import its own component's layers and `core`'s, at its own ring
or inside it.** For example `daemon_application` may import `daemon_domain`,
`daemon_application`, `core_domain` and `core_application`; it may not import
`daemon_adapters` or anything in `client`.

Three rules sit on top of that:

- `tools_entry` may also import every `client` and `daemon` layer. The command
  line is what starts `biff mcp` and `biffd`.
- `client` and `daemon` never import each other. Keeping them apart keeps the
  per-session process small: a `biff mcp` process that imported the daemon's
  relay code would carry it.
- No layer imports `testing`. `testing` may import every other layer.

Two ideas decide which component a module belongs to:

- **Biff versus its plugins.** Biff itself (the relay, the `biff` command
  line, the `biff mcp` server) is the same for every AI coding tool. A plugin
  adapts biff to one tool: Claude Code, Devin, opencode, codex or pi. Code that
  exists only because of one tool lives in that tool's package, never in
  shared code.
- **One code path.** Every biff operation (`who`, `write`, `wall`, `talk`, and
  the rest) is one command object in `commands/`. The command line and the MCP
  server are thin adapters that call it. Neither carries its own logic.

## The cells

`docs/design/grid-map.csv` is the source of truth: it lists every module with
its component and ring, and marks each placement that was a judgement rather
than an obvious fit, with the reason. `[tool.oo-ratchet.layers.*]` in
`pyproject.toml` carries the same placements as prefixes, and a test keeps the
two equal.

| Cell | Modules | Holds |
|------|--------:|-------|
| `core_domain` | 45 | Session ids and routing, the biffd frames, talk and message types, text formatting, nostr cryptography, logging setup |
| `core_application` | 1 | The biffd unit description (`supervision.biffd`) |
| `core_adapters` | 23 | Configuration loading, identity, the run directory, file locks and markers, the service manager's platform backends |
| `client_domain` | 13 | The MCP process's display queue, channel content and rules, secret text |
| `client_application` | 16 | The channel emitter and gates, the connection to biffd (`client.host`, `client.nudge`) |
| `client_adapters` | 17 | The connection itself and the MCP tool registrations that call biffd |
| `client_entry` | 5 | `biff mcp`'s start-up and transport |
| `daemon_domain` | 22 | Session rows, mailbox lines, talk queues, refusals, params |
| `daemon_application` | 81 | The commands, talk state, the session registry, and biffd's methods |
| `daemon_adapters` | 26 | The relays (local and NATS), the file watches, durable session and spill files, the socket server |
| `daemon_entry` | 4 | `biffd`'s command line and foreground start |
| `tools_domain` | 7 | The plugin contract, the REPL's pure views |
| `tools_application` | 8 | Enablement, `biff doctor`, the REPL dispatcher |
| `tools_adapters` | 25 | Git hooks, the vendored guide, key custody, the vox integration |
| `tools_adapters_claude_code` | 36 | The Claude Code adapter: hooks, status line, installer, settings editors |
| `tools_entry` | 15 | `biff` and its subcommands |
| `testing` | 4 | The test helpers |

### Plugin adapters

Each `biff.plugins.<tool>` package is a layer of its own,
`tools_adapters_<tool>`. It may import what `tools_adapters` may. Only
`tools_entry` (and `testing`) may import an adapter layer, so adapters depend on
biff and never the reverse, and sibling adapters cannot import each other. The
plugin contract (`plugins/contract.py`) is `tools_domain`, so every adapter and the
enablement code can import it.

### Python adapters versus shipped plugins

Two different things carry a tool's name, and this standard governs only the
first:

| | Python adapter | Shipped plugin |
|--|----------------|----------------|
| Where | `src/biff/plugins/<tool>/`, inside the `punt-biff` Python package | A directory at the repo root, e.g. `plugin/` for Claude Code today, `devin-plugin/` later; or a separate package (the opencode and pi plugins are TypeScript) |
| What | Python code biff runs for that tool: installing its files, delivering arrivals to it, its session-start text | What the tool loads: manifest, hook scripts, slash commands, extension code |
| Ships through | PyPI (`punt-biff`) | The tool's own marketplace or package registry |

A shipped plugin calls biff through its public entry points (the `biff`
command, `biff mcp`, `biff watch`) and never imports a Python adapter. A
Python adapter may install or check a shipped plugin, but never ships inside
it.

### Why biff needs Python adapters

Lux has no package for one AI tool; it treats its Claude Code plugin as a way
to install the MCP server. Biff needs adapters because a tenth of its code
sits in modules that exist only for Claude Code: the hook handlers, the status
line, the unread file the status line reads, and the CLAUDE.md and permission
files biff installs. codex will need the same kind of code: biff writes codex's
config and runs `codex queue` to deliver arrivals.

### What stays out of shared code

Shared code never knows which AI tool is on the other end. In particular it
never writes the status-line file, never builds Claude Code tool descriptions,
and never edits CLAUDE.md or permission settings. When the daemon has news (a
message arrived, a wall was posted), it produces an arrival summary and hands
it to the `DeliverySink`s it was given at startup; each plugin decides how to
show it.

## The plugin contract

Biff itself works the same for every AI coding tool. Each tool differs in
three ways: what has to be installed for it, how a new arrival reaches its
model, and what it shows at session start. `plugins/contract.py` names those
three differences as interfaces, and each tool's Python adapter fills them in.
`Installer` and `SessionStart` are defined there. `DeliverySink` is defined in
the daemon, next to the arrival summary, because the daemon is its caller and
may not import `plugins`.

| Interface | What it does | Called by |
|-----------|--------------|-----------|
| `Installer` | Writes, removes and checks what one tool needs in a repo or on the machine: config entries, hook files, instruction files, permission rules, the shipped plugin | `biff enable`, `biff disable`, `biff doctor` (in `tools_application`) |
| `DeliverySink` | Takes an arrival summary from the daemon and gets it in front of that tool's model | The daemon, when the relay pushes an arrival |
| `SessionStart` | Returns the text a session sees when it starts: orientation, and warnings such as "channels are not live" | The tool's session-start hook |

A registry maps each tool name to its adapter. `tools_entry` fills it at
startup and hands it to `tools_application`, which looks adapters up through it
and never imports one directly. Adapters depend on biff and never the reverse.

A tool's own console script is the exception that needs no registry. Claude
Code's hooks run `biff-hook`, whose entry point lives in
`plugins/claude_code/` and starts without the `biff` command line. It already
is the Claude Code adapter, so it calls that adapter's code directly.

What each adapter implements, from Claude Code's code today and
`research/harness-compatibility.md`:

| Tool | `Installer` | `DeliverySink` | `SessionStart` |
|------|-------------|----------------|----------------|
| Claude Code | Hooks, CLAUDE.md, permission rules, status line | Channel event (DES-087); `/biff:read Xm` polling where channels are off | Session-start hook context, including the channel warning |
| codex | `~/.codex/config.toml` MCP entry, `~/.codex/hooks.json`, prompt files, an AGENTS.md fragment | Runs `codex queue` (or `thread/queue/add`) for the session's thread | codex's hook engine accepts Claude Code's hook output |
| opencode | The `mcp` entry and plugin reference in `opencode.json` | Its TypeScript plugin reads `biff watch` and calls `client.session.prompt` | Its TypeScript plugin |
| pi | Checks the `@punt-labs/biff-pi` extension is installed | Its TypeScript extension reads `biff watch` and calls `pi.sendMessage` | Its TypeScript extension |
| Devin | The `biff mcp --user` entry (DES-081) | To be designed | To be designed |

`biff watch` (PL-235), a `tools_entry` command, prints one JSON line per
arrival summary. It is how every shipped plugin running outside biff's process
(opencode, pi) receives arrivals.

## Where new code goes

Ask these in order and stop at the first yes:

1. Does it exist only because of one AI tool? It goes in that tool's adapter,
   `plugins/<tool>/`. If biff itself needs to call it, add or extend an
   interface in `plugins/contract.py` and call it through the registry.
2. Does it start a process or wire others together? `entry` of the component
   that process belongs to.
3. Does it open a file, socket, subprocess or NATS connection, or call the MCP
   or keyring libraries? `adapters`.
4. Is it a biff operation a user or agent can invoke? A command object in
   `commands/` (`daemon_application`), then a thin adapter in the client's MCP
   tools and in the command line.
5. Is it a data type or a rule that touches nothing outside memory? `domain`.
6. Otherwise: `application`.

Then pick the component. Code that both the per-session process and biffd need
is `core`; code only the `biff mcp` process needs is `client`; code only biffd
needs is `daemon`; the command line, hooks and installer are `tools`.

## How it is enforced

`oo-ratchet layers src/biff --check` (punt-oo-ratchet 0.9.3) reads every
module's imports and reports each import that breaks the grid. It runs in
`make check` as `make check-layers`, against
`.punt-labs/oo-ratchet/layers-baseline.json`, which lists the known violations:

- A new violation fails `make check`.
- Fixing a violation and not removing it from the baseline also fails, so the
  baseline only shrinks.
- `make update-layers` rewrites the baseline after a fix and appends a line to
  `.punt-labs/oo-ratchet/layers-audit.jsonl`. It never adds a violation.
- CI runs `check-layers` beside the other ratchets, against the merge base on
  pull requests and against the previous commit on `main`.

The layers are declared in `pyproject.toml` as `[tool.oo-ratchet.layers.<name>]`
tables. Each has `prefixes` (module names relative to `biff`) and `imports`
(the layers it may import). A prefix names a module and everything under it, and
a module belongs to the layer with the longest matching prefix. Prefixes are
exact module or package names, never globs. A new module under a package
prefix therefore lands in that package's layer without anyone placing it; for
instance a new `biff.server.x` joins `client_entry`. Two tests catch that:
`test_every_module_keeps_its_layer` fails on a module absent from
`tests/layer_map.json`, and `test_grid_map_covers_every_module_once` fails on a
module absent from `docs/design/grid-map.csv`. Another test fails on a prefix
that names no module, so a typo or a dead layer cannot pass. The gate itself
reports a module that no prefix matches as unassigned.

The gate sees imports, not labels, so `tests/test_layer_policy.py` pins the
policy itself:

- Each layer's `imports` must equal what the grid rules derive from the layer
  names. The rules include that only `tools_entry` and `testing` import a
  plugin adapter layer.
- `docs/design/grid-map.csv` must list every module once, and every row must
  match the module's layer in `pyproject.toml`. Every judgement row names its
  reason.
- `tests/layer_map.json` holds the layer of every module. Moving a module to
  another layer changes which imports are violations without touching any
  code, so it fails the test and is reviewed; regenerate the file in the same
  change.
- Every `plugins/<tool>/` package needs its own layer. The `plugins` prefix
  also matches its submodules, so a new adapter would otherwise land in the
  contract layer; the test fails until the adapter gets a layer of its own.
- Nothing may import the `testing` layer, and no `client` layer may import a
  `daemon` layer or the reverse.
- `tests/client_reach.json` records the imports that leave `client` and
  `core` from a client module. The test asserts that exact set, so it only
  shrinks.
- `.punt-labs/oo-ratchet/rings.toml` lists the modules of each ring across
  components and must agree with the grid.

`make design-rings` runs `oo-ratchet design` with `rings.toml`: the same four
rings without the component axis. It is advisory and not part of `make check`.

`make check-design` runs `oo-ratchet design src/biff --base-ref <base>
--enforce`, and `make check` runs it. It compares the branch with its merge base
and fails when the branch adds a gate-capable finding: a layer import, a size
cap, a thick entry point, an unlayered module or a stateless single-method
class. Findings the branch removes, and the advisory findings (feature envy,
data clumps and the like), are reported but never fail it. The base is
`DESIGN_BASE`, `origin/main` by default, so fetch `main` before running it
locally. In CI the pull-request job sets `DESIGN_BASE` to the pull request's
base branch through the step's environment, writes the verdict to the step
summary, and fails the job on make's status.

The `[tool.oo-ratchet.goal]` tables in `pyproject.toml` set the target for
`oo-ratchet goal show`: for the layers, design, oo, coupling and suppressions
checks, how many gaps are allowed. They run in advise mode. Each `allow` is the
count measured the last time the code shrank, and an `allow` is only lowered:
when a change removes gaps, it lowers the `allow` to the new count.

Widening a layer's `imports`, or removing a violation by relabeling, is a policy
change. Widening fails `--check` unless the change lands alone with
`--allow-config-change`. In CI, a reviewer adds the pull request label
`layers-policy-change`; the ratchet step then passes that flag. The label is
read from the event payload and never reaches the shell as text. The
main-branch check passes it only for the pull request whose merge commit is the
pushed commit, so the change the pull-request job accepted does not fail again
once it lands; `tools/layers_allowance.py` decides, and a label on any other pull
request does not count. If the pull request cannot be read, the check stays
strict. Locally, `LAYERS_BASE` (and the other `*_BASE` variables)
set in the environment is ignored; pass `LAYERS_BASE=...` on the `make` command
line to use it. `make check-layers` always scans `src/biff`, whatever `SRC` is.

The gate over-approximates on purpose. It counts imports inside functions and
under `TYPE_CHECKING`, `from biff import X` as an import of every module
`biff/__init__.py` takes `X` from, and `importlib.import_module("biff.x")` with
a literal name.

This is the same ratchet Lux uses (`lux/tools/layer_contract.py`,
`.layer-baseline.json`), now shipped in the shared `punt-oo-ratchet` package.

## Where biff stands today

349 modules, and 159 imports that break the grid
(`.punt-labs/oo-ratchet/layers-baseline.json`). The count by what crosses:

| From | To | Count | Why it matters |
|------|----|------:|----------------|
| `daemon_application` | `daemon_adapters` | 50 | The commands and the daemon's methods import the concrete relay (`biff.relay`, `biff.nats_relay`) and file stores instead of a port |
| `daemon_application` | `core_adapters` | 11 | Application code reads configuration and files directly |
| `daemon_application` | `client_*` | 13 | The daemon's push and talk feeds and the commands import client modules that share channel and display helpers |
| `client_*` | `daemon_*` | 20 | The `biff mcp` process imports the relay protocol (`biff.relay`), talk state and relay errors to hold its dormant relay and format talk output; the client rule exists to remove these |
| `tools_*` | `daemon_*` | 15 | The command line, `biff doctor` and the Claude Code adapter import the commands and the relay |
| `tools_application` | `tools_adapters` | 13 | Enablement and `biff doctor` call git hooks, guide deposition and rollback files directly |
| `tools_*` | `client_*` | 10 | The Claude Code adapter calls biffd through the client's connection |
| `core_*` | `daemon_adapters` or `core_adapters` | 8 | A shared type or helper imports the relay for a constant or a type |
| `tools_adapters` | `tools_adapters_claude_code` | 2 | `biff.user_scope` and `biff.cli_display` import the Claude Code adapter; only `tools_entry` may |
| other | | 17 | Client application code importing client adapters, application code importing `core_adapters`, and cross-component entry points |

`daemon_application` importing `biff.relay` alone accounts for 24 of the 159:
`relay.py` holds the `Relay` protocol and the file-backed `LocalRelay` in one
module, so every consumer of the protocol imports an adapter. Splitting the
protocol into the application ring removes those edges.

## Migration

Each step is a pull request that lowers the baseline:

1. Split `relay.py` into the `Relay` protocol (`daemon_application`) and
   `LocalRelay` (`daemon_adapters`). It clears the largest group of edges.
2. Done: the in-process MCP tool logic left the `biff mcp` process, and the
   in-process server path is deleted. biffd serves every messaging tool; the
   MCP process's state holds a `DormantRelay`.
3. Move each package into its directory, one package per PR, so the layer of a
   module is visible from its path.
4. Create new modules in their target cell from the start.

The repo-root `plugin/` directory (the shipped Claude Code plugin) does not
move; this document covers `src/biff/` only.

Moves carry no compatibility aliases: when a module moves, every caller
changes in the same PR.
