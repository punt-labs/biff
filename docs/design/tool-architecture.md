# biff Tool Architecture

Status: target, adopted 2026-12-09 (DES-113).

This document applies the Punt Labs tool architecture
(`punt-kit/docs/designs/tool-architecture.md`) to biff. It says how biff runs
and how its code is laid out once biff follows that design.
[package-structure.md](package-structure.md) describes the layout the checks
enforce until the code is split. [biffd.md](biffd.md) describes biffd as it is
built: `biff mcp` is still the per-session MCP client there, and biffd does not
yet serve MCP itself.

## 1. Terms

| Term | Meaning |
|------|---------|
| biffd | biff's daemon: the long-running program |
| Relay | The NATS server that carries messages between users' machines. biffd connects to it |
| Operation | One unit of biff's logic: send mail, post a wall, list who is active |
| Client | Any program that asks biffd to run an operation |
| Client class | The one class through which code in a given language reaches biffd. biff has two: one in Rust, one in Python |
| Read cache | What a client may keep locally to skip a call. biffd's replies say what goes in it |
| AI tool | A coding agent that uses biff: Claude Code, Devin, opencode, pi |
| MCP | Model Context Protocol, the protocol an AI tool uses to call another program's tools |
| Hook | A program an AI tool runs at a fixed moment, such as session start |
| `mcp-proxy` | A Go program shared by every Punt Labs tool. It connects Claude Code to a daemon and holds no logic |
| Notice | A short message biffd pushes to a client to say something arrived. It carries no content |
| Mutual TLS | An encrypted connection on which both sides prove who they are with certificates |

## 2. At run time

biffd offers three interfaces, and each one only calls an operation.

| Interface | Carries | Used by |
|-----------|---------|---------|
| REST | Every command and every hook | The client class, and `mcp-proxy` for hooks |
| MCP | Tool calls from AI tools | `mcp-proxy` for Claude Code. Devin and opencode connect directly only if they can present a client certificate; otherwise they also go through `mcp-proxy` |
| Events | Notices | The client class, over a WebSocket it opens. `biff watch` is the same interface on the command line: it prints one JSON line per notice |

pi uses neither `mcp-proxy` nor MCP. Its extension is TypeScript running inside
pi, and there is no TypeScript client class. It reaches biffd's REST and events
interfaces either directly or by running `biff` commands, `biff watch` among
them. Which of the two is not decided.

opencode needs a plugin as well as the MCP entry. One opencode server hosts
many sessions and shares one MCP connection across them, so the connection
cannot say which session is calling. The plugin writes the session onto every
tool call, reports session start and end, and turns a notice into a prompt in
the right session.

What is said here about opencode and pi comes from their documentation and has
not been run.

```mermaid
flowchart LR
    claude["Claude Code: tool calls and hooks"] -- "MCP" --> proxy["mcp-proxy: no logic"]
    claude -- "hooks" --> proxy
    proxy -- "MCP" --> mcp
    proxy -- "hooks" --> rest
    other["Devin, opencode"] -- "MCP" --> mcp
    person["Person, script, CI"] --> cli["biff command line (Rust): parse, call, format"]
    cli --> client["client class and its read cache"]
    program["Program using the library"] --> client
    client -- "commands" --> rest
    events -- "notices" --> client
    pi["pi extension (TypeScript)"] -- "commands, directly or through biff" --> rest
    events -- "notices" --> pi

    subgraph biffd["biffd: local or remote, mutual TLS on every connection"]
        mcp["MCP"] --> ops["operations: all logic"]
        rest["REST"] --> ops
        events["events"] --> ops
        ops --> state["state"]
    end

    state --> relay["relay"]
```

Every arrow into biffd ends at one of its three interfaces. No client runs
biff's logic or connects to the relay.

- **One small process per Claude Code session, and it is not Python.** Claude
  Code only accepts pushed notices from a program it started itself, so
  `mcp-proxy` sits between it and biffd.
- **Hooks carry no logic.** `mcp-proxy` sends each hook's input to biffd and
  prints the reply. Two checks stay local, one line each: the kill switch, and
  whether biff is on in this repository, read from the read cache.
- **A write returns when it is accepted.** `biff write` exits zero once biffd
  has recorded the message, not once it is delivered. Reads, such as
  `biff who`, answer in the same request. The command line has no flag to wait.
  A failure found after acceptance reaches the sender as a notice.
- **Every write carries a request id** the client chooses. biffd keeps recent
  request ids with their results and checks them before it records a write. A
  repeat returns the stored result, so a retry after a dropped connection does
  not send twice. How long biffd keeps them is set with the daemon protocol.
- **A tool that cannot present a client certificate starts `mcp-proxy`.**
  opencode's MCP configuration documents request headers, not certificates.
  Whether it can connect to biffd directly has not been tested.
- **The command line is a Rust program.** It starts faster than Python, and
  biffd is expected to move to Rust, so the two will share code.
- **The commands keep their names.** `biff write`, `biff finger`, `biff wall`
  and the rest are biff's product; they are not recast as noun then verb.
- **biffd may be on another machine.** CI uses a remote biffd; nothing posts to
  the relay directly. Running biffd on the same machine is always an option.
- **Session identity is declared, not inferred.** The session-start hook opens
  the session with the `session_id` Claude Code gives it. A hook writes the
  session and agent onto each tool call. The run is the `CLAUDE_PID` value
  Claude Code sets, compared for equality. Nothing reads the process tree.

## 3. Code layout

A **distribution** is one Python package on PyPI. A **crate** is the same thing
in Rust. Each holds a fixed set of folders, called **subpackages** in Python
and modules in Rust. The **wire types** are the request, reply and notice
shapes that biffd and its clients both use; they are generated for both
languages from one schema file, so no two sides can disagree. The schema
format is chosen in the Punt Labs design, where it is still open.

The repository holds two languages: Python for biffd and the Python library,
and Rust for the command line with the Rust wire and client crates it uses.

| Unit | Language | What it is | Program | May import |
|------|----------|------------|---------|------------|
| `punt-biff-wire` | Python | The wire types | | Nothing |
| `punt-biff-client` | Python | The Python client class and its read cache. This is the Python library | | Python wire |
| `punt-biff-daemon` | Python | biffd | `biffd` | Python wire |
| `punt-biff` | Python | No code. Installs the three above at one version | Declares `biffd` | |
| `punt-biff-wire` | Rust | The wire types | | Nothing |
| `punt-biff-client` | Rust | The Rust client class and its read cache | | Rust wire |
| `punt-biff-cli` | Rust | The command line | `biff` | Rust client, Rust wire |

Nothing imports the daemon distribution. That is what keeps biff's logic out
of every client. When biffd moves to Rust it becomes a fourth crate and uses
the Rust wire crate.

```text
packages/             # Python, one uv workspace
  punt-biff-wire/     src/punt_biff_wire/
  punt-biff-client/   src/punt_biff_client/    link/
  punt-biff-daemon/   src/punt_biff_daemon/    app/  rest/  mcp/  events/  operations/  stores/  domain/
crates/               # Rust, one Cargo workspace
  punt-biff-wire/     src/
  punt-biff-client/   src/   link/
  punt-biff-cli/      src/   cli/  commands/
pyproject.toml        # punt-biff, and the uv workspace
Cargo.toml            # the Cargo workspace
schema/               # the source of the wire types, for both languages
Makefile              # make check, make test, make build, make generate: each runs both languages
```

Users install with `install.sh`. It carries one pinned `VERSION` and passes it
to both installs: `punt-biff` from PyPI, which brings biffd, and the `biff`
program with `brew install`. `biff doctor` reports a command line and a biffd
at different versions as a failure.

### Subpackages and rings

Clean architecture sorts code into four **rings**, outermost first: **entry**
(where a program or request starts), **adapters** (files, network, other
services), **application** (the steps of the logic), **domain** (state and
rules). A ring imports only itself and rings further in. Each subpackage or
module is one ring, with the same names in both languages.

The ring rule applies inside one distribution or crate. A call from one unit
to another, such as the command line's `commands` calling the client class in
`link`, is governed by declared dependencies instead: the command line declares
the client as a dependency and uses only its public API.

| Unit | Subpackage or module | Ring | Holds |
|------|----------------------|------|-------|
| `punt-biff-client`, both languages | `link` | adapters | The client class and the read cache |
| `punt-biff-cli` | `cli` | entry | Argument parsing and the interactive prompt |
| `punt-biff-cli` | `commands` | application | For each command: parse, call the client class, format |
| `punt-biff-daemon` | `app` | entry | Start of biffd |
| `punt-biff-daemon` | `rest` | entry | The REST interface |
| `punt-biff-daemon` | `mcp` | entry | The MCP interface |
| `punt-biff-daemon` | `events` | entry | The events interface |
| `punt-biff-daemon` | `operations` | application | The operations: mail, wall, talk, who, plan, tty |
| `punt-biff-daemon` | `stores` | adapters | The relay connection, session records, keys |
| `punt-biff-daemon` | `domain` | domain | Sessions, messages, talk state and their rules |

## 4. oo-ratchet configuration

oo-ratchet is the Punt Labs checker that enforces the ring rule in Python. It
reads a table that assigns every module to a ring, reports each import that
points outward, and fails when the count of violations exceeds an allowance.
It does not read Rust: the three crates rely on the Rust compiler, which
refuses undeclared dependencies and cycles between crates, and on clippy,
Rust's lint tool, with warnings treated as errors.

- **One configuration per distribution.** It lives in that distribution's own
  `pyproject.toml`, and oo-ratchet checks each distribution alone.
- **One line per subpackage.** Each ring lists the subpackages in it, as
  `package.subpackage` and `package.subpackage.*`.
- **The package's own `__init__.py`** goes in the outermost ring the
  distribution has, because it re-exports from the others.
- **A module in no ring fails the check**, so a new folder cannot appear
  without a decision about its ring.
- **The allowance is zero.** New code starts at zero. Code moved from the
  single-package layout starts at its measured count and only goes down.

`packages/punt-biff-daemon/pyproject.toml`:

```toml
[tool.oo-ratchet.layers]
entry = ["punt_biff_daemon",
         "punt_biff_daemon.app", "punt_biff_daemon.app.*",
         "punt_biff_daemon.rest", "punt_biff_daemon.rest.*",
         "punt_biff_daemon.mcp", "punt_biff_daemon.mcp.*",
         "punt_biff_daemon.events", "punt_biff_daemon.events.*"]
adapters = ["punt_biff_daemon.stores", "punt_biff_daemon.stores.*"]
application = ["punt_biff_daemon.operations", "punt_biff_daemon.operations.*"]
domain = ["punt_biff_daemon.domain", "punt_biff_daemon.domain.*"]

[tool.oo-ratchet.goal.layers]
mode = "enforce"
allow = 0
```

`packages/punt-biff-client/pyproject.toml`:

```toml
[tool.oo-ratchet.layers]
adapters = ["punt_biff_client", "punt_biff_client.link", "punt_biff_client.link.*"]

[tool.oo-ratchet.goal.layers]
mode = "enforce"
allow = 0
```

`packages/punt-biff-wire/pyproject.toml`:

```toml
[tool.oo-ratchet.layers]
domain = ["punt_biff_wire", "punt_biff_wire.*"]

[tool.oo-ratchet.goal.layers]
mode = "enforce"
allow = 0
```

| Distribution | Allowed imports inside it | Example of a violation |
|--------------|---------------------------|------------------------|
| `punt-biff-daemon` | `app`, `rest`, `mcp`, `events` may import anything. `stores` may import `operations` and `domain`. `operations` may import `domain`. `domain` imports only itself | `domain` importing `rest`; `operations` importing `stores` |
| `punt-biff-client` | One ring, so any import inside it | None possible inside it |
| `punt-biff-wire` | One ring, so any import inside it | None possible inside it |

The ring table governs imports inside one distribution. Imports between
distributions are governed by each distribution's declared dependencies, listed
in section 3.

`operations` may not import `stores`. An operation that needs storage declares
the interface it needs, and a class in `stores` implements it; `app` connects
the two when biffd starts.

| Command | What it does |
|---------|--------------|
| `oo-ratchet layers show src/punt_biff_daemon` | Run in a distribution's folder. Prints the module count, each violation and each module in no ring |
| `oo-ratchet goal show src/punt_biff_daemon` | Run in a distribution's folder. Prints every check with its count and its allowance |
| `make check` | Run at the repository root. For Python: oo-ratchet, lint, types and tests in each distribution. For Rust: clippy and tests in each crate |

oo-ratchet has five more checks besides layers (design, oo, coupling,
suppressions and the overall goal). Each has its own allowance table, written
by `/oo-ratchet:setup`, and each follows the same rule: zero for new code, the
measured count for moved code.

These ring tables were run with oo-ratchet 0.11.1 against scratch wire, client
and daemon distributions with this layout. `oo-ratchet layers show` reported 0
violations and 0 unassigned modules for each, and `domain -> entry: 1` when a
daemon `domain` module imported `rest`. The other five checks were not run on
the scratch code, and no Rust crate has been built.
