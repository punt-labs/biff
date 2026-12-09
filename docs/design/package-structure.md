# Biff Package Structure

Status: ratified 2026-11-22 (DES-088); the component x ring grid (DES-109)
was redrawn as one component per program (DES-112).

This document says where code goes in `src/biff/`, which layers may import
which, and how that is enforced. It follows the platform package standard Lux
is migrating to (`lux/docs/architecture/target/target.md`) and the org rules in
`punt-kit/standards/python.md` and `.claude/rules/python-package-architecture.md`.

## The rule

Every module belongs to one cell of a grid. The grid has two axes:

- **Component**: which program the code belongs to.
  - `core`: code every program shares: data types and rules, configuration,
    identity, the run directory, the stored session records, the service
    manager's backends.
  - `link`: the client library every front end reaches biffd through: the
    connection, the host and nudge that find or start biffd, held replies.
  - `daemon`: biffd: the relays, NATS, the sessions, the commands, talk state.
  - `mcp`: `biff mcp`, the per-session MCP server.
  - `cli`: the `biff` command and its REPL.
  - `setup`: what installs and checks biff: enablement, the installer,
    `biff doctor`, key custody, git hooks, the vendored guide, and the plugin
    contract.
  - `plugins_<tool>`: one per AI tool, adapting biff to it. `biff-hook` runs
    the Claude Code one.
- **Ring**, from the inside out: `domain`, `application`, `adapters`, `entry`.
  - `domain`: data types and rules that touch no file, socket or process.
  - `application`: the operations built from those rules.
  - `adapters`: the code that does IO: files, sockets, NATS, subprocesses,
    the MCP and keyring libraries.
  - `entry`: the code that starts a process and wires the rest together.

A cell is a layer named `<component>_<ring>`. Only cells that hold modules
exist. A plugin is one layer, `plugins_<tool>`, in the adapters ring.
`biff.testing` is one more layer, `testing`.

**A layer may import the layers of the components below, at its own ring or
inside it:**

| Component | May import |
|-----------|------------|
| `core` | `core` |
| `link` | `link`, `core` |
| `daemon` | `daemon`, `core` |
| `mcp` | `mcp`, `link`, `core` |
| `setup` | `setup`, `link`, `core` |
| `cli` | `cli`, `setup`, `link`, `core` |
| `plugins_<tool>` | every `link`, `setup` and `core` layer |

For example `mcp_application` may import `mcp_domain`, `mcp_application`,
`link_domain`, `link_application`, `core_domain` and `core_application`; it
may not import `mcp_adapters` or anything in `daemon` or `cli`.

Three rules sit on top of that:

- **Nothing imports `daemon` but `daemon`.** Each front end talks to biffd
  through `link`, so a `biff`, `biff mcp` or `biff-hook` process need not carry
  the relay, NATS or the commands. The imports of biffd's code that remain are
  in the layer baseline, and the migration below removes them.
- `cli_entry` may also import every plugin layer, because the `biff` command
  fills the plugin registry, and `mcp_entry`, because `biff mcp` is a `biff`
  subcommand. Nothing else imports a plugin, so sibling plugins cannot import
  each other.
- No layer imports `testing`. `testing` may import every other layer.

Two ideas decide which component a module belongs to:

- **One component per program.** biffd, `biff mcp`, the `biff` command and
  `biff-hook` are separate processes. Each carries only its own component,
  `link` and `core`, so a client installs and loads only what it uses.
- **Biff versus its plugins.** Biff itself (the relay, the `biff` command
  line, the `biff mcp` server) is the same for every AI coding tool. A plugin
  adapts biff to one tool: Claude Code, Devin, opencode, codex or pi. Code that
  exists only because of one tool lives in that tool's package, never in
  shared code.

Every biff operation (`who`, `write`, `wall`, `talk`, and the rest) is one
command object in `commands/`, which biffd runs. The command line and the MCP
server send the operation to biffd through `link`; neither carries its own
logic.

## The cells

`docs/design/grid-map.csv` is the source of truth: it lists every module with
its component and ring, and marks each placement that was a judgement rather
than an obvious fit, with the reason. `[tool.oo-ratchet.layers.*]` in
`pyproject.toml` carries the same placements as prefixes, and a test keeps the
two equal.

| Cell | Modules | Holds |
|------|--------:|-------|
| `core_domain` | 48 | Session ids and routing, the biffd frames, `CommandResult`, talk and message types, text formatting, nostr cryptography, logging setup |
| `core_application` | 2 | The biffd unit description (`supervision.biffd`), stored-session selection |
| `core_adapters` | 25 | Configuration loading, identity, the run directory, file locks and markers, the stored session records and their lock, the service manager's platform backends |
| `link_domain` | 4 | The client's environment, failures and secret text |
| `link_application` | 3 | Finding or starting biffd (`client.host`, `client.nudge`), held replies |
| `link_adapters` | 1 | The connection to biffd |
| `daemon_domain` | 21 | Session rows, mailbox lines, talk queues, refusals, params |
| `daemon_application` | 72 | The commands, talk state, the session registry, and biffd's methods |
| `daemon_adapters` | 23 | The relays (local and NATS), the file watches, durable session and spill files, the socket server |
| `daemon_entry` | 4 | `biffd`'s command line and foreground start |
| `mcp_domain` | 9 | The MCP process's display queue, channel content and rules |
| `mcp_application` | 22 | The FastMCP application, its state and checkout tools, the channel emitter and gates |
| `mcp_adapters` | 16 | The MCP tool registrations that call biffd, the channel transport |
| `mcp_entry` | 5 | `biff mcp`'s start-up and transport |
| `cli_domain` | 5 | The REPL's pure views, the CLI's reading of biffd replies |
| `cli_application` | 2 | The REPL command parser, the wall voice |
| `cli_adapters` | 5 | Terminal display and readline, the vox integration |
| `cli_entry` | 13 | `biff` and its subcommands |
| `setup_domain` | 2 | The plugin contract |
| `setup_application` | 6 | Enablement, `biff doctor`, the key commands |
| `setup_adapters` | 18 | Git hooks, the vendored guide, key custody, the caller stamp |
| `plugins_claude_code` | 35 | The Claude Code adapter: hooks, status line, installer, settings editors |
| `testing` | 4 | The test helpers |

### Plugin adapters

Each `biff.plugins.<tool>` package is a layer of its own, `plugins_<tool>`. It
may import every `link`, `setup` and `core` layer. Only `cli_entry` (and
`testing`) may import a plugin layer, so adapters depend on biff and never the
reverse, and sibling adapters cannot import each other. The plugin contract
(`plugins/contract.py`) is `setup_domain`, so every adapter and the enablement
code can import it.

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
| `Installer` | Writes, removes and checks what one tool needs in a repo or on the machine: config entries, hook files, instruction files, permission rules, the shipped plugin | `biff enable`, `biff disable`, `biff doctor` (in `setup_application`) |
| `DeliverySink` | Takes an arrival summary from the daemon and gets it in front of that tool's model | The daemon, when the relay pushes an arrival |
| `SessionStart` | Returns the text a session sees when it starts: orientation, and warnings such as "channels are not live" | The tool's session-start hook |

A registry maps each tool name to its adapter. `cli_entry` fills it at startup
and hands it to `setup_application`, which looks adapters up through it and
never imports one directly. Adapters depend on biff and never the reverse.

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

`biff watch` (PL-235), a `cli_entry` command, prints one JSON line per arrival
summary. It is how every shipped plugin running outside biff's process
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
   `commands/` (`daemon_application`), which biffd runs; the MCP server and the
   command line reach it through `link`.
5. Is it a data type or a rule that touches nothing outside memory? `domain`.
6. Otherwise: `application`.

Then pick the component by the program that runs it. Code only biffd runs is
`daemon`; code only `biff mcp` runs is `mcp`; the `biff` command and its REPL
are `cli`; installing and checking biff is `setup`; the connection to biffd is
`link`. Code two programs both need is `core`, never one program's component.

## How it is enforced

`oo-ratchet layers check src/biff` (punt-oo-ratchet 0.11.1) reads every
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
instance a new `biff.server.x` joins the layer of `biff.server`. Two tests catch
that: `test_every_module_keeps_its_layer` fails on a module absent from
`tests/layer_map.json`, and `test_grid_map_covers_every_module_once` fails on a
module absent from `docs/design/grid-map.csv`. Another test fails on a prefix
that names no module, so a typo or a dead layer cannot pass. The gate itself
reports a module that no prefix matches as unassigned.

The gate sees imports, not labels, so `tests/test_layer_policy.py` pins the
policy itself:

- Each layer's `imports` must equal what the grid rules derive from the layer
  names (`MAY_IMPORT` and `derive_imports`).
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
- Nothing may import the `testing` layer; only `daemon` layers may import a
  `daemon` layer; `daemon` layers import only `daemon` and `core`.
- `tests/entry_reach.json` records, for each program (`biff`, the `biff mcp`
  server, `biff-hook`, `biffd`, `import biff`), every module it can reach by
  following imports (including literal `import_module` calls) that lies
  outside the components it may use. The test asserts that exact record, so
  growth and shrinkage both show as an edit of that file in review; the target
  is an empty list for each. `biff mcp` runs as a `biff` subcommand, so its
  process loads what `biff` does; its row covers the server's own module graph.
- `.punt-labs/oo-ratchet/rings.toml` lists the modules of each ring across
  components and must agree with the grid.

`make design-rings` runs `oo-ratchet design list` with `rings.toml`: the same four
rings without the component axis. It is advisory and not part of `make check`.

`make check-design` runs `oo-ratchet design check src/biff --base-ref <base>`,
and `make check` runs it. It compares the branch with its merge base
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

Widening a layer's `imports`, moving a module to another layer, or tightening
the rules is a policy change. It fails `layers check` unless the change lands
alone with `--allow-config-change`. In CI, a reviewer adds the pull request
label `layers-policy-change`; the ratchet step then passes that flag. A
relabel also turns imports already on `main` into design `layer-import`
findings, which the layers gate guards, so for a labelled pull request the
design step writes the merge base's `pyproject.toml` to a file and sets
`DESIGN_LAYERS` to it: `design check --layers` measures both scans against the
base's layer table, and every other gate-capable rule still blocks. With the
flag, the layers gate still admits a new baseline row
only for an import that exists at the base, was allowed by the base policy and
is forbidden by the new one. The label is read from the event payload and never
reaches the shell as text. The main-branch check passes the flag only for the
pull request whose merge commit is the pushed commit, so the change the
pull-request job accepted does not fail again once it lands;
`tools/layers_allowance.py` decides, and a label on any other pull request does
not count. If the pull request cannot be read, the check stays strict. Locally,
`LAYERS_BASE` (and the other `*_BASE` variables) set in the environment is
ignored; pass `LAYERS_BASE=--allow-config-change` and
`DESIGN_LAYERS=<the base's pyproject.toml>` on the `make` command line to run a
policy change as CI does. `make check-layers` always scans
`src/biff`, whatever `SRC` is.

The gate over-approximates on purpose. It counts imports inside functions and
under `TYPE_CHECKING`, `from biff import X` as an import of every module
`biff/__init__.py` takes `X` from, and `importlib.import_module("biff.x")` with
a literal name.

This is the same ratchet Lux uses (`lux/tools/layer_contract.py`,
`.layer-baseline.json`), now shipped in the shared `punt-oo-ratchet` package.

## Where biff stands today

346 modules, and 128 imports that break the grid
(`.punt-labs/oo-ratchet/layers-baseline.json`). The imports that cross from
one program into another are the ones that make a client carry code it does not
use:

| From | To | Count | What it is |
|------|----|------:|------------|
| `cli` | `daemon` | 14 | `biff daemon` mounts biffd's own commands; `cli_install` imports the service lifecycle; the REPL, `biff key`, the REPL parser and the CLI's reply reading import `commands` for `CommandResult` and talk rendering; the CI direct wall imports the relay |
| `cli` | `mcp` | 3 | The CLI reads `server.state` and `server.status_display` |
| `cli_adapters` | `plugins_claude_code` | 1 | `cli_display` reads the Claude Code unread file; only `cli_entry` may import a plugin |
| `mcp` | `daemon` | 3 | Channel acknowledgement text, talk state and relay errors |
| `setup` | `daemon` | 3 | `biff doctor` probes NATS; `relay_check` reads the relay config |
| `plugins_claude_code` | `daemon`, `mcp` | 3 | The status line reads the relay; the session registry; the display queue |
| `core` | `daemon` | 5 | `config`, `changed_file`, `tty` and `presence_liveness` import the relay |
| `mcp_entry` | `cli_entry`, `plugins_claude_code` | 2 | `biff mcp` starts through the CLI runtime and the Claude Code status line |

The rest are ring breaks inside one component: `daemon_application` importing
the concrete relay (40), application code importing adapters, and the like.

What each program can reach is in `tests/entry_reach.json`: `biff` 120 modules
outside its components, `biff mcp` 78, `biff-hook` 49, `import biff` 46, and
`biffd` none.

## Migration

Each step is a pull request that lowers the baseline or the reach record:

1. Move `CommandResult` out of the `commands` package into a core module, and
   point every front end at it.
2. `biff daemon` launches the `biffd` program instead of importing its
   commands; `biff install` starts the service through `core`'s supervision.
3. Move CI's direct wall into `biffd`, so the CLI carries no relay.
4. Take the MCP library out of `core` (`config_error`, `marker_error`, `usage`
   import fastmcp).
5. Make `import biff` a thin client over `link`: it stops exporting
   `NatsRelay`, `LocalRelay` and `commands`.
6. Split `relay.py` into the `Relay` protocol (`daemon_application`) and
   `LocalRelay` (`daemon_adapters`).
7. Move each component into its own directory under `src/biff/`. A component
   directory may then hold its own `pyproject.toml` with the fixed four-ring
   table: `oo-ratchet layers check src/biff/<component>` reads the nearest
   table, names modules relative to the component, and adds the domain-purity
   checks the declared form lacks. The root table keeps one layer per
   component and the rules above.

The repo-root `plugin/` directory (the shipped Claude Code plugin) does not
move; this document covers `src/biff/` only.

Moves carry no compatibility aliases: when a module moves, every caller
changes in the same PR.
