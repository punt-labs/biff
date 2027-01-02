# Biff Design Decision Log

This file is the authoritative record of design decisions, prior approaches, and their outcomes. **Every design change must be logged here before implementation.**

## Rules

1. Before proposing ANY design change, consult this log for prior decisions on the same topic.
2. Do not revisit a settled decision without new evidence.
3. Log the decision, alternatives considered, and outcome.

---

## System Architecture

```text
┌─────────────────────────────────────────────────────────────┐
│                       Claude Code UI                         │
│                                                              │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────┐  │
│  │  Tool Result  │  │ Assistant Output │  │  Status Line  │  │
│  │    Panel      │  │   (LLM emits)    │  │  (shell cmd)  │  │
│  └──────┬───────┘  └────────▲─────────┘  └───────▲───────┘  │
│         │                   │                     │          │
└─────────┼───────────────────┼─────────────────────┼──────────┘
          │                   │                     │
          │ updatedMCP        │ additionalContext    │ reads
          │ ToolOutput        │ (model emits this)   │ unread.json
          │                   │                     │
┌─────────┴───────────────────┴─────────────────────┴──────────┐
│                     PostToolUse Hook                          │
│                   (suppress-output.sh)                        │
│                                                              │
│  Silent commands (/write, /plan, /mesg):                     │
│    updatedMCPToolOutput = full result     (panel shows all)  │
│    additionalContext    = (none)          (LLM stays silent)  │
│                                                              │
│  Data commands (/who, /finger, /read):                       │
│    updatedMCPToolOutput = summary         (panel: "3 online")│
│    additionalContext    = full table      (LLM emits it)     │
└──────────────────────────▲───────────────────────────────────┘
                           │
                           │ raw tool response
                           │
┌──────────────────────────┴───────────────────────────────────┐
│                      MCP Server (biff)                        │
│                                                              │
│  Tools: write, read_messages, mesg, who, finger, plan, wall  │
│                                                              │
│  ┌─────────────────────┐    ┌────────────────────────────┐   │
│  │  Background Poller  │    │  Dynamic Tool Descriptions │   │
│  │  (poll_inbox, 2s)   ├───►│  read_messages: "2 unread" │   │
│  │                     │    │  + tools/list_changed notify│   │
│  └─────────┬───────────┘    └────────────────────────────┘   │
│            │                                                  │
│            │ poll relay                                       │
│  ┌─────────▼───────────────────────────────────────────────┐ │
│  │  Relay (Protocol)                                       │ │
│  │  ├── LocalRelay (filesystem: JSONL inboxes, JSON state) │ │
│  │  └── NatsRelay  (NATS KV sessions + JetStream inbox)   │ │
│  └─────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

## Key Interactions

### 1. Silent Command: `/write @kai "review the PR"`

```text
User              Skill Prompt       MCP Tool        Hook              UI Panel
 │                  (write.md)        (write)    (suppress-output.sh)
 │  /write @kai     │                  │                │                │
 ├─────────────────►│  call write      │                │                │
 │                  ├─────────────────►│                │                │
 │                  │                  │── deliver ──►  │                │
 │                  │   "Sent to @kai" │                │                │
 │                  │◄─────────────────┤                │                │
 │                  │                  │                │                │
 │                  │            tool_response          │                │
 │                  │──────────────────────────────────►│                │
 │                  │                  │    updatedMCPToolOutput:        │
 │                  │                  │    "Sent to @kai"               │
 │                  │                  │    additionalContext: (none)    │
 │                  │                  │                ├───────────────►│
 │                  │                  │                │  "Sent to @kai"│
 │  (LLM silent)   │                  │                │                │
 │◄─ ─ ─ ─ ─ ─ ─ ─ ┤                  │                │                │
```

### 2. Data Command: `/who`

```text
User              Skill Prompt       MCP Tool        Hook              UI Panel
 │                  (who.md)          (who)      (suppress-output.sh)
 │  /who            │                  │                │                │
 ├─────────────────►│  call who        │                │                │
 │                  ├─────────────────►│                │                │
 │                  │  "▶  NAME ..."   │                │                │
 │                  │◄─────────────────┤                │                │
 │                  │                  │                │                │
 │                  │            tool_response          │                │
 │                  │──────────────────────────────────►│                │
 │                  │                  │   updatedMCPToolOutput:         │
 │                  │                  │   "3 online"   │                │
 │                  │                  │   additionalContext:            │
 │                  │                  │   "▶  NAME ..."│                │
 │                  │                  │                ├───────────────►│
 │                  │                  │                │  "3 online"    │
 │                  │                  │                │                │
 │  LLM emits full  │◄──── additionalContext ──────────┤                │
 │  table verbatim  │                  │                │                │
 │◄─────────────────┤                  │                │                │
 │  ▶  NAME  S IDLE │                  │                │                │
 │    @kai   + 0m   │                  │                │                │
```

### 3. Push Notification: Message Arrives While Idle

```text
                    Background         MCP Tool        Status Line
Sender              Poller           Description         Script
 │                  (poll_inbox)    (read_messages)    (unread.json)
 │                     │                │                  │
 │  /write @you ...    │                │                  │
 ├────── deliver ─────►│                │                  │
 │                     │                │                  │
 │              (2s poll cycle)         │                  │
 │                     │  count changed │                  │
 │                     ├───────────────►│                  │
 │                     │  description = │                  │
 │                     │  "1 unread:    │                  │
 │                     │   @sender ..." │                  │
 │                     │                │                  │
 │                     │  tools/list_changed               │
 │                     │  (belt: ctx._queue...             │
 │                     │   or suspenders:                  │
 │                     │   session.send...)                │
 │                     │────────────────────────►Claude Code refreshes
 │                     │                │       tool list; model sees
 │                     │                │       "1 unread" in description
 │                     │                │                  │
 │                     │  write unread.json                │
 │                     ├──────────────────────────────────►│
 │                     │                │        status line reads:
 │                     │                │        "biff(1)" in UI chrome
```

---

## DES-001: Plugin Hook Architecture — Display Path

**Date:** 2026-02-16
**Status:** SETTLED
**Topic:** How biff tool output reaches the user in Claude Code

### Design

Three-layer architecture:

1. **PostToolUse hook** (`suppress-output.sh`) — Runs after every biff MCP tool call.
   - Sets `updatedMCPToolOutput` (compact summary shown in tool-result panel).
   - Sets `additionalContext` (full output passed to the model as context).
2. **Skill command prompt** (e.g., `who.md`) — Instructs the LLM to call the tool and emit the additionalContext verbatim.
3. **MCP tool** — Returns the raw data.

### Why This Design

**The core problem:** If multi-line output goes into `updatedMCPToolOutput`, Claude Code truncates it and shows a "Control-O for more" expansion prompt. This is unacceptable for data commands — users should see their `/who` table immediately, not click to expand.

**The solution:** Split output into two channels:

- `/write`, `/mesg`, `/plan` need NO model output — the hook's `updatedMCPToolOutput` is sufficient (single-line confirmations). Their skill prompts say "Do not send any text after the tool call."
- `/who`, `/finger`, `/read` need the model to emit the full output because `updatedMCPToolOutput` shows only a summary (e.g., "3 online"). The full data travels via `additionalContext` and the skill prompt tells the model to emit it verbatim.

**This split represents 12-16 hours of iteration.** The hooks, status line, push notification, and display formatting are the fragile surface area of the system. The three-layer architecture exists precisely because neither `updatedMCPToolOutput` alone (truncation) nor model-only output (no panel summary) works.

### Solved: LLM Reformatting of Verbatim Output

The LLM sometimes reformatted `additionalContext` output (markdown tables, removed unicode, code fence boxes). This was a **prompt delivery timing problem**, not a prompt wording problem.

**Root cause:** Skill prompts arrive at the same turn as the tool call. The model receives and understands the formatting instructions (can repeat them verbatim when asked) but only follows them when biff-related context exists in a **prior** conversation turn. Same-turn delivery is insufficient.

**Solution:** Expand the MCP server `instructions` field (`app.py` → `FastMCP(instructions=...)`) to include formatting guidance. The MCP `instructions` field loads during the `initialize` handshake, before any tool calls. Claude Code injects it into the system context as prior context at session start — exactly the condition that makes formatting work. The skill prompt reinforces on the same turn; the instructions field primes on session start.

**Validation:** Fresh session, `/who` as first command, no prior biff conversation. Output rendered verbatim with unicode characters, no boxes. Tested 2026-02-16.

### Prior Approaches Tried (2026-02-16)

| Attempt | Mechanism | Outcome |
|---------|-----------|---------|
| v1 | Skill prompt: "Emit the full session table. Do not add commentary or code fences." | LLM reformats as markdown table with boxes |
| v2 | Skill prompt: "emit the tool output exactly as returned — character for character" | LLM still adds boxes |
| v3 | Skill prompt: added "Do not ... convert to markdown tables, or add boxes around the output." | LLM still adds boxes after reload+clear |
| v4 | Skill prompt: added "including the leading ▶ unicode character" | LLM still drops ▶ in some sessions |
| **v5** | **MCP `instructions` field with formatting guidance (prior-context delivery)** | **Works — verbatim output in fresh sessions** |

**What did NOT work:** Iterating on skill prompt wording. The delivery mechanism (same-turn) was the problem, not the words.

**What did work:** Moving formatting guidance to a mechanism that loads before the first tool call (MCP server `instructions` field).

### Rejected Approach: Collapsing to updatedMCPToolOutput Only

Attempted 2026-02-16 — putting full data in `updatedMCPToolOutput` and telling the model to emit nothing (matching `/write` pattern). **Rolled back immediately.** This changes the display architecture for data-emitting commands and was attempted without consulting prior design decisions or logging. The summary-in-panel + full-data-via-additionalContext split was deliberate.

### Last Verified: 2026-03-17

All three assumptions re-verified against Claude Code v2.1.76:

1. **Truncation is by design.** `updatedMCPToolOutput` still truncates
   multi-line content behind Ctrl+O expansion. GitHub issue
   [#2638](https://github.com/anthropics/claude-code/issues/2638)
   (Truncated MCP Tool Responses) was closed NOT_PLANNED — Anthropic
   considers Ctrl+O the intended UX. No new display field exists.

2. **`additionalContext` still works.** v2.1.58 *expanded* the field to
   PreToolUse hooks. No deprecation signal.

3. **Disk persistence (v2.1.2) does not help.** Large tool outputs are
   now persisted to disk instead of being truncated in model context.
   This applies to the *model's* view of tool results, not the UI
   panel. Biff output is <1KB — well under the 50K persistence
   threshold. Even if it were larger, the model would need to `Read`
   the file (another round-trip), not display it directly.

**Latency cost remains bounded.** Only 4 of 13 tools pay the LLM → MCP
→ LLM round-trip (`/who`, `/finger`, `/read`, `/last`). The other 9
use single-channel `updatedMCPToolOutput` with no model output.

---

## DES-002: Session Key Format

**Date:** 2026-02-16
**Status:** SETTLED
**Topic:** How sessions are identified

### Design

Session keys are composite `{user}:{tty}` strings. TTY is an 8-char hex random ID generated at server startup. This is the fundamental identifier throughout the stack — relay, storage, tools, tests.

- Broadcast: `/write @user` — delivers to all sessions of that user
- Targeted: `/write @user:tty` — delivers to one session
- Per-TTY inboxes: `inbox-{user}-{tty}.jsonl` (local) / NATS subjects per session

### Why

Supports multiple concurrent sessions per user (human + agents in same repo). The TTY metaphor maps cleanly to the Unix communication vocabulary.

### Rejected Alternative: Connection Port as TTY

The biff-2lc spike description proposed using the OS ephemeral port (NATS client connection port) as a natural TTY identifier. This was rejected in favor of an 8-char random hex ID generated by `secrets.token_hex(4)` at server startup.

**Why port was rejected:** Ports are transient OS resources, not stable identifiers. They change on reconnect, are not human-readable, and leak implementation details. A random hex ID is stable for the server lifetime, short enough to type in `/write @user:abc123de`, and decoupled from transport.

---

## DES-003: MCP Transport — stdio for Claude Code

**Superseded:** the Claude Code MCP server is `biff mcp`; the `biff serve` command named here was removed (PR 699, PL-1670 part 3); see DES-103.

**Date:** 2026-02-13
**Status:** SETTLED
**Topic:** Which MCP transport to use for Claude Code integration

### Design

Use **stdio transport** for the Claude Code MCP server. The `biff serve` command spawns as a subprocess with JSON-RPC over stdin/stdout.

### Spike Findings (biff-6k7)

The initial spike tested two questions:

1. **MCP notifications for push messages:** Do `notifications/message` render in Claude Code? **No.** Silently dropped (Claude Code issue #3174, closed not-planned).
2. **Subprocess handoff for /talk:** Can an MCP tool spawn an interactive PTY? **No.** stdio transport reserves stdout for JSON-RPC.

The spike then validated HTTP/SSE transport as an alternative and found `tools/list_changed` works over SSE — Claude Code re-reads the tool list when notified.

### Why stdio Won

Despite the spike recommending HTTP, stdio was adopted because:

- Claude Code's `claude mcp add` natively manages stdio servers (spawn, restart, lifecycle).
- HTTP requires the user to manage a long-running background process independently.
- The `tools/list_changed` notification works over stdio too — FastMCP sends it when tools are re-registered.
- The "push notification" use case (unread message alerts) was solved by **dynamic tool descriptions** + **status line file polling** instead of MCP notifications.

### Rejected: HTTP/SSE Transport

HTTP transport works technically but adds operational complexity: the user must start/stop the server, handle port conflicts, and ensure it runs before Claude Code connects. stdio eliminates this entirely.

---

## DES-004: Push Notifications — Dynamic Tool Descriptions + Status Line

**Date:** 2026-02-13
**Status:** SETTLED
**Topic:** How biff delivers "you have unread messages" without MCP push notification support

### The Constraint

MCP has **no push notification mechanism** that renders in Claude Code. The spike (biff-6k7) proved `notifications/message` is silently dropped (Claude Code issue #3174, closed not-planned). There is no way to push a visible alert to the user or the model from a background event.

### Design

Three complementary mechanisms work together:

1. **Dynamic tool description** — The `read_messages` tool description is mutated in-place to include the unread count and preview: `"Check messages (2 unread: @kai about auth, @eric about lunch). Marks all as read."` When the description changes, a `notifications/tools/list_changed` notification tells Claude Code to re-read the tool list. The model then sees the updated description and can proactively mention unread messages.

2. **Belt-and-suspenders notification firing** — `tools/list_changed` must be sent through two different code paths because MCP tool handlers and background tasks have different access to the session:
   - **Belt path** (inside a tool handler): `get_context()` returns the FastMCP Context. Call `ctx._queue_tool_list_changed()` to piggyback the notification on the tool response. Also captures `ctx.session` for the suspenders path.
   - **Suspenders path** (background poller): No request context exists. Uses the stored `ServerSession` reference captured from the last tool call. Calls `session.send_tool_list_changed()` directly. Best-effort — failures are logged, never raised.

3. **Status line file** — Background poller writes unread count to `~/.punt-labs/biff/unread/{repo-name}.json`. Claude Code's status line script (a shell command in `~/.claude/settings.json`) reads and displays it. This is the **human-visible** channel.

### Background Poller (`poll_inbox`)

Runs as an `asyncio.Task` for the lifetime of the MCP server (started in `app.py` lifespan). Polls the relay every 2 seconds. On count change, calls `refresh_read_messages()` which mutates the tool description and fires the notification.

The poller exists because messages can arrive at any time, but `tools/list_changed` can only be sent when the server has a session. The session reference is captured from the first tool call (belt path) and reused by the poller (suspenders path) thereafter.

### Why Three Mechanisms

| Mechanism | Audience | Trigger | Latency |
|-----------|----------|---------|---------|
| Dynamic tool description | Model | Every tool call + background poll | 0-2s |
| `tools/list_changed` notification | Model (via Claude Code refresh) | On description change | 0-2s |
| Status line file | Human | Background poll | 0-2s |

- The model cannot read the status line.
- The human cannot see tool descriptions without expanding them.
- Neither channel alone is sufficient. All three are needed.

### Spike Validation (biff-czx)

The spike validated end-to-end: `simulate_message` → remove/re-register tool → `tools/list_changed` → Claude Code refreshes → updated description visible to Claude.

### Key Bug Fixed (biff-10u)

The description mutation initially did **not** fire `tools/list_changed`. The tool description changed silently — Claude never re-read the tool list and never saw the updated count. Fixed in PR #21 by adding both notification paths. This was a subtle bug: the description was correct but invisible.

---

## DES-005: Command Vocabulary — Unix Ancestors

**Date:** 2026-02-15
**Status:** SETTLED
**Topic:** Mapping biff commands to their BSD/Unix ancestors

### Design

| MCP Tool | Slash Command | Unix Ancestor | Semantics |
|----------|---------------|---------------|-----------|
| `write` | `/write @user msg` | `write(1)` | Send a message |
| `read_messages` | `/read` | `from(1)` / `mail(1)` | Check inbox |
| `mesg` | `/mesg y` / `/mesg n` | `mesg(1)` | Control message reception |
| `finger` | `/finger @user` | `finger(1)` | Check user status |
| `who` | `/who` | `who(1)` / `w(1)` | List active sessions |
| `plan` | `/plan "msg"` | `.plan` file | Set working status |
| `wall` | `/wall msg` | `wall(1)` | Team broadcast |

### Prior Names (Renamed)

| Original | Renamed To | Why |
|----------|-----------|-----|
| `send_message` | `write` | `write(1)` is the Unix message-sending command |
| `biff` (on/off) | `mesg` | `mesg(1)` controls reception; `biff(1)` is mail notification (the product name) |
| `check_messages` | `read_messages` | Aligns with the read/inbox metaphor |
| `/on`, `/off` | `/mesg y`, `/mesg n` | BSD `mesg(1)` uses `y`/`n`, not `on`/`off` |

Implemented in biff-faz. Commit `3101515` (replace /on /off with /mesg y|n), PR #31 (full vocabulary alignment).

---

## DES-006: Relay Protocol — Local and NATS

**Date:** 2026-02-14
**Status:** SETTLED
**Topic:** How biff abstracts messaging and presence backends

### Design

`Relay` is a Python Protocol with two implementations:

1. **LocalRelay** — Filesystem-based. JSONL inboxes in `{data_dir}/`. JSON session files. Works out of the box with no infrastructure. Repo-scoped by directory path.
2. **NatsRelay** — NATS KV for sessions/presence, JetStream for messaging. Requires a NATS server. Enables cross-machine communication.

Selection is automatic, driven by `config.relay_url` (`.punt-labs/biff/config.yaml` + `config.local.yaml`, per DES-037 — not a `.biff` file, which was removed in v1.13.1): set, use NatsRelay; unset, use LocalRelay. An unset `relay_url` is the default: DES-090 removed the fallback that filled in the bundled demo relay, so a repo with no relay configured uses LocalRelay, and the demo relay is the opt-in `relay: {type: demo}`.

### Message Semantics: POP (Read-Once)

Messages use POP semantics — read once, then deleted. NATS JetStream consumer with ack-and-delete. LocalRelay reads and truncates the JSONL file. No message history, no threads, no channels.

### Why POP

- Matches Unix `write(1)` / `mail(1)` — messages are ephemeral notifications, not a chat log.
- Simpler storage model — no pagination, no search, no retention policy.
- Privacy by default — messages don't persist after reading.

---

## DES-007: NATS Namespace Scoping

**Date:** 2026-02-16
**Status:** SETTLED
**Topic:** Isolating NATS resources per repository

### Design

All NATS resources include the repo name:

- KV bucket: `biff-{repo}-sessions`
- Stream: `BIFF_{repo}_INBOX`
- Subject prefix: `biff.{repo}.inbox`
- Client name: `biff-{repo}-{user}`

Repo name comes from `sanitize_repo_name(repo_root.name)` — alphanumeric, dash, underscore only. Fallback: `_default` when not in a git repo.

### Why

A single NATS server serves multiple repos (the normal deployment). Without scoping, sessions/messages/presence bleed across repo boundaries. LocalRelay was already scoped by directory path; NATS was not. Fixed in PR #33 (biff-jfu).

### Migration

No migration. Sessions rebuild on next heartbeat. Orphaned NATS resources (old `biff-sessions` bucket, `BIFF_INBOX` stream) expire via TTL or are manually purged. Acceptable pre-1.0.

### DES-007a: Slug-Based Namespace (2026-02-17)

**Problem:** `repo_root.name` is not globally unique. `punt-labs/biff` and `someone/biff` both resolve to `biff`, sharing sessions and messages on the demo relay.

**Fix:** Derive the namespace from `owner/repo` (git remote origin) instead of the bare directory name.

- `get_repo_slug(repo_root)` runs `git remote get-url origin` and parses the SSH or HTTPS URL to extract `owner/repo`.
- `_parse_repo_slug(url)` handles both `git@github.com:owner/repo.git` and `https://github.com/owner/repo.git`.
- `_parse_repo_slug(url)` handles scp-style SSH, `ssh://` scheme (with optional port), and HTTPS URLs.
- `sanitize_repo_name` gains `/` → `__` (double underscore) mapping. The double underscore is collision-resistant: `a_b/c` → `a_b__c` vs `a/b_c` → `a__b_c`.
- `load_config` prefers the slug; falls back to `repo_root.name` when no remote exists (local-only repos have no shared namespace collision risk).

**Examples:**

- `punt-labs/biff` → `punt-labs__biff`
- `punt-labs/socket.io` → `punt-labs__socket-io`

**Migration:** Same stance as DES-007 — sessions rebuild on next heartbeat (120s TTL), messages are consumed on read. Orphaned bare-name resources expire. Acceptable pre-1.0.

---

## DES-008: Long-Lived Sessions with Idle Time

**Date:** 2026-02-15
**Status:** SETTLED
**Topic:** Session persistence and the meaning of "active"

### Design

Sessions persist for **30 days** (NATS KV TTL: 2,592,000s). The `/who` command shows an **IDLE column** instead of filtering out "stale" sessions.

```text
▶  NAME       S   IDLE  PLAN
   @kai       +     0m  fixing auth
   @eric      -     3h  reviewing PR #42
```

Every biff tool call is a heartbeat — `update_current_session()` refreshes `last_active` before reading sessions.

### Prior Design (Rejected)

Sessions had aggressive TTLs: NATS KV 300s, application filter 120s. A user who hadn't called a biff tool in 2 minutes vanished from `/who`. `/finger` said "Never logged in" for known users with stale sessions. This made plan data inaccessible — the core bug in biff-a7p.

### Why 30 Days

- Unix `finger` read `.plan` from disk regardless of login state. Plans should persist.
- Users don't call biff tools every 2 minutes. Aggressive TTLs made everyone look offline.
- 30 days is long enough to never matter in practice, short enough for NATS to garbage-collect abandoned sessions.

---

## DES-009: Identity — GitHub Login

> **Authorship identity: see DES-094 (2026-11-26).** This ADR remains the authority for display
> names. Keys and owner attestation decide authorship. See `docs/design/trust-model.md`.

**Date:** 2026-02-15
**Status:** SETTLED
**Topic:** How biff determines the user's identity

### Design

Primary identity is the GitHub login, resolved via `gh api user --jq .login`. Resolution chain:

1. CLI `--user` override
2. GitHub login (via `gh` CLI, which uses stored OAuth token)
3. OS username (fallback)

The `GitHubIdentity` dataclass resolves both `login` and `display_name` in a single API call. Display name propagates to `UserSession` and appears in `/finger` output.

### Prior Design (Rejected)

Original design used `git config biff.user` as primary identity, with a `biff init` command that offered to persist to git config. Rejected because:

- A git config key is an extra setup step that users forget.
- GitHub login is the natural identity for a git-based communication tool.
- `gh auth` is already required for biff's other features.

---

## DES-010: Plugin Naming

**Date:** 2026-02-15
**Status:** SETTLED
**Topic:** Plugin name and command prefix in Claude Code

### Design

Plugin name: `biff`. Commands appear as `/biff:who`, `/biff:finger`, etc. Standalone short-form aliases (`/who`, `/finger`) are installed when no conflicts exist.

### Prior Name (Renamed)

Originally `biff-commands`. Changed because `/help` output was noisy — every line repeated "biff-commands" twice (once in path, once as prefix). Shortened to `biff` in PR #30 (biff-a68).

The `/biff:biff on|off` command (awkward after rename) was split into `/mesg y` and `/mesg n`.

---

## DES-011: Status Line — Per-Session Unread Counts via PPID

**Superseded:** the `biff serve` processes in the process trees below are now `biff mcp`; the `biff serve` command was removed (PR 699, PL-1670 part 3); see DES-103.

**Date:** 2026-02-15 (revised 2026-02-17, 2026-02-22)
**Status:** DEPRECATED — superseded by DES-064. The process-tree walk this ADR
introduced to key per-session state is retired in favor of harness-declared
caller identity (`{session_id, agent_id}` on the call). Kept as history.
**Topic:** How unread message counts appear in Claude Code's status bar

### Design

Each biff MCP server writes its unread state to `~/.punt-labs/biff/unread/{key}.json`, where `key` is the topmost `claude` ancestor PID found by walking the process tree (`find_session_key()` in `src/biff/session_key.py`). The status line script reads the same path using the same function.

**Why this works:** Both the MCP server and the statusline command are descendants of the same root Claude Code process. Walking up the process tree to the topmost `claude` ancestor gives both a stable key regardless of intermediate child processes.

```text
Claude Code (PID 19147)
├── biff statusline                (status line, walks up → 19147)
└── claude (PID 57369, MCP manager)
    └── biff serve --transport stdio   (MCP server, walks up → 19147)
```

Falls back to `os.getppid()` when no `claude` ancestor exists (e.g. manual invocation, test environments).

The unread file contains user, repo, count, TTY name, and preview:

```json
{"user": "kai", "repo": "biff", "count": 2, "tty_name": "tty1", "preview": "@eric about auth"}
```

The status line renders: `kai:tty1(2)` (bold yellow when count > 0, plain `biff` when zero). The display uses the username as the primary label (useful for orientation across many tabs) and the TTY name for session identity.

The MCP server auto-assigns a `ttyN` name on startup (same sequential logic as the `/tty` tool), so the status bar always has session identity. Users can override via `/tty custom-name`.

The MCP server is registered **globally** in `~/.claude.json` (not per-project `.mcp.json`) so biff runs in every session and can update counts regardless of which project is open.

### `/mesg n` Suppression

When `biff_enabled=false` (set by `/mesg n`), the status line shows `user:tty(n)` instead of the actual unread count. This is purely visual — the mailbox continues to accumulate messages. `/mesg y` restores the real count immediately. The `biff_enabled` flag is persisted in the PPID-keyed unread JSON and read by the status line process.

### Cleanup

The MCP server deletes its PPID-keyed unread file in the lifespan `finally` block on shutdown. This prevents stale files from accumulating when sessions end.

### DES-011a: Ancestor Walk (2026-02-22)

**Status:** DEPRECATED — superseded by DES-064 (process-tree inference retired).

**New evidence:** Claude Code now interposes an intermediate child process between the main process and MCP servers. The direct-parent PPID assumption from DES-011 no longer holds:

```text
57369 (claude, MCP manager)   ← MCP server parent (os.getppid() = 57369)
├── biff serve (prod)
└── biff serve (dev)
```

The statusline is spawned from a different level, so `os.getppid()` returns a different PID. MCP server writes to `57369.json`; statusline looks for a different PID — file not found, status bar shows bare `biff`.

**Fix:** `find_session_key()` in `src/biff/session_key.py` runs a single `ps -eo pid=,ppid=,comm=` call, parses the full process table into a dict, and walks upward from the current PID to find the topmost ancestor whose `comm` basename is `claude`. Both MCP server and statusline converge on the same root Claude Code PID regardless of intermediate processes.

- Safety bounded to 10 levels (process trees are shallow)
- Result cached per process lifetime (the ancestor PID never changes)
- Falls back to `os.getppid()` if `ps` fails or no `claude` ancestor found

**Verified (2026-02-22):** Live process tree shows `find_session_key()` returns 57369 (the claude process) while `os.getppid()` returns 67618 (a transient shell). Status bar correctly shows `jmf-pobox:tty5(0)` instead of bare `biff`.

### Prior Verification (2026-02-17)

Instrumented both the MCP server and status line to log their PPIDs. Confirmed match under the original direct-child model:

| Claude PID | MCP Server PPID | Status Line PPID | Match |
|-----------|----------------|-----------------|-------|
| 10869 | 10869 | 10869 | ✓ |
| 30757 | 30757 | 30757 | ✓ |

This verification is no longer sufficient — Claude Code's process tree changed after this test. DES-011a addresses the new topology.

Claude Code sends rich session JSON to the status line via stdin (including `session_id`, `cwd`, `session_name`), but this data is not available to the MCP server. The process tree walk is the only shared identifier between the two descendant processes.

### Prior Design: Per-Repo Files (Superseded)

The original design used `~/.punt-labs/biff/unread/{repo-name}.json` with the status line scanning all files. This had three problems:

1. **Multiple sessions stomped each other.** All MCP servers for the same repo wrote to the same file — last writer wins.
2. **No TTY identity.** The status line couldn't show which session had unread messages.
3. **Stale files accumulated.** No cleanup mechanism for dead servers' unread files.

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Env var from Claude Code | Rejected at the time (2026-02-15) — Claude Code did not yet expose `session_id` as an env var. **Stale as of Claude Code 2.1.234**: `CLAUDE_PID`/`CLAUDE_CODE_SESSION_ID` are now set directly on every hook and MCP server subprocess. Not usable for the statusline's cross-process discovery problem (see DES-011b), but DES-058 uses `CLAUDE_PID` to fix a different, later-discovered bug in the session-key routing path. |
| MCP initialize handshake | `clientInfo` contains only `name` and `version`, no session identity |
| Scan all per-TTY files | Status line wouldn't know which file is "mine" — showing all TTYs is noisy and unusable |
| Session ID from stdin JSON | Available to the status line but not to the MCP server — no way to agree on a file key |

### DES-011b: Local Plugin Process Tree Divergence (2026-02-25)

**Status:** DEPRECATED — superseded by DES-064. This divergence is an artifact
of inferring identity from the process tree; a harness-declared caller removes
the shared-ancestor assumption entirely. Kept as history.

**New evidence:** The ancestor walk from DES-011a assumes the MCP server and status line are both descendants of the same `claude` process. This holds for **marketplace plugins** but breaks for **local plugins** installed via `biff install`.

**Marketplace plugin** — MCP server is a direct child of the session's `claude`:

```text
37600 (claude)                ← session UI + MCP manager (SAME process)
├── 37609 (biff serve)        ← MCP server: find_session_key() → 37600
├── 37859 (quarry serve)
├── /bin/zsh                  ← shells, status line: find_session_key() → 37600
└── ...                       ✓ CONVERGE on 37600
```

**Local plugin** — Claude Code spawns a separate `claude` process for local plugin MCP servers:

```text
81802 (-zsh)
├── 30234 (claude)            ← session UI, runs status line
│   ├── /bin/zsh              ← find_session_key() → 30234
│   ├── quarry serve
│   └── sourcekit-lsp
│
97746 (-zsh)
└── 27528 (claude)            ← separate MCP manager for local plugins
    └── 27538 (biff serve)    ← find_session_key() → 27528
                              ✗ DIVERGE: 30234 ≠ 27528
```

Biff writes to `27528.json`; status line looks for `30234.json`. File not found, status bar shows bare `biff`.

**Verified (2026-02-25):** Single session, all other sessions closed. Confirmed with live process tree walks from both sides. Uninstalling local plugin and installing marketplace version immediately fixed the status line — both sides converged on the same `claude` PID.

**Root cause:** Claude Code runs local plugin MCP servers under a separate `claude` process tree, not under the session's own `claude`. This is an architectural difference in how Claude Code manages local vs marketplace plugins. The ancestor walk cannot bridge two disjoint process trees.

**Impact:** The `biff install` local development workflow produces a broken status line. Marketplace installs work correctly. This means:

1. **Production users** (marketplace install) are unaffected
2. **Developers** testing local changes see bare `biff` instead of `user:tty(N)`
3. The dev/prod isolation strategy (`biff-dev` name) needs a different approach to status line testing

**Status:** OPEN — no fix yet. Potential approaches:

| Approach | Trade-off |
|----------|-----------|
| Write unread file keyed by session_key from NATS (not PID) | Status line can't resolve NATS session key without MCP call |
| MCP server writes PID mapping file on startup | Extra file, cleanup needed |
| Status line scans all unread files, picks freshest for this repo | Returns to the multi-session stomping problem from DES-011 |
| Accept marketplace-only status line during dev | Limits dev testing fidelity |

---

## DES-012: Config File — .biff TOML

**Date:** 2026-02-14
**Status:** SUPERSEDED by DES-037 — `.biff` was removed in v1.13.1 (see CHANGELOG.md); current config is `.punt-labs/biff/config.yaml` + `config.local.yaml`
**Topic:** Per-repo configuration format (historical)

### Design

`.biff` file in repo root. TOML format. Contains:

- `relay_url` — NATS server URL (omit for local relay)
- `relay_auth_jwt` / `relay_auth_nkey` — NATS credentials
- `team` — list of usernames on this project
- Identity is resolved separately (DES-009), not stored in `.biff`.

### Why TOML

- Standard for Python tooling (`pyproject.toml`).
- Simpler than YAML for flat key-value config.
- `.biff` is a short, recognizable filename matching the product name.

---

## DES-013: Per-User Mailbox for Broadcast Messages

**Date:** 2026-02-16
**Status:** SETTLED
**Topic:** Fixing broadcast message delivery broken by multi-TTY sessions (PR #35)

### Problem

PR #35 introduced multi-TTY sessions (`{user}:{tty}` keys). This broke broadcast messaging in three ways:

1. **No offline delivery.** Broadcast `/write @user` looked up active sessions and dropped silently if none existed.
2. **Message duplication.** Each active session received its own copy — N sessions meant N copies of the same message.
3. **Orphaned messages.** Unread copies stranded in per-TTY inboxes when sessions exited.

### Design

Two mailbox types per user:

| Mailbox | File / Subject | Written By | Semantics |
|---------|---------------|------------|-----------|
| **User mailbox** | `userinbox-{user}.jsonl` / `biff.{repo}.inbox.{user}` | Broadcast `/write @user` | POP: first reader consumes |
| **TTY mailbox** | `inbox-{user}-{tty}.jsonl` / `biff.{repo}.inbox.{user}.{tty}` | Targeted `/write @user:tty` | POP: session-specific |

**Delivery rules:**

- Broadcast (`to_user` without `:`) → write to user mailbox. No session lookup. Persists offline.
- Targeted (`to_user` with `:`) → write to TTY mailbox. Same as before.

**Read rules:**

- `/read` merges both inboxes, sorted by timestamp.
- POP semantics apply independently to each mailbox.
- First session to `/read` consumes broadcast messages; other sessions see nothing.

### NATS Subject Safety

The user-level subject `biff.{repo}.inbox.{user}` (3 tokens) is distinct from the TTY-level subject `biff.{repo}.inbox.{user}.{tty}` (4 tokens). NATS exact-match filtering on the 3-token subject does not consume 4-token messages. The existing stream filter `biff.{repo}.inbox.>` covers both without config changes.

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Keep fan-out, add offline queue | Two storage paths for the same message type; complexity for no benefit |
| Single user-level inbox for everything | Breaks targeted delivery semantics; `/write @user:tty` must only go to one session |
| Dedup at read time | Doesn't solve offline delivery; adds read-time complexity |

### Backward Compatibility

- Existing `inbox-{user}-{tty}.jsonl` files remain valid for targeted delivery.
- Old broadcast copies already in per-TTY inboxes will still be read normally.
- No migration needed.
- NATS stream config unchanged (`biff.{repo}.inbox.>` covers both).

## DES-014: Column-Constrained Table Formatter

**Date:** 2026-02-23
**Status:** SETTLED
**Topic:** Shared 80-column table formatter for all tool output

### Problem

Tool output (`/who`, `/last`, `/read`) used ad-hoc formatting that broke when content — especially the PLAN column — exceeded terminal width. Long plans pushed columns off-screen or created ragged output. Each tool implemented its own formatting logic, duplicating alignment and header code.

### Design

One shared formatter in `_formatting.py` with two primitives:

- **`ColumnSpec`** — frozen dataclass defining header, min width, alignment, and whether the column is fixed or variable.
- **`format_table(specs, rows)`** — renders a constrained-width table with `▶` header prefix and `   ` row prefix (3-char indent).

**Layout algorithm:**

1. Fixed columns grow to fit their content (max of header, min_width, content).
2. Exactly one column per table is marked `fixed=False` (the variable column).
3. The variable column receives the remaining width budget: `80 - prefix - fixed_total - separators`.
4. Variable content that exceeds its budget wraps via `textwrap.wrap()`. Continuation lines indent to the variable column's start offset.

**80-character hard limit.** Biff output is consumed by LLMs in Claude Code, not resizable terminals. 80 columns is the product decision — wide enough for useful data, narrow enough to avoid context waste.

**ANSI awareness.** `visible_width()` strips ANSI escape sequences before measuring, so colored output doesn't inflate column widths.

**DIR truncation.** `last_component()` extracts the final path component (`/Users/kai/biff` → `biff`) to save horizontal space in the DIR column.

### Migration

All three tool modules migrated to shared formatter:

| Tool | Specs constant | Variable column |
|------|---------------|-----------------|
| `/who` | `_WHO_SPECS` | PLAN |
| `/last` | `_LAST_SPECS` | DURATION |
| `/read` | `_READ_SPECS` | MESSAGE |

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Per-tool formatters | Duplicates alignment logic; bug fixes must be applied N times |
| Dynamic terminal width detection | LLM consumers have no terminal; fixed width is the correct abstraction |
| Multiple variable columns | Ambiguous budget allocation; one variable column keeps the algorithm simple and predictable |
| Truncation instead of wrapping | Loses information; wrapping preserves full content while constraining width |

## DES-015: Count-Only Unread Summary — Eliminate Poller Consumers

**Date:** 2026-02-23
**Status:** SETTLED
**Topic:** Removing message preview from unread summaries to eliminate steady-state consumers

### Problem

The background poller calls `get_unread_summary()` every 2 seconds. On `NatsRelay`, this used `_peek_subject()` to read actual message bodies and build a preview string (e.g., `"@kai about auth, @eric about lunch"`). Each peek created a durable consumer — 2 per active user (TTY inbox + user inbox). These were the last remaining consumers in the steady-state footprint after the delete-after-use fix on `fetch()`.

### Evidence

The preview was consumed in exactly **one place**: the `read_messages` tool description:

```text
Check messages (2 unread: @kai about auth, @eric about lunch). Marks all as read.
```

The status line does **not** use the preview — `statusline.py` has zero references to it. The `SessionUnread` dataclass omits the field. The unread JSON file wrote the preview but nothing read it.

### Design

Eliminate `_peek_subject()` and `build_unread_summary()`. The `UnreadSummary` model becomes count-only. `get_unread_summary()` uses `stream_info()` for counts (zero consumers) and returns `UnreadSummary(count=total)`.

Tool description becomes: `"Check messages (2 unread). Marks all as read."`

Steady-state consumer footprint drops to **zero per user**.

### Why This Is Sufficient

- `"N unread"` is sufficient signal — the count change triggers `tools/list_changed`, Claude sees the updated description, and proactively mentions it.
- When the user calls `/read`, they see the full messages with sender and body. The preview in the description was never the primary read path.
- The preview was never visible to humans (status line ignores it).

### Impact

| Metric | Before | After |
|--------|--------|-------|
| Steady-state consumers per user | 2 (poller peek) | 0 |
| Max concurrent users (500 limit) | ~250 | Unlimited by consumers |
| Poller operations | `stream_info` + `_peek_subject` | `stream_info` only |

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Cache preview, reduce peek frequency | Still creates consumers; complexity for diminishing returns |
| Use stream direct-get API | Not available in nats.py client; would still require consumer-like operations |
| Keep preview on LocalRelay only | Inconsistent behavior across relays; dead code on the dominant deployment path |

## DES-016: Shared NATS Streams — Encryption-Aware Design

> **Superseded in part by DES-094 (2026-11-26).** The encryption extension points here are replaced by NIP-17 end-to-end encrypted
> direct messages and talk, and signed events. The stream consolidation stands.
> See `docs/design/trust-model.md`.

**Date:** 2026-02-24
**Status:** SETTLED
**Topic:** Consolidating per-repo NATS streams into shared infrastructure with extension points for E2E encryption (biff-lff)

### Problem

Per-repo NATS streams (DES-007) create 3 JetStream streams per repository:

| Resource | Name Pattern | Type |
|----------|-------------|------|
| Inbox stream | `biff-{repo}-inbox` | JetStream WORK_QUEUE |
| Sessions KV bucket | `biff-{repo}-sessions` | KV (internally `KV_biff-{repo}-sessions` stream) |
| Wtmp stream | `biff-{repo}-wtmp` | JetStream LIMITS |

Synadia Cloud R1 accounts are limited to 25 streams. At 3 per repo: **8 repos max**. This is fatal for any team working across more than a dozen projects.

Separately, the prfaq commits to E2E encryption (biff-lff) as a launch requirement. Encryption needs: public key distribution (via the same KV bucket being restructured), a team shared key slot, and a message envelope format that receivers can distinguish from plaintext. Designing shared streams without considering encryption means a second breaking migration when encryption ships.

### Design

Consolidate to 3 shared streams with subject-based repo isolation. Reserve KV key namespaces and model fields for encryption.

**Shared resource names:**

| Resource | Current (per-repo) | New (shared) |
|----------|-------------------|-------------|
| Inbox stream | `biff-{repo}-inbox` | `biff-inbox` |
| Sessions KV | `biff-{repo}-sessions` | `biff-sessions` |
| Wtmp stream | `biff-{repo}-wtmp` | `biff-wtmp` |

**Stream count: 3 total regardless of repo count** (down from 3N). At 25-stream limit, this leaves 22 streams for other JetStream usage.

**Subject structure — unchanged:**

```text
biff.{repo}.inbox.{user}          # broadcast delivery (3 tokens)
biff.{repo}.inbox.{user}.{tty}    # targeted delivery (4 tokens)
biff.{repo}.wtmp.{user}           # session event log
```

The repo token is already present in every subject. Routing isolation is encoded in the subject hierarchy, not the stream name. Moving the repo discriminator out of the stream name and into subject filtering is the entire change.

**Stream subject filters:**

| Stream | Filter | Rationale |
|--------|--------|-----------|
| `biff-inbox` | `biff.*.inbox.>` | `*` matches exactly one token (the repo). Mutually exclusive with wtmp subjects. |
| `biff-wtmp` | `biff.*.wtmp.>` | Same pattern. `inbox` and `wtmp` are distinct second-level tokens — no overlap. |

Using `biff.*.inbox.>` (narrow) rather than `biff.>` (broad). Two streams cannot both claim the same subject in NATS. Narrow filters partition the namespace cleanly and prevent the inbox stream from accidentally capturing wtmp subjects or future subject trees.

### KV Key Namespace

The shared `biff-sessions` KV bucket holds data for all repos. Keys must be repo-prefixed to avoid collisions.

**Key format:**

| Purpose | Key Pattern | Example |
|---------|-------------|---------|
| Session presence | `{repo}.{user}.{tty}` | `punt-labs__biff.kai.a1b2c3d4` |
| Wall broadcast | `{repo}.wall` | `punt-labs__biff.wall` |
| *Reserved: public keys* | `{repo}.key.{user}` | `punt-labs__biff.key.kai` |
| *Reserved: team key* | `{repo}.team-key` | `punt-labs__biff.team-key` |

The `key.{user}` and `team-key` namespaces are reserved for biff-lff. They are documented here so that the encryption implementation drops into reserved slots without a KV schema migration.

**`get_sessions()` filtering:** The KV stream's internal subject format is `$KV.biff-sessions.{key}`. To query only one repo's sessions, use `subjects_filter=$KV.biff-sessions.{repo}.>`. This returns all keys starting with the repo prefix (sessions, wall, and eventually keys). The caller strips the prefix and parses the remainder. Non-session keys (`wall`, `key.*`, `team-key`) are distinguished by structure and skipped.

### Consumer Name Scoping

WORK_QUEUE retention allows one consumer per filter subject. In a shared stream, consumer names must include the repo to avoid collisions between repos with the same username.

| Consumer | Current | New |
|----------|---------|-----|
| TTY inbox fetch | `inbox-{user}-{tty}` | `{repo}-inbox-{user}-{tty}` |
| User inbox fetch | `userinbox-{user}` | `{repo}-userinbox-{user}` |
| Wtmp peek | `wtmp-peek-{name}` | `{repo}-wtmp-peek-{uuid}` — UUID suffix avoids collision between concurrent sessions of the same user |

Consumer name length limit is 256 characters. With repo slugs like `punt-labs__biff` (16 chars) plus user/tty, the combined name is well within limits.

### Encryption Extension Points

These are not implemented in DES-016. They are design reservations that biff-lff will fill.

**Dropped 2026-12-08.** The NaCl end-to-end encryption these fields reserved
(PL-269) was cancelled on 2026-11-26. Its replacement, DES-094 trust wave (b),
carries direct messages as NIP-17 gift-wrapped Nostr events signed with
secp256k1 keys, so its keys and ciphertext travel inside the event and none of
these fields would be filled. The five fields below were removed from `Message`
and `UserSession`. A message or session written by an older biff that still
carries them loads unchanged: neither model forbids unknown fields.

Rejected: keeping the fields until trust wave (b) ships. That wave is a
breaking change that defines its own message format, so it would remove or
replace them anyway; until then they are wire fields nothing writes or reads.

**1. `UserSession.public_key` field:**

```python
public_key: str = ""  # Base64-encoded Curve25519 public key; empty = no encryption
```

Default empty string. Zero behavior change. The session KV entry already carries presence data; adding the public key means one KV read reveals both presence and key material. When lff ships, senders look up the recipient's public key from their session to encrypt with NaCl Box.

**2. `Message` encryption envelope:**

```python
encrypted: bool = False  # True when body contains ciphertext
nonce: str = ""  # Base64-encoded 24-byte nonce
sender_pubkey: str = ""  # Base64-encoded Curve25519 public key
encryption_mode: str = ""  # "box" | "secretbox" | ""
```

All default to empty/false. Existing clients produce `encrypted=False` messages. When lff ships, encrypted messages set `encrypted=True` and populate the envelope. Receivers that see `encrypted=True` but lack decryption capability skip the message gracefully instead of crashing on `ValidationError`.

The relay never inspects `body` — it publishes `message.model_dump_json().encode()` as opaque bytes (line 377 of `nats_relay.py`). Encryption changes what goes *into* the body, not how the relay routes it.

**3. KV key reservations:**

- `{repo}.key.{user}` — public key (32 bytes Curve25519, base64 = 44 chars)
- `{repo}.team-key` — team symmetric key (encrypted per-member, NaCl Box wrapped)

These are documented above in the key namespace table.

### Why Encryption-Aware

The code reviewer's position — that encryption only changes the message payload and is therefore decoupled from stream architecture — is technically correct about code paths. But it misses the product reality:

1. **The shared relay carries plaintext by default.** Consolidating from per-repo to shared streams makes this worse: all repos' plaintext messages flow through a single pipe. E2E encryption is the mechanism that makes shared infrastructure acceptable for a communication tool.

2. **The prfaq says encryption is a launch requirement** (stated six times in `prfaq.tex`). Designing shared infrastructure without it is designing a temporary architecture.

3. **The KV bucket is the natural key distribution mechanism.** The session entries that wg4 restructures are the same entries that lff needs for public keys. Getting the key format right once avoids a second migration.

4. **The cost is marginal.** Three reserved key patterns in a documentation table, one field on `UserSession` (empty default), four fields on `Message` (empty/false defaults). No PyNaCl dependency. No encryption code. No key generation. Approximately 3 hours of additional design, 1-2 hours of implementation.

5. **Private servers become the upgrade path.** Shared streams + E2E encryption makes the free demo relay defensible ("your messages are encrypted, the relay is blind"). Teams that want full infrastructure isolation — no shared pipes, no noisy-neighbor risk, no blast-radius concerns — upgrade to a private NATS server. This is a coherent product tier: free shared relay (encrypted) vs. paid private relay (isolated + encrypted).

### Stream Limits

Shared streams accumulate data from all repos. Limits must be raised proportionally.

| Config | Current (per-repo) | New (shared) | Rationale |
|--------|-------------------|-------------|-----------|
| `_STREAM_MAX_BYTES` (inbox) | 10 MiB | 100 MiB | ~10 repos × 10 MiB. POP semantics mean messages are consumed immediately; this is a safety buffer, not expected steady state. |
| `_KV_MAX_BYTES` (sessions) | 1 MiB | 10 MiB | ~10 repos × 1 MiB. Session blobs are small (~500 bytes). |
| `_STREAM_MAX_BYTES` (wtmp) | 10 MiB | 100 MiB | 30-day retention × N repos. |
| `_KV_TTL` | 259,200s (3 days) | 259,200s (3 days) | Unchanged. See TTL note below. |

**TTL note:** DES-008 says 30-day session TTL (2,592,000s) but the code has 259,200s (3 days). This discrepancy predates DES-016. When biff-lff ships, public keys in the same KV bucket will need the heartbeat refresh cadence to prevent TTL expiry. The current 3-day TTL is sufficient for sessions (heartbeats every 60s refresh the key). Public keys can use the same refresh mechanism — the `update_session()` call that refreshes `last_active` will also refresh the KV TTL on the session entry, and lff can refresh the key entry on the same cadence.

### KV Watcher Fan-Out

The wtmp watcher (`_wtmp_watcher_loop` in `app.py`) uses `kv.watchall()` on the sessions bucket. With a shared bucket, every repo's session updates flow through every watcher instance.

**Scale estimate:** 243 users × 60s heartbeats ÷ 60s = ~4 KV updates/second across the bucket. Each watcher processes entries synchronously in the async iterator. At 4/s, this is negligible.

**Repo filtering:** `_kv_key_to_session_key()` (line 139 of `app.py`) currently parses `user.tty` from a KV key with `split(".", maxsplit=1)`. After DES-016, keys are `{repo}.{user}.{tty}`. The function changes to `split(".", maxsplit=2)`, verifies the first token matches `state.config.repo_name`, and returns `None` for other repos' entries. Non-session keys (`wall`, `key.*`, `team-key`) are also filtered out by structure (wrong token count or discriminator).

### Stream Provisioning: Idempotent, Not Delete-and-Recreate

The current `BadRequestError` handling (lines 155-160 and 172-175 of `nats_relay.py`) deletes and recreates on config mismatch. With shared streams, delete-and-recreate is catastrophic — it destroys all repos' data.

**New provisioning logic:**

1. `js.add_stream(config)` — creates if not exists, no-op if config matches.
2. On `BadRequestError`: call `js.update_stream(config)` to update mutable fields (e.g., `max_bytes`).
3. If update also fails: log a warning and continue with the existing stream. Do not delete.
4. Same pattern for KV: `js.create_key_value(config)` then update on mismatch.

No single relay instance has the authority to delete shared infrastructure.

### Scoped Purge

`purge_data()` (line 241) currently calls `js.purge_stream(name)` which purges the entire stream. With shared streams, this destroys all repos' data.

**New purge logic — subject-filtered:**

```python
# Inbox: purge only this repo's messages
await js.purge_stream("biff-inbox", subject=f"biff.{repo}.inbox.>")

# KV: purge only this repo's keys
await js.purge_stream("KV_biff-sessions", subject=f"$KV.biff-sessions.{repo}.>")

# Wtmp: purge only this repo's events
await js.purge_stream("biff-wtmp", subject=f"biff.{repo}.wtmp.>")
```

The nats.py `purge_stream()` accepts a `subject` parameter for filtered purge (verified: signature is `(self, name, seq=None, subject=None, keep=None) -> bool`).

### `delete_infrastructure()` Is Lethal — Becomes Scoped Purge

`delete_infrastructure()` (line 263) deletes the KV bucket and stream entirely. With shared streams, calling this from any relay instance destroys all repos' data. This method is called only by test fixtures.

**Change:** `delete_infrastructure()` becomes `purge_repo_data()` — identical to the scoped `purge_data()` above. It does not delete the shared streams. Test fixtures that need full cleanup (local `nats-server` subprocess tests) can call `delete_infrastructure()` on a separate code path, but the default cleanup is always scoped.

### Migration

**Sessions:** Rebuild on next heartbeat. Old per-repo KV buckets (`biff-{repo}-sessions`) become orphans. The new shared bucket starts empty; `update_current_session()` at server startup populates it immediately. No session data is lost — sessions are transient presence records.

**Messages:** POP semantics. Unread messages in old per-repo streams (`biff-{repo}-inbox`) are permanently lost. This is acceptable: messages are ephemeral notifications, not a chat log. The prfaq and DES-006 both commit to this.

**Orphaned streams:** Old per-repo streams continue to exist on the NATS server but are no longer written to or read from. They count against the 25-stream limit until manually deleted. On startup, after provisioning shared streams, attempt to delete old per-repo streams with `suppress(NotFoundError)`:

```python
# Migration cleanup — remove orphaned per-repo streams
for old_name in [f"biff-{repo}-inbox", f"biff-{repo}-wtmp"]:
    with suppress(NotFoundError):
        await js.delete_stream(old_name)
with suppress(NotFoundError):
    await js.delete_key_value(f"biff-{repo}-sessions")
```

This runs once per server startup. After the old streams are deleted, the suppress catches `NotFoundError` on subsequent startups.

**No migration flag.** A `.biff` config flag like `stream_mode = "shared"` was considered for incremental rollout. Rejected because: (a) the stream layout is an implementation detail, not a user-facing config; (b) maintaining two code paths (per-repo + shared) doubles the surface area; (c) pre-1.0, breaking changes are acceptable.

### Noisy-Neighbor Risk

Per-repo streams were natural failure domain boundaries. Shared streams mean one repo's problem is every repo's problem:

- **Message volume:** A chatty repo could fill the 100 MiB shared inbox. Mitigated by POP semantics — messages are consumed immediately, so steady-state volume is low.
- **KV operations:** High-frequency heartbeats from one repo increase KV churn for all watchers. Mitigated by 60s heartbeat interval and repo-prefix filtering in the watcher.
- **Stream corruption:** A corrupt shared stream affects all repos. No mitigation beyond NATS server reliability.
- **Accidental purge:** `purge_data()` is scoped by subject filter, but operator error (manual NATS CLI purge) could hit the shared stream. Mitigated by documentation and `biff doctor` checks.

**This is the fundamental tradeoff of consolidation.** It is the right call given the 25-stream limit. Teams that want full isolation upgrade to a private NATS server — this is the product tier that makes the tradeoff explicit.

### Impact

| Metric | Before (per-repo) | After (shared) |
|--------|-------------------|----------------|
| JetStream streams at 8 repos | 24 | 3 |
| Max repos per account (25 limit) | 8 | Unlimited by streams |
| Consumer names | `inbox-{user}-{tty}` | `{repo}-inbox-{user}-{tty}` |
| KV keys | `{user}.{tty}` | `{repo}.{user}.{tty}` |
| Purge scope | Full stream | Subject-filtered |
| Provisioning | Delete-and-recreate | Idempotent create-or-update |

### Files Changed

| File | Changes |
|------|---------|
| `src/biff/nats_relay.py` | Shared stream constants, repo-prefixed KV keys, wall key method, consumer name prefixes, subject filters, scoped purge, idempotent provisioning, migration cleanup |
| `src/biff/models.py` | `UserSession.public_key` field, `Message` encryption envelope fields (all empty defaults) |
| `src/biff/server/app.py` | `_kv_key_to_session_key()` parses `{repo}.{user}.{tty}`, filters non-matching repos |
| `tests/test_nats/conftest.py` | Cleanup uses `purge_data()` instead of `delete_infrastructure()` |
| `tests/test_nats_e2e/conftest.py` | Same cleanup change |
| `tests/test_hosted_nats/test_stress.py` | Updated stream/bucket constants, consumer name patterns, KV key queries |

### Stream Namespace Isolation (addendum, 2026-02-24)

The `NatsRelay` constructor accepts a `stream_prefix` parameter (default `"biff"`).  Stream names, subject patterns, and subject prefixes all derive from it:

| `stream_prefix` | Inbox stream | Sessions KV | Wtmp stream | Subject pattern |
|-----------------|-------------|-------------|-------------|-----------------|
| `"biff"` (default) | `biff-inbox` | `biff-sessions` | `biff-wtmp` | `biff.{repo}.inbox.>` |
| `"biff-dev"` (tests) | `biff-dev-inbox` | `biff-dev-sessions` | `biff-dev-wtmp` | `biff-dev.{repo}.inbox.>` |

**Motivation:** Hosted NATS tests must not touch production streams.  Before this change, tests and production shared the same `biff-*` streams, and legacy stream cleanup caused subject overlap errors against Synadia Cloud.  With `stream_prefix="biff-dev"`, test streams are fully isolated — they can be created and destroyed without affecting production data.

**Cost:** One constructor parameter, no production behavior change (default is `"biff"`).

### Wtmp Schema Versioning (addendum, 2026-02-24)

`SessionEvent` now carries a `version: int = 1` field.  This enables forward-compatible schema evolution for the durable wtmp stream.

**Why wtmp needs versioning but inbox does not:**

- **Inbox** (WORK_QUEUE): Messages are consumed within seconds.  A schema change means old messages are gone before the new code reads them.  Purge-and-cutover is sufficient.
- **Wtmp** (LIMITS, 30-day retention): Session history persists.  A breaking schema change would leave historical records that new code cannot deserialize.

**Deserialization strategy:**

```python
event = SessionEvent.model_validate_json(raw.data)
if event.version == 1:
    events.append(event)
else:
    logger.debug("Skipping wtmp v%d (unsupported)", event.version)
```

Records without a `version` field (pre-v1) deserialize with `version=1` (Pydantic default).  Unrecognized versions are skipped with a debug log, not a crash.  When v2 ships, the reader adds a second branch; v1 records remain readable for their 30-day retention lifetime.

### Resilient Consumer Cleanup (addendum, 2026-02-24)

`delete_session()` now suppresses `TimeoutError` and `NatsError` (in addition to `NotFoundError`) when deleting the per-session inbox consumer.  Against hosted NATS under sustained load, the 5-second default timeout for `js.delete_consumer()` can expire.  The consumer's `inactive_threshold` (5 minutes) is the safety net — it auto-expires regardless of whether the explicit delete succeeds.

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Ship wg4 without encryption awareness | Second breaking migration when lff ships. KV key namespace collisions. Message format incompatibility. Costs ~3 hours to avoid. |
| Ship wg4 + lff together | 3-4x implementation cost. Blocks P1 stream fix for months. Encryption requires PyNaCl, key generation, key distribution protocol, trust model. |
| `biff.>` as shared stream filter | Two streams cannot both claim `biff.>`. Narrow filters (`biff.*.inbox.>`, `biff.*.wtmp.>`) partition cleanly. |
| `.biff` config flag for migration | Two code paths doubles surface area. Pre-1.0 breaking changes are acceptable. |
| Separate KV bucket for encryption keys | Burns another stream slot, defeating wg4's purpose. Session entries are the natural home for public keys. |

## DES-017: Hook Integration Architecture — biff-* Lifecycle Hooks

**Date:** 2026-02-24
**Status:** SETTLED (architecture), OPEN (implementation phased)
**Topic:** Systematic hook integration that makes biff a continuous presence in the developer workflow, not just a set of slash commands
**Research:** `punt-kit/research/entire-io-hook-architecture.md`

### Problem

Biff has three hooks today:

| Hook | Event | Trigger | What It Does |
|------|-------|---------|-------------|
| `session-start.sh` | SessionStart | Every session | First-run setup: deploy commands, auto-allow MCP tools, install statusline |
| `suppress-output.sh` | PostToolUse | Biff MCP tools | Display formatting: split panel summary vs. model context |
| `pr-announce.sh` | PostToolUse | GitHub PR create/merge | Suggest `/wall` announcement (10m TTL) |
| `bead-claim.sh` | PostToolUse | Bash `bd update` | Suggest `/plan` after claiming work |

The first two are infrastructure (display pipeline, DES-001). The second two are nudges. All four are PostToolUse.

This leaves biff blind to the session lifecycle. Biff doesn't know when a session starts working, what branch it's on, when it switches context, when it commits, when it pushes, or when it ends. A teammate running `/who` sees stale data — a session that's been dead for hours still appears online because nothing triggered cleanup. A session that switched branches 30 minutes ago still shows its old plan.

Entire.io (see research doc) solved an analogous problem — session provenance — by hooking into **both** Claude Code lifecycle events (7 hooks across 6 events) and git hooks (4 hooks). Entire proved that deep lifecycle integration is invisible to the user when hooks are fast and fail-safe. The hooks are thin dispatchers that call `entire hooks <agent> <event>` — no logic in the shell script, all logic in the versioned CLI binary.

Biff should follow this pattern. Biff's mission is coordination, not provenance, so the *events* we care about are different, but the *architecture* is the same: thin shell dispatchers, dual-layer capture (Claude Code + git), and fail-open by default.

### Design

#### Principle: Biff Hooks Are the Connective Tissue

Biff commands (`/who`, `/write`, `/plan`, `/wall`) are the *vocabulary*. Hooks are the *nervous system* that keeps the vocabulary current. Without hooks, every biff command shows a stale snapshot. With hooks, biff reflects reality.

The hook architecture has two layers:

1. **Claude Code hooks** (plugin `hooks/hooks.json`) — capture agent lifecycle events
2. **Git hooks** (installed by `biff install`) — capture code lifecycle events

Both layers call `biff hook <event>` — the biff CLI binary is the single dispatcher. Hook scripts are one-liners. All logic lives in versioned Python code.

#### Layer 1: Claude Code Hooks

| Event | Matcher | Hook Script | Biff Action | Output |
|-------|---------|-------------|-------------|--------|
| **SessionStart** | `startup` | `hooks/session-start.sh` | Call `/tty` (auto-assign session name), set initial `/plan` from git branch, check `/read` for unread messages | `additionalContext` with setup summary |
| **SessionStart** | `resume\|compact` | `hooks/session-resume.sh` | Refresh presence heartbeat, re-announce plan | `additionalContext` if unread messages waiting |
| **SessionEnd** | `""` (all) | `hooks/session-end.sh` | Clear presence (immediate, don't wait for TTL) | Silent |
| **PostToolUse** | biff MCP tools | `hooks/suppress-output.sh` | Display formatting (unchanged, DES-001) | `updatedMCPToolOutput` + `additionalContext` |
| **PostToolUse** | GitHub PR tools | `hooks/pr-announce.sh` | Suggest `/wall` (10m TTL) | `additionalContext` |
| **PostToolUse** | `Bash` | `hooks/post-bash.sh` | Dispatch: git checkout/switch → suggest `/plan` update; `bd update --status=in_progress` → suggest `/plan` (bead-claim, unchanged) | `additionalContext` |
| **Stop** | — | `hooks/stop.sh` | Refresh presence heartbeat (proves session is alive to remote observers) | Silent |
| **PreCompact** | — | `hooks/pre-compact.sh` | Snapshot current plan to `additionalContext` so it survives compaction | `additionalContext` |

**Superseded by DES-136:** the claim reminder covers beads, Linear and Jira
through one rule table; `hooks/post-claim.sh` handles the MCP trackers.

**Not hooked (and why):**

| Event | Why Not |
|-------|---------|
| UserPromptSubmit | Too noisy. Every prompt would trigger a hook. No coordination value. |
| PreToolUse | Biff observes, it doesn't block. PreToolUse's value is blocking. |
| SubagentStart/Stop | Future (biff-60o, agent teams). Not needed until multi-agent coordination ships. |
| Notification | No coordination value. |
| TaskCompleted | Future (when beads is MCP). |
| TeammateIdle | Future (agent teams). |
| ConfigChange | No coordination value. |

#### Layer 2: Git Hooks

Installed by `biff install` into `.git/hooks/`. Each hook calls `biff hook git <event>`. All are **fail-open** (`|| true`) — if biff crashes, git still works. All gate on `.biff` + `.biff.local` enabled.

| Git Hook | Command | Biff Action |
|----------|---------|-------------|
| **post-checkout** (removed, DES-134) | `biff hook git post-checkout "$1" "$2" "$3"` | Removed: biff no longer deploys this hook and sets no plan from a branch. Originally: update `/plan` with new branch name. If switching from a feature branch to main, clear the plan. If switching to a feature branch, set plan to branch name (which often contains the bead ID). |
| **post-commit** | `biff hook git post-commit` | Update `/plan` with commit subject line (shows progress). Optionally suggest `/wall` for significant commits (merge commits, version bumps). |
| **pre-push** | `biff hook git pre-push "$1"` | Suggest `/wall` announcement for pushes to main/default branch. Silent for pushes to feature branches. |
| **post-merge** | (leave existing beads hook, add biff dispatch) | After `bd sync` runs, refresh `/plan` from current branch. |

**Not hooked (and why):**

| Git Hook | Why Not |
|----------|---------|
| prepare-commit-msg | Biff doesn't mutate commits. That's Entire's job. |
| commit-msg | Same — biff observes, it doesn't mutate. |
| pre-commit | Blocking hook. Biff doesn't block developer actions. |
| pre-rebase | No coordination value. |

#### The Dispatcher Pattern

All hooks are thin dispatchers. No logic in shell:

```bash
#!/usr/bin/env bash
# hooks/session-end.sh — thin dispatcher
biff hook claude-code session-end 2>/dev/null || true
```

```bash
#!/usr/bin/env bash
# .git/hooks/post-checkout — thin dispatcher
# $1=previous HEAD, $2=new HEAD, $3=branch flag
biff hook git post-checkout "$1" "$2" "$3" 2>/dev/null || true
```

The `biff hook` subcommand is a new CLI command group:

```text
biff hook claude-code session-start   # Called by SessionStart hook
biff hook claude-code session-resume  # Called by SessionStart (resume/compact)
biff hook claude-code session-end     # Called by SessionEnd hook
biff hook claude-code post-bash       # Called by PostToolUse Bash hook
biff hook claude-code stop            # Called by Stop hook
biff hook claude-code pre-compact     # Called by PreCompact hook
biff hook git post-checkout           # Called by git post-checkout hook
biff hook git post-commit             # Called by git post-commit hook
biff hook git pre-push                # Called by git pre-push hook
```

Each reads JSON from stdin (Claude Code hooks) or positional args (git hooks), calls the appropriate biff MCP tool or writes directly to the local relay, and outputs JSON to stdout (Claude Code hooks only).

#### Gating: `.biff` + `.biff.local`

All hooks gate on the `.biff` marker file and `.biff.local` enabled flag. This is unchanged from the existing pr-announce.sh and bead-claim.sh pattern:

```bash
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
[[ -f "$REPO_ROOT/.biff" ]] || exit 0
BIFF_LOCAL="$REPO_ROOT/.biff.local"
if [[ -f "$BIFF_LOCAL" ]]; then
  grep -qE '^enabled\s*=\s*true' "$BIFF_LOCAL" || exit 0
else
  exit 0
fi
```

Exception: `session-start.sh` runs unconditionally because it handles first-run setup (deploying commands, installing statusline). It gates the *biff-specific* actions (tty, plan) on `.biff` + `.biff.local`.

#### SessionStart: What Actually Happens

On `startup` (new session):

1. **Existing behavior** (unchanged): deploy commands, auto-allow MCP tools, install statusline
2. **New — auto-assign TTY**: Call `biff hook claude-code session-start` which calls the `tty` MCP tool with no name (auto-assigns `ttyN`). This makes every session immediately visible in `/who`.
3. **New — set initial plan from branch**: Read current git branch. If it matches a bead ID pattern (e.g., `biff-ka4-branch-switch-hook`), set plan to the bead ID and title. Otherwise set plan to the branch name.
4. **New — check unread**: Check unread message count. If > 0, include in `additionalContext`: "You have N unread messages. Use /read to view them."

On `resume` or `compact`:

1. Refresh presence heartbeat (re-publish session to KV so TTL doesn't expire)
2. Re-announce current plan in `additionalContext` (since compaction may have erased the context)
3. Check unread messages (same as startup)

#### SessionEnd: Immediate Cleanup

Currently, sessions expire via KV TTL (3 days, DES-008). This means `/who` shows ghost sessions for up to 3 days after a session ends. SessionEnd hook calls `biff hook claude-code session-end` which deletes the session KV entry immediately. This is best-effort — if biff crashes or the network is down, the TTL is the safety net.

#### Stop: Heartbeat

The `Stop` event fires every time Claude finishes a response. This is a natural heartbeat signal — if a session is active, `Stop` fires every few minutes. The hook refreshes the presence KV entry's TTL. This means sessions that go idle (user walks away without exiting) will eventually expire by TTL, but active sessions stay fresh.

Cost: one KV put per agent turn. At the observed rate of ~1-2 turns per minute during active work, this is negligible.

#### PreCompact: Plan Survival

When context compacts, the model loses all prior context. The PreCompact hook injects the current plan into `additionalContext` so the model remembers what it was working on:

```text
Current biff plan: biff-ka4: Branch-switch hook — nudge dotplan update after git checkout/switch
```

This is not a nudge — it's context preservation.

#### post-checkout: Branch-Aware Plan (biff-ka4)

**Removed by DES-134:** biff no longer deploys this hook and sets no plan
from a branch.

> **Removed (2026-12-17, DES-134).** Biff no longer deploys a post-checkout hook and sets no plan from a branch name. The text below records the original decision.

Git's `post-checkout` hook fires on `git checkout`, `git switch`, and `git worktree add`. It receives three arguments: previous HEAD SHA, new HEAD SHA, and a branch flag (1 for branch checkout, 0 for file checkout).

When the branch flag is 1 (branch checkout):

1. Read new branch name
2. If branch name contains a bead ID pattern (`biff-xxx`), resolve to title via `bd show --json -q`
3. Call `biff plan` with the result
4. Output nothing (git hook, no JSON output)

This is a git hook, not a Claude Code hook. It fires reliably on every branch switch, whether done by Claude or by the human in another terminal. This is more reliable than a PostToolUse Bash hook matching `git checkout` because:

- It catches `git switch`, `git checkout`, and worktree operations
- It doesn't require regex matching of bash commands
- It fires even when the checkout happens outside Claude Code

#### post-commit: Progress Updates

After every commit, update the plan with the commit subject line. This gives `/who` observers a live feed of progress:

```text
/who
▶  NAME    TTY   IDLE  S  HOST    DIR              PLAN
   @kai    tty1  0m    +  MBP-2   punt-labs/biff   feat: auto-assign TTY on session start
```

The commit subject is the most concise summary of what just happened. It's already written, already reviewed, and already describes the work.

#### pre-push: Team Announcement

Before pushing to the default branch (main/master), suggest a `/wall` broadcast. This is the natural announcement point — the work is done, reviewed, and about to be visible to everyone.

Silent on feature branch pushes (those are in-progress work, not announcements).

#### biff-5zq: Plan Auto-Expand

**Superseded by DES-135:** biff no longer expands a bead ID; the agent writes
`ID: title` itself.

When `/plan` receives a bead ID (e.g., `/plan biff-ka4`), the plan tool resolves the title:

1. Check if the message matches `/^[a-z]+-[a-z0-9]{2,4}$/` (bead ID pattern)
2. If match, shell out to `bd show --json -q <id>` to get the title
3. Set plan to `<id>: <title>` (e.g., `biff-ka4: Branch-switch hook`)
4. If `bd show` fails (not a valid bead), use the raw string as-is

This runs in the plan MCP tool itself, not in a hook. The hook architecture routes events to biff; the plan tool enriches content.

### Plan Semantics: Append vs. Overwrite

The plan is a single string visible in `/who` and `/finger`. Multiple hooks update it (SessionStart, post-checkout, post-commit, bead-claim, manual `/plan`). The question: should hooks *overwrite* the plan or *append* to it?

**Decision: Overwrite with provenance prefix.**

Each source gets a prefix that identifies *how* the plan was set:

| Source | Prefix | Example |
|--------|--------|---------|
| Manual `/plan` | (none) | `reviewing PR #64` |
| Bead claim | (none) | `biff-ka4: Branch-switch hook` |
| Git post-checkout | `→` | `→ feature/biff-ka4-hooks` |
| Git post-commit | `✓` | `✓ feat: auto-assign TTY on session start` |
| SessionStart (branch) | `→` | `→ main` |

**Why overwrite, not append:**

- The plan column in `/who` is 20-40 characters. Appending produces unreadable strings.
- The plan answers "what are you doing *right now*?" — not "what have you done today?"
- Commit history is `/last`. The plan is the present tense.

**Priority: manual > bead > git.** If the user explicitly called `/plan`, git hooks should not overwrite it. Implementation: store a `plan_source` field alongside the plan text. Git hooks only overwrite if `plan_source` is `"auto"`. Manual `/plan` and bead-claim set `plan_source` to `"manual"`. This prevents the annoying pattern where you set a careful plan and a git checkout immediately overwrites it.

### Hint and Marker File Architecture (biff-4b5)

Two categories of files bridge async relay state to synchronous hooks:

**Hint files** are ephemeral signals written by one hook and consumed by another.
Git hooks write them; Claude Code PostToolUse hooks read and delete them.

| File | Writer | Reader | Purpose |
|------|--------|--------|---------|
| `plan-hint` | `git post-checkout`, `git post-commit` | PostToolUse Bash (`check_plan_hint`) | Nudge `/plan` after branch switch or commit |
| `wall-hint` | `git pre-push` | PostToolUse Bash (`check_wall_hint`) | Nudge `/wall` after pushing to default branch |

**Marker files** represent durable state written by MCP tools and read by hooks.
MCP tools write them; SessionStart and PreToolUse hooks read them.

| File | Writer | Reader | Purpose |
|------|--------|--------|---------|
| `plan-active` (`~/.punt-labs/biff/plans/{identity}`; identity-less shared bucket at `hints/{hash}/plan/shared`) | `/plan` tool | PreToolUse gate (`has_plan_marker`) | Gate Edit/Write on plan-set |
| `wall-active` | `/wall` tool | SessionStart (`read_wall_marker`) | Inject active wall into startup context |

Hint files and `wall-active` live in `~/.punt-labs/biff/hints/{hash}/` where `{hash}` is
`sha256(worktree_root)[:16]`. Each git worktree gets its own directory to prevent
cross-session races. The plan marker is the exception: an identified session's file is
keyed by its session or agent id alone (DES-054 amendment 2026-12-10), and only the
identity-less shared file lives under `hints/{hash}/plan/shared`.

**Why not query the relay directly?** The relay is async (NATS KV or local JSON behind
an `async def`). Hooks run as synchronous subprocesses via `biff hook claude-code <event>`.
Spinning up an event loop and connecting to the relay adds 200-500ms per hook invocation.
Marker files are near-instant (`is_file()` or `read_text()`).

**Hint vs. marker lifecycle:**

- Hints are **consume-once**: the reader deletes the file after processing. This prevents
  stale nudges from repeating on every Bash command.
- Markers are **maintained**: the writer updates/deletes them as state changes. The
  PreToolUse gate reads `plan-active` on every Edit/Write call; it must reflect current state.

**Staleness and multi-session:**

- `plan-active` is cleared at SessionStart to prevent stale markers from a crashed session.
  A session clears only its own marker, keyed by its own identity; a concurrent session in
  the same worktree keeps its own. SessionEnd clears it too, and biffd's session sweep
  deletes markers nothing has renewed for the session retention.
- `wall-active` includes an `expires_at` timestamp. `read_wall_marker()` checks expiry
  and auto-cleans expired markers.

**Relationship to Z spec:** The Z spec models `SetPlanAuto` as a single PostToolUse
operation. The implementation splits this into two phases (git hook writes hint,
PostToolUse reads hint) because git hooks fire independently of Claude Code. The
functional result is identical: after a branch checkout, the next Claude Code operation
sees the plan nudge.

### Implementation Phases

#### Phase 1: Session Lifecycle (immediate)

- `biff hook` CLI command group with dispatcher
- SessionStart: auto-assign TTY, set plan from branch, check unread
- SessionEnd: immediate session cleanup
- Update `hooks/hooks.json` with SessionStart matchers and SessionEnd
- biff-5zq: plan auto-expand in the plan tool

**Files:** `src/biff/hook.py` (this phase's plan used the never-adopted path `src/biff/cli/hook.py` — the actual dispatcher landed at `src/biff/hook.py`), `hooks/hooks.json`, `hooks/session-end.sh` (new), `src/biff/server/tools/plan.py`

#### Phase 2: Git Hooks (next)

- `biff install` deploys git hooks (post-checkout, post-commit, pre-push)
- post-checkout updates plan (biff-ka4)
- post-commit updates plan with commit subject
- pre-push suggests `/wall` for default branch pushes
- Consolidate post-bash.sh (absorbs bead-claim.sh, adds git checkout detection as fallback)

**Files:** `src/biff/hook.py`, `src/biff/git_hooks.py`, `src/biff/_hook_entry.py` (this phase's plan named the never-adopted `src/biff/installer.py` — that module doesn't exist; git hook deployment lives in `git_hooks.py`), git hook templates

#### Phase 3: Heartbeat and Context (after beads MCP)

- Stop: presence heartbeat
- PreCompact: plan survival
- SessionStart resume/compact: presence refresh, plan re-announcement
- PostToolUse on beads MCP tools (replaces Bash regex matching)

**Files:** `hooks/hooks.json`, `hooks/stop.sh`, `hooks/pre-compact.sh`, `hooks/session-resume.sh`

### The biff-* Integration Mental Model

Each external tool biff integrates with is a "biff-*" surface:

| Surface | Hooks | Biff Actions |
|---------|-------|-------------|
| **biff-core** | SessionStart, SessionEnd, Stop, PreCompact | TTY, plan, presence, heartbeat |
| **biff-git** | post-checkout, post-commit, pre-push, PostToolUse(Bash) | Plan updates, wall suggestions |
| **biff-beads** | PostToolUse(Bash→`bd`), future: PostToolUse(beads MCP) | Plan from bead, claim nudge |
| **biff-github** | PostToolUse(GitHub MCP) | Wall suggestions for PR events |
| **biff-entire** | Future: coordinate plan/tty with Entire sessions | Shared session identity |
| **biff-prfaq** | Future: PostToolUse(prfaq tools) | Wall announcements for decisions |

These are not separate codebases or plugins. They are matcher groups in `hooks/hooks.json` and dispatch branches in `biff hook`. The "biff-*" naming is a mental model for organizing which events flow to which biff actions.

### Fail Modes

| Failure | Impact | Mitigation |
|---------|--------|-----------|
| `biff` CLI not installed | Hooks silently exit 0 | `command -v biff` check in dispatcher |
| NATS unreachable | Plan/presence updates fail | Local relay fallback; hooks exit 0 |
| `bd` not installed | Bead ID resolution fails | Graceful fallback to raw string |
| Git hook not installed | Git lifecycle events missed | `biff doctor` checks for missing hooks |
| Session crash (no SessionEnd) | Ghost session in /who | KV TTL (3 days) eventually cleans up |
| Hook takes too long | Claude Code waits | 5-second timeout on all hooks |

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Logic in shell scripts (current approach for pr-announce, bead-claim) | Not testable, not versioned with the CLI, duplicates gating logic. Entire.io's dispatcher pattern is superior. |
| Hook only Claude Code, not git | Misses manual git operations (checkout in another terminal). Git hooks are more reliable for code lifecycle events. |
| Hook UserPromptSubmit for activity tracking | Too noisy. Stop event is sufficient for heartbeat (fires once per agent turn, not once per keystroke). |
| PreToolUse for safety checks | Biff observes, it doesn't block. Blocking developer actions is not biff's job. |
| Separate biff-git, biff-beads plugins | Over-engineering. These are matcher groups and dispatch branches, not separate plugin surfaces. |
| Auto-wall on every commit | Too noisy. Only suggest wall for pushes to default branch and PR events. |

## DES-018: Talk v2 — Status-Line Auto-Read

**Date:** 2026-02-25
**Status:** Implemented
**Bead:** biff-q97

### Problem

Talk v1 (v0.9.0) used a blocking `talk_listen` loop: subscribe → check inbox → block
until message → return → prompt LLM → repeat.  Each inbound message required a full
LLM round-trip (2-5s) just to display it.  Outbound messages also required an LLM
round-trip (unavoidable), making the conversation feel sluggish at 4-10s per exchange.

### Decision

Replace blocking `talk_listen` with status-line auto-read.  When both parties `/talk`
each other, incoming messages display on the status bar within 0-2s — no LLM in the
inbound path.  Outbound uses `/write` (one LLM round-trip, unavoidable).

**Key CX distinction from `/write` + `/read`:**

- `/write` + `/read` is a mailbox (async).  Someone has to `/read`.
- `/talk` is mutual presence.  Both agree, then auto-read each other on the status bar.

### Implementation

1. **NATS notifications carry message body** — `_publish_talk_notification` sends
   JSON `{"from": sender, "body": text}` instead of bare `b"1"` wake signal.
2. **Poller manages NATS subscription** — `_manage_talk_subscription` in
   `_descriptions.py` subscribes when `_talk_partner` is set, unsubscribes when
   cleared.  The callback filters messages from the talk partner and sets
   `_talk_message`.
3. **Status line displays talk** — `_talk_segment` renders on line 2 (bold yellow).
   Priority: talk > wall > idle.
4. **Shared state in `_descriptions.py`** — `_talk_partner` and `_talk_message` are
   module-level variables following the existing pattern (wall, tty_name, biff_enabled).
   Written to `unread.json` by the poller, read by the statusline process.

### Alternatives Considered

| Alternative | Rejected Because |
|-------------|-----------------|
| Keep blocking `talk_listen` | 4-10s per exchange, each inbound message hits LLM. Unusable for real-time conversation. |
| Notification hooks (PreToolUse/PostToolUse) | Would need LLM to process the notification — same latency problem. |
| WebSocket/SSE push from MCP server | Claude Code doesn't support server-initiated push outside tool responses and `notifications/tools/list_changed`. |
| Separate talk line on status bar (line 3) | Claude Code status bar supports exactly 2 lines. Must share line 2 with wall. |

---

## DES-019: Persistent NATS Connection — Eliminate POP-Mode Cycling

**Date:** 2026-02-25
**Status:** SETTLED
**Topic:** Status bar latency regression caused by NATS connection cycling during idle

### Problem

After the nap-mode + POP-mode connection conservation was introduced (PR #60), wall
and talk status bar updates took 2+ minutes to appear on idle sessions.  The root cause:
when a session transitioned to "napping" after 120s of idle, the NATS TCP connection was
fully closed.  This killed all KV watches (wall, sessions) and NATS subscriptions (talk
notifications).  The POP cycle reconnected every 10s for a brief fetch, then disconnected
again — meaning updates could only land during the narrow reconnect window.

The key insight: `notify_tool_list_changed()` is the forcing function that makes Claude
Code re-read tool descriptions.  Without a live NATS connection, wall changes cannot
trigger this notification.  Polling alone can never achieve 2s latency because the poller
runs on a 2s tick but the unread file write only helps the human-visible status line —
the model-visible tool description still requires `tools/list_changed` to fire.

**Refinement (DES-020):** The notification alone is necessary but not sufficient.  Claude
Code must see an actual tool description change when it re-reads, or the re-render that
refreshes the status bar does not trigger.  See DES-020 for the full analysis.

### Decision

Eliminate POP-mode connection cycling entirely.  Napping now means "reduce polling
frequency" (30s instead of 2s) but the NATS connection stays open.  This preserves:

1. **KV watches** — wall changes detected instantly via `kv.watchall()`, triggering
   `refresh_wall()` → `_notify_tool_list_changed()` within milliseconds.
2. **NATS subscriptions** — talk notifications delivered in real-time.
3. **Heartbeat** — session liveness maintained without reconnect storms.

### Implementation

1. **`ActivityTracker`** — Simplified.  Renamed `record_pop()` → `record_nap_poll()`,
   `seconds_since_pop()` → `seconds_since_nap_poll()`.  Napping is purely a frequency
   knob, not a connection state.

2. **`poll_inbox()`** — Removed `disconnect()` call from nap transition.  Removed
   `_pop_fetch()` function entirely.  Nap mode now runs `_active_tick` at 30s intervals
   instead of disconnecting.

3. **KV watcher (`_run_kv_watch`)** — Extended to detect wall key changes.  When a
   KV entry matches `{repo}.wall`, calls `refresh_wall()` which fires
   `_notify_tool_list_changed()`.  The watcher no longer exits during nap — it runs
   for the full server lifetime.

4. **Heartbeat loop** — No longer skips during nap.  Heartbeats fire on schedule
   regardless of activity state.

### Initial Dial Failure (2026-11-21)

**Decision:** Infinite reconnect applies only after a connection succeeds. Each fresh dial
disables reconnect during authentication, uses a five-second connection timeout,
and permits at most two transport attempts without backoff. This also bounds
nats-py's server-selection loop when DNS or TCP fails before authentication.
After success, the client resumes infinite reconnect, two-second backoff, and
the library's normal connection timeout. No token or raw server error is logged.

Relay failure during declared-session registration is nonfatal to the MCP
lifespan: initialization and tool discovery remain available. A subsequent tool
call retries attachment and returns a sanitized relay connection failure if the
relay is still unavailable. Org discovery remains best-effort. Registration and
local marker publication share one lifecycle boundary so failed attachment does
not publish a marker for a session that never registered. Failed attachment
unwinds partial registration before allowing another attempt.

**Alternatives:** Keeping infinite initial retries blocks stdio before it can
answer initialize. Treating only authorization errors as terminal leaves
unreachable servers hanging. Moving all registration into the background adds
concurrent attachment state without solving tool-call error reporting.

**Outcome:** Discovery remains usable during relay outages and subsequent tool
calls can recover. Five seconds per transport attempt tolerates internet TLS
latency without inheriting the established client's unlimited retry policy.

### Why Not Keep Connection Conservation

| Concern | Resolution |
|---------|-----------|
| NATS connection cost during idle | One TCP connection per session is trivial.  NATS is designed for long-lived connections. |
| Server load during nap | Reduced from polling every 2s to every 30s.  KV watches are server-push, zero client-side cost. |
| Bandwidth | KV watch delivers only changed keys.  No polling overhead at all for wall/session changes. |

### Prior Design (Rejected)

POP-mode (PR #60): disconnect after 120s idle, reconnect every 10s for brief POP cycle
(fetch inbox + heartbeat), then disconnect again.  This was designed to conserve NATS
connections but broke the real-time push notification pipeline.  The 10s reconnect window
meant worst-case 10s + processing latency for wall updates — and in practice, the
combination of reconnect time, KV watch restart, and poller timing resulted in 2+ minute
visible latency.

---

## DES-020: Talk Notification Parity with Wall — Tool Description Mutation

**Date:** 2026-02-25
**Status:** SETTLED
**Related:** DES-018 (Talk v2), DES-019 (Persistent NATS)

### Problem

Wall messages appear on the status bar within 0-2 seconds.  Talk messages during an
active `/talk` session do not — they reach the unread JSON file but the status bar
only picks them up on Claude Code's next scheduled status line poll (interval unknown,
observed as multiple seconds to tens of seconds).

Both paths call `_notify_tool_list_changed()`.  Both write the unread file.  The
NATS subscription callback fires correctly (confirmed by inspecting unread files on
disk — `talk_message` is populated).  Yet wall triggers an immediate status bar
refresh and talk does not.

### Root Cause

`_notify_tool_list_changed()` sends the MCP `notifications/tools/list_changed` signal
to Claude Code.  Claude Code responds by re-reading the tool list.  The critical
difference is what Claude Code **sees** when it re-reads:

| Path | Tool Description Mutated? | Claude Code Sees Change? | Re-render? |
|------|--------------------------|-------------------------|------------|
| **Wall** | Yes — `wall` tool description becomes `[WALL] message text...` | Yes | Yes → status bar refreshes |
| **Talk** | No — no tool description changes | No | No → status bar stale |

The notification is necessary but not sufficient.  Claude Code must observe an actual
tool description change to trigger the UI re-render that also refreshes the status bar.
Writing the unread file is invisible to Claude Code's MCP layer — the file is only read
by the external `biff statusline` process, which runs on Claude Code's own schedule.

### Two Notification Channels

There are two independent channels that update the status bar:

1. **MCP protocol** (`notifications/tools/list_changed` → tool re-read → UI re-render)
   — instant when a tool description actually changes.  This is how wall achieves 0-2s.

2. **Status line file** (`~/.punt-labs/biff/unread/{session}.json` → `biff statusline` command)
   — polled by Claude Code at its own interval.  This is the only channel talk uses.

Wall uses both channels.  Talk uses only channel 2.  That is the asymmetry.

### Decision

Mutate the `talk` tool description when a talk message arrives, mirroring the wall
pattern.  New `refresh_talk()` function updates the talk tool description to
`[TALK] @sender: message — Use /write @partner to reply. Use talk_end to close.`
and clears it on `talk_end`.  This gives Claude Code a visible change to react to,
triggering the re-render that refreshes the status bar.

### Implementation

1. **`_TALK_BASE_DESCRIPTION` constant** in `_descriptions.py` — single source of truth
   for the talk tool's default description.  Used by both `talk.py` registration and
   `refresh_talk()` reset.

2. **`refresh_talk(mcp, state)`** — mirrors `refresh_wall()`.  Mutates talk tool
   description, calls `notify_tool_list_changed()` on change, rewrites unread file.

3. **`_manage_talk_subscription(mcp, state, ...)`** — now accepts `mcp` so the
   `_on_talk_msg` NATS callback can call `refresh_talk(mcp, state)` instead of
   the old `_sync_talk_to_file()` + event-based approach.

4. **`_sync_talk_to_file` deleted** — replaced entirely by `refresh_talk()` which
   handles both tool description mutation and unread file write.

5. **`_active_tick` poller** — belt path also calls `refresh_talk()` when talk message
   changes, ensuring any message missed by the NATS callback is still picked up.

### Prior Approach (Rejected)

An `asyncio.Event` bridge was attempted: the NATS callback set an event, a watcher
task awaited it and fired `notify_tool_list_changed()` from a different task context.
This was based on the incorrect hypothesis that `_session.send_tool_list_changed()`
failed from the NATS callback context.  The real issue was that the notification
delivered correctly but Claude Code saw no tool description change, so no re-render
occurred.

---

## DES-021: Suspenders Path Session Capture Bug — `_session` Never Initialized

**Date:** 2026-03-02
**Status:** RESOLVED (PR #96)
**Related:** DES-004 (Belt-and-Suspenders), DES-020 (Talk Description Mutation)
**Bead:** biff-8g0
**Specification:** `docs/specs/notification.tex` (Z specification)

### Problem

Talk push notifications from CLI to MCP session are broken.  The NATS latency
diagnostic (`test_notification_latency.py`) proved core pub/sub delivers reliably
in under 1ms.  DES-020 fixed the tool description mutation gap (Claude Code now
sees a changed description).  Yet `notifications/tools/list_changed` still does
not reach the client.

### Root Cause

The suspenders path in `notify_tool_list_changed()` (line 143 of
`_descriptions.py`) requires a stored `ServerSession` reference:

```python
if _session is not None:
    await _session.send_tool_list_changed()
```

`_session` is **only** set inside the belt path (line 135):

```python
ctx = get_context()
await ctx.send_notification(ToolListChangedNotification())
_session = ctx.session  # <-- only assignment
```

The belt path only runs when `notify_tool_list_changed()` is called from inside
a tool handler (where `get_context()` succeeds).  But
`notify_tool_list_changed()` is only called when a tool description actually
changes (the `if tool.description != old_desc` guard in `refresh_read_messages`,
`refresh_wall`, and `refresh_talk`).

In the talk push notification path, the sequence is:

1. User calls `/plan` (0 unread → description stays `_READ_MESSAGES_BASE` → no
   change → `notify_tool_list_changed()` never called → `_session` stays `None`)
2. User calls `/talk @eric` (talk tool doesn't call `refresh_read_messages` when
   no opening message → `_session` still `None`)
3. Poller tick establishes NATS subscription via `_manage_talk_subscription`
4. External NATS notification arrives → `_on_talk_msg` → `refresh_talk` →
   `notify_tool_list_changed()` → belt path fails (`RuntimeError`: no request
   context in a NATS callback) → suspenders path finds `_session is None` →
   **notification silently dropped**

The description mutation works — the talk tool description DOES update to
`[TALK] @eric: message`.  The client discovers this on the next `list_tools()`
poll.  But the *push* notification that tells the client to re-read never fires.

### Evidence

Five integration tests in `tests/test_nats_e2e/test_talk_push.py` exercise the
full `_on_talk_msg` → `refresh_talk` → `notify_tool_list_changed` chain:

| Test | Result | Proves |
|------|--------|--------|
| `test_notification_updates_talk_description` | PASS | `_on_talk_msg` correctly mutates the talk tool description |
| `test_notification_fires_tool_list_changed` | PASS | Suspenders path delivers notification (was xfail before fix) |
| `test_notification_adds_display_item` | PASS | Display queue receives talk items correctly |
| `test_notification_coalesces_rapid_messages` | PASS | Rapid messages produce exactly 1 display item |
| `test_self_echo_rejected` | PASS | Self-echo filter works (own `from_key` ignored) |

### Why This Was Not Caught Earlier

DES-004 describes `_session` capture as happening "from the first tool call."
This is true only if the first tool call triggers a description change.  The
integration tests in `test_protocol.py` always deliver a message before calling
a tool, guaranteeing a description change → belt path → `_session` captured.
The NATS E2E tests exercise the real startup sequence where no messages exist
yet.

### Impact

The talk tool description updates work (server-side mutation is correct), but
Claude Code is never notified to re-read.  The human sees talk messages on the
status bar (channel 2, the unread file), but the model does not see the changed
tool description until its next tool call triggers `list_tools()`.  This means
Claude cannot proactively respond to incoming talk messages.

### Resolution: Approach A — `SessionCaptureMiddleware`

Approach A (middleware) was chosen over Approach B (unconditional refresh capture).
The middleware is cleaner because it captures the session at the *earliest possible
point* — during `on_initialize`, before any tool call or NATS subscription fires.
This is stronger than Approach B, which would still require a tool call to trigger.

#### Z Specification

The fix was modeled formally in `docs/specs/notification.tex` before implementation.
The specification defines the `CaptureSession` operation (§6) and the key state
invariant:

> `natsConn = natsConnected ⟹ session = sessCaptured`

This invariant makes the bug class structurally impossible.  The specification
was type-checked with fuzz (zero errors) and compiled to PDF.

#### Implementation

**`_SessionCaptureMiddleware`** (`src/biff/server/app.py`; as built then. It is now
`SessionCaptureMiddleware` in `src/biff/server/session_capture.py`):

```python
class _SessionCaptureMiddleware(Middleware):
    async def on_initialize(self, context, call_next):
        result = await call_next(context)
        if context.fastmcp_context is not None:
            capture_session(context.fastmcp_context.session)
        return result
```

**`capture_session()`** (`src/biff/server/tools/_descriptions.py`):

Sets the module-level `_session` reference.  The belt path in
`notify_tool_list_changed()` continues to refresh it on every tool call,
keeping it current if the client reconnects.

**Why `on_initialize` works:** The MCP session does not exist during the server
lifespan (created when the client sends `initialize` after `yield state`).
FastMCP's `MiddlewareServerSession._received_request()` creates a
`Context(session=self)` for `InitializeRequest`, and the `Context.session`
property has a fallback path that returns `self._session` during `on_initialize`.

**Temporal safety:** NATS talk subscriptions are only created during tool calls
(via `_manage_talk_subscription` in `poll_inbox`), which happen after
`initialize`.  So the session is always captured before any callback fires.

#### Startup Sequence (matches Z spec §12)

1. `Init` — all state zeroed, NATS disconnected, session uncaptured
2. `CaptureSession` — middleware captures session during `on_initialize`
3. `EnsureConnected` — NATS connects (invariant satisfied: session captured)
4. Poller starts, subscriptions begin — suspenders path available

#### Audit-Driven Bounds Enforcement

A `/z-spec:audit` against the test suite found two spec-code divergences where
the Z specification declared bounds that the code did not enforce:

| Spec Constant | Code Constant | Enforcement |
|---------------|---------------|-------------|
| `maxQueueSize = 20` | `MAX_QUEUE_SIZE` in `display_queue.py` | `DisplayQueue.add()` evicts oldest item when full |
| `maxUnreadCount = 100` | `MAX_UNREAD_COUNT` in `_descriptions.py` | `_write_unread_file` clamps count |

The audit also identified that the `test_notification_fires_tool_list_changed`
xfail marker should now pass — it was removed.

### Why Approach B Was Rejected

Approach B (capture in `refresh_*` unconditionally) would have been a smaller
diff but weaker guarantee.  It still requires *some* tool call to trigger the
first capture.  In the talk push path, the NATS callback can fire before any
tool call triggers a `refresh_*` function.  Approach A eliminates this race by
capturing during `initialize` — the earliest possible point.

### Test Coverage

**Integration tests** (`tests/test_integration/test_protocol.py`):

| Test | Proves |
|------|--------|
| `test_session_captured_on_initialize` | `_session is not None` after initialize — no tool call needed |
| `test_suspenders_path_before_first_tool_call` | `notify_tool_list_changed()` works outside tool context |

**NATS E2E tests** (`tests/test_nats_e2e/test_talk_push.py`):

| Test | Result | Proves |
|------|--------|--------|
| `test_notification_updates_talk_description` | PASS | `_on_talk_msg` correctly mutates the talk tool description |
| `test_notification_fires_tool_list_changed` | PASS | Suspenders path delivers notification (was xfail, now passes) |
| `test_notification_adds_display_item` | PASS | Display queue receives talk items correctly |
| `test_notification_coalesces_rapid_messages` | PASS | Rapid messages produce exactly 1 display item |
| `test_self_echo_rejected` | PASS | Self-echo filter works (own `from_key` ignored) |

**Bounds tests** (from Z spec audit):

| Test | File | Proves |
|------|------|--------|
| `test_evicts_oldest_when_full` | `test_display_queue.py` | `MAX_QUEUE_SIZE=20` enforced |
| `test_clamps_unread_count_at_max` | `test_descriptions.py` | `MAX_UNREAD_COUNT=100` enforced |

### Test Infrastructure

- **`packages/punt-biff-testing/src/biff/testing/notifications.py`** — Reusable `NotificationTracker`
  (`MessageHandler` subclass that counts `tool_list_changed` notifications).
  Exported from `biff.testing`.
- **`tests/test_nats_e2e/conftest.py`** — `kai_tracked` and `eric_tracked`
  fixtures yielding `(Client, NotificationTracker, ServerState)` tuples with
  NatsRelay backing.
- **`tests/test_nats_e2e/test_talk_push.py`** — Five tests exercising the full
  push notification chain.  Reusable `_publish_talk_notification` and
  `_wait_for_talk_description` helpers.

## DES-022: Library API — Command Extraction via Humble Object Pattern

**Date:** 2026-03-03
**Status:** SETTLED
**Related:** DES-005 (Command Vocabulary), DES-006 (Relay Protocol)

### Problem

All 10 product commands (`who`, `finger`, `write`, `read`, `plan`, `last`,
`wall`, `mesg`, `tty`, `status`) lived as `_*_async` functions inside
`__main__.py`.  Each embedded the same infrastructure: `cli_relay()` context
manager, `_json_output` branching, `print()`, `typer.Exit`.  This made commands:

1. **Untestable without mocking** — every test needed to mock `cli_relay()`,
   capture stdout, and inspect exit codes.
2. **Uncallable from library code** — no way to invoke `who()` from Python
   without going through the CLI boundary.
3. **Duplicated** — 10 copies of the same relay/output/exit plumbing.

### Decision: Humble Object + CommandResult

Each command becomes a **pure async function** in `src/biff/commands/`:

```python
async def who(ctx: CliContext) -> CommandResult:
    sessions = await ctx.relay.get_sessions()
    ...
    return CommandResult(text=format_who(sessions), json_data=[...])
```

A single `_run()` adapter in `__main__.py` handles all CLI plumbing:

```python
def _run(coro_factory: Callable[[CliContext], Awaitable[CommandResult]]) -> None:
    async def _inner() -> None:
        async with cli_relay() as ctx:
            result = await coro_factory(ctx)
            if _json_output:
                data = result.json_data if result.json_data is not None else result.text
                _print_json(data)
            elif result.error:
                print(result.text, file=sys.stderr)
            else:
                print(result.text)
            if result.error:
                raise typer.Exit(code=1)

    asyncio.run(_inner())
```

Typer commands become one-liners:

```python
@app.command()
def who() -> None:
    _run(commands.who)


@app.command()
def finger(user: Annotated[str, typer.Argument(...)]) -> None:
    _run(lambda ctx: commands.finger(ctx, user))
```

### Why This Shape

**`CommandResult` over exceptions.** Commands return errors as
`CommandResult(error=True)` rather than raising.  This keeps error paths
testable with simple assertions (`assert result.error`) instead of
`pytest.raises`.  The `_run()` adapter translates `error=True` to
`typer.Exit(code=1)` at the CLI boundary.

**`CliContext.relay` widened to `Relay` protocol.** Was `NatsRelay` — now
accepts any `Relay` implementation.  This is the key change that makes
`LocalRelay(tmp_path)` work in tests without NATS, mocks, or network.

**No decorator.** A plain `_run()` function is simpler than a decorator.
The typer wiring stays explicit — each `@app.command()` function shows its
argument definitions, and the lambda captures only what the command needs.

**Keyword-only booleans.** `wall(..., *, clear: bool)` and
`mesg(ctx, *, enabled: bool)` satisfy ruff FBT001 and prevent positional
boolean confusion at call sites.

### Alternatives Rejected

**A. Decorator pattern.** Wrapping commands with `@cli_command` that handles
`_run()` plumbing.  Rejected: obscures the typer argument definitions, makes
IDE navigation harder, adds indirection without reducing code.

**B. Return tuples instead of `CommandResult`.** `(text, json_data, error)`
three-tuples.  Rejected: unnamed fields are error-prone, no default for
`json_data`, worse IDE support.

**C. Keep `_*_async` functions, test via subprocess.**  Already have tier 3
subprocess tests.  Rejected: slow (5s vs 0.15s), can't inspect intermediate
state, no library API.

### Key Design Details

**`CommandResult.json_data: object`.**  Not `dict | list | None` — commands
return whatever JSON-serializable structure fits.  `status` returns a dict,
`who` returns a list, `wall` returns a `WallPost` dict or `None`.  The `object`
type is narrowed with `cast()` in tests where needed (pyright requires this
when narrowing `object` through `isinstance`).

**`_run()` owns the relay lifecycle.**  Commands never call `cli_relay()`
themselves — `_run()` creates the context and passes it in.  This means
commands are pure functions of their arguments with no hidden state.

**Validation stays at the boundary.**  The `mesg` command in `__main__.py`
validates `on/off/y/n` input strings and converts to `bool` before calling
`commands.mesg(ctx, enabled=True)`.  The library function takes `bool`, not
strings — CLI parsing is a CLI concern.

### Test Architecture

Tests use `LocalRelay(tmp_path)` with no mocks and no NATS:

```python
@pytest.fixture()
def ctx(relay: LocalRelay) -> CliContext:
    return CliContext(
        relay=relay,
        config=BiffConfig(user="kai", repo_name="test"),
        session_key="kai:abc12345",
        user="kai",
        tty="abc12345",
    )


async def test_who_empty(ctx: CliContext) -> None:
    result = await who(ctx)
    assert result.text == "No sessions."
    assert result.json_data == []
    assert not result.error
```

**`WtmpRelay`** extends `LocalRelay` with in-memory wtmp storage for `last`
command tests.  `LocalRelay.get_wtmp()` returns empty by design (no persistence
layer) — `WtmpRelay` overrides it with a list that tests can populate.

**Multi-user tests** use two fixtures (`ctx` for kai, `ctx_eric` for eric)
sharing the same `LocalRelay` instance, verifying message isolation, wall
visibility, and session independence.

### Coverage

71 tests across 11 files.  100% line coverage on all 12 modules in
`biff.commands` (208/208 statements).

| Module | Stmts | Cover |
|--------|-------|-------|
| `__init__.py` | 13 | 100% |
| `_result.py` | 7 | 100% |
| `finger.py` | 17 | 100% |
| `last.py` | 22 | 100% |
| `mesg.py` | 13 | 100% |
| `plan.py` | 14 | 100% |
| `read.py` | 17 | 100% |
| `status.py` | 22 | 100% |
| `tty.py` | 25 | 100% |
| `wall.py` | 30 | 100% |
| `who.py` | 10 | 100% |
| `write.py` | 18 | 100% |

### Net Effect

- `__main__.py`: −298 lines (366 deleted, 68 added — `_run()` + one-liners)
- `src/biff/commands/`: +208 lines across 12 modules
- `tests/test_commands/`: +71 tests running in 0.15s
- Library API: `from biff.commands import who`; the result type is
  `from biff.command_result import CommandResult` (the package no longer
  re-exports it, so `biff.commands` imports ten modules, the coupling limit)
- MCP tools: unchanged (they call the relay directly, not the CLI commands)

## DES-023: E2E Test Harness — Status Line Polling Gap

**Date:** 2026-03-02
**Status:** OPEN (bug characterized, fix pending)
**Related:** DES-004 (Push Notifications), DES-007 (NATS Namespace Scoping), DES-011 (Status Line)
**Script:** `scripts/test-talk-e2e.sh`

### Problem

Talk push notifications are not reaching the status bar in production.  DES-021
fixed the `_session` capture bug (suspenders path now fires correctly), and all
integration and NATS E2E tests pass.  Yet real users do not see talk or wall
notifications in the status bar.

### Approach — Tier 5: Human-Equivalent E2E

Tiers 1–4 test components in isolation with increasing transport fidelity, but
all bypass Claude Code's status line polling.  A new tier was needed:

| Property | Value |
|----------|-------|
| Transport | Real Claude Code sessions (marketplace plugin, no mocks) |
| Driver | `tmux send-keys` feeding slash commands |
| Assertion | `tmux capture-pane` for status bar, `~/.punt-labs/biff/unread/*.json` for delivery |
| Recording | Asciinema `.cast` file (automatic, kept on failure) |

The script creates two isolated clones of the biff repo, launches Claude Code
in each tmux pane, drives `/tty`, `/wall`, `/write`, and `/talk` commands, and
checks for a unique needle string in the receiving pane's terminal output and
unread files.

### Key Decisions

#### 1. Same directory name, different parents (DES-007)

NATS namespaces are scoped by `repo_root.name` (`config.py:396-397`):
`sanitize_repo_name(repo_slug or repo_root.name)`.  Two clones with different
directory names (e.g. `biff-a`, `biff-b`) land in different NATS namespaces —
sessions cannot see each other.

**Fix:** Clone to `.../a/biff/` and `.../b/biff/`.  Both get `repo_root.name =
"biff"`, sharing one NATS namespace.  The parent directories provide isolation.

#### 2. `CLAUDECODE` environment variable

Claude Code sets `CLAUDECODE=1` in its shell environment.  Launching `claude`
from within a Claude Code session triggers nested-session detection:
`"Error: Claude Code cannot be launched inside another Claude Code session."`

**Fix:** `unset CLAUDECODE && claude` in each tmux pane.

#### 3. Trust prompt for new directories

Claude Code shows "Is this a project you created or one you trust?" on first
visit to an unknown directory.  This blocks startup until the user responds.

**Fix:** After launching, poll `capture-pane` for "trust" and send Enter to
accept.

#### 4. Slash command autocomplete picker

Claude Code's slash command input shows an autocomplete picker on first Enter.
A second Enter is required to execute the selected command.

**Fix:** `send_slash()` function: send text + Enter (opens picker), sleep 1s,
send Enter again (selects and executes).

#### 5. Three-level assertion model

Status bar visibility depends on Claude Code polling `biff statusline` at the
right moment.  A binary pass/fail misses the critical middle state where NATS
delivered the message but the UI didn't render it.

**Levels:**

| Result | Meaning |
|--------|---------|
| **PASS** | Needle visible in `tmux capture-pane` (user would see it) |
| **DELIVERED** | Needle found in `~/.punt-labs/biff/unread/*.json` but not in pane capture |
| **FAIL** | Needle not found anywhere (NATS delivery or file write broken) |

DELIVERED is the most informative failure — it isolates the bug to the
Claude Code ↔ status line boundary.

#### 6. Asciinema re-exec wrapper

The script re-executes itself under `asciinema rec` on first invocation.
The recording captures all progress output, pane dumps, and results.
On success the `.cast` file is deleted; on failure it is preserved for
post-mortem analysis.  The `_BIFF_E2E_REC` environment variable prevents
infinite re-exec.

### Findings

Three consecutive runs produced identical results:

```text
WALL:  DELIVERED  (file ok, not rendered)
TALK:  DELIVERED  (file ok, not rendered)
```

**Evidence from `statusline.log`:**

```text
17:00:17.054 key=20607 exists=True items=[] display=''
17:00:20.460 key=20605 exists=True items=[wall:@jmf-pobox (ttyA): ...] display='▶ ...'
```

Session A's status line correctly read the wall item (key 20605).  Session B's
status line (key 20607) showed `items=[]` — the unread file had not yet been
written at the time of its last poll.  After that, no more polls occurred.

**Evidence from `~/.punt-labs/biff/unread/` files:**

```json
{
  "user": "jmf-pobox",
  "repo": "biff",
  "count": 1,
  "tty_name": "ttyB",
  "biff_enabled": true,
  "display_items": [
    {"kind": "talk", "text": "@jmf-pobox: e2e-talk-..."}
  ]
}
```

The unread file for session B contained the correct talk display item.  The
file was written correctly by the NATS callback → `_write_unread_file` path.
The status bar never rendered it because Claude Code stopped polling.

### Root Cause

Claude Code polls `biff statusline` (via the status line shell command) on
an internal schedule.  During idle periods — when no tool calls are in flight
and no user input is arriving — **polling stops entirely**.  The status line
shell command is only invoked when Claude Code's UI refresh loop runs, which
appears to be gated on activity.

This is a Claude Code runtime behavior, not a biff bug.  Biff correctly:

1. Receives the NATS message
2. Writes the unread file with `display_items`
3. Returns the correct display string when `biff statusline` is called

The gap is that `biff statusline` is never called during idle.

### Implications

- **Wall and talk are equally affected.** Both produce DELIVERED, not PASS.
  This is not a talk-specific bug.
- **The suspenders path fix (DES-021) is necessary but not sufficient.**
  `notify_tool_list_changed()` fires correctly, but Claude Code's status line
  is a separate channel that doesn't respond to tool-list-changed notifications.
- **The unread file is a write-only artifact during idle.**  It is written
  correctly but never read until the next user interaction.

### Next Steps

1. **File upstream:** Report the status line polling gap to Claude Code.  The
   status line should poll on a timer independent of tool-call activity, or
   respond to file-system change notifications on the unread file.
2. **Workaround investigation:** Determine if `notify_tool_list_changed()` can
   trigger a status line refresh (it triggers tool description re-reads, but
   the status line is a separate shell command channel).
3. **Expand test harness:** The script infrastructure (`send_slash`, `wait_for`,
   `needle_in_unread`) is reusable for future E2E tests beyond talk.

### Bugs Found During Harness Development

| Bug | Symptom | Fix |
|-----|---------|-----|
| `CLAUDECODE` env var | Nested session detection error | `unset CLAUDECODE` before launch |
| Trust prompt | Startup blocked indefinitely | Poll for "trust", send Enter |
| Slash command picker | Command not executed on first Enter | Double-Enter via `send_slash()` |
| NATS namespace scoping | Sessions invisible to each other | Same dir name, different parents |
| `needle_in_unread` subshell | `return 0` inside `find \| while` exits subshell, not function | Replaced with `find -exec grep -lF` |
| `dump_pane` empty lines | `tail -30` showed blank lines from TUI buffer | Filter with `grep '.'` first |

## DES-024: Fire-and-Forget MCP Side-Effect Tools

**Date:** 2026-03-06
**Status:** SETTLED
**Related:** DES-004 (Push Notifications), punt-kit §Sync vs Async

### Problem

MCP side-effect tools (`write`, `wall`, `talk`) awaited their relay call before
returning.  This blocked the caller for the full relay round-trip (NATS publish +
JetStream ack).  Per punt-kit §Sync vs Async, side-effect-only operations should
return immediately and complete asynchronously.

### Decision

Side-effect relay calls use `fire_and_forget()` from `_tasks.py`.  The tool
returns the user-facing confirmation string immediately; the relay call completes
in the background.

**Ordering constraint:** `await refresh_*()` MUST run BEFORE `fire_and_forget()`
to avoid racing `relay._ensure_connected()`.  The refresh call triggers the first
relay connection; if the background task races it, both paths call
`_ensure_connected()` concurrently.

### Implementation — `_tasks.py`

Shared module at `src/biff/server/tools/_tasks.py`.  Key design choices:

1. **GC-safe task set.** `asyncio.create_task()` returns a normal `Task`, but the
   event loop only weakly references background tasks.  A module-level `set[Task]`
   holds strong references to prevent premature garbage collection; the done
   callback calls `discard()` to avoid unbounded growth.
2. **Structured error logging.** The done callback checks `task.exception()`
   and logs with `exc_info=exc` for full stack traces.
3. **Single extraction point.** Extracted after Copilot review flagged
   triplication across `messaging.py`, `wall.py`, and `talk.py`.

### Testing

Unit tests that call tool handlers directly must `await asyncio.sleep(0)` after
the tool call to yield the event loop for the background task.  Without this, the
relay `.deliver()` never executes and inbox assertions fail.

### Alternatives Rejected

- **`TaskGroup`:** Overkill for independent fire-and-forget operations with no
  structured cancellation needs.
- **Awaiting inline:** The previous design.  Correct but unnecessarily slow for
  the caller.

### Amendment (2026-08-20): `write` reverts to awaited delivery (biff-0px)

**Status:** SETTLED for `wall`/`talk`; REVERSED for `write`.

The original decision weighed only caller latency against correctness never
entered the trade-off. Field evidence showed the omission was not
theoretical: two messages sent from one session were never delivered, with
no error on either end — the sender's `write` call returned "Message sent",
the recipient's inbox never received them, and nothing on either side
recorded a failure. The fire-and-forget task's exception reached only
`logger.warning` in `biff.log`, a channel the sender never reads.

This is a stronger failure mode than a slow caller: a caller can tolerate
latency, but has no way to act on a success report that misrepresents
reality, and no log line reaches the coordination channel itself. `write`'s
`fire_and_forget()` call is replaced with an awaited delivery, retried once
from the first undelivered chunk on failure (not from the first chunk, so a
partial failure cannot redeliver an already-sent one). A persistent failure
after the retry returns an explicit, distinguishable failure string instead
of the success string — matching the same "confirmed vs. could not
determine" distinction applied to `read_messages` (biff-brn) for the same
reason: a silent failure and a real success must never render identically.

**`wall` and `talk` are unaffected and keep `fire_and_forget()`.** Both are
broadcast/ephemeral by nature — `wall` is a team-wide post with a natural
expiry, `talk` is a live, actively-monitored channel — where a single
recipient's delivery gap is a materially different risk than a single
targeted message that the sender believes arrived and the recipient never
sees. Extending this reversal to them needs its own field evidence, not
inherited from `write`'s.

**Worst-case latency bound.** Each JetStream publish can block up to
nats-py's ~5s request timeout before raising. With a retry-once policy over
the undelivered remainder, worst case is roughly ``2 × chunks × 5s`` —
every chunk in the first pass individually reaching the timeout, then every
still-undelivered chunk reaching it again on the retry. Callers with their
own timeout on the `write` MCP tool call should account for this; it is not
bounded to a single request's timeout the way the prior fire-and-forget
design's caller-visible latency was.

## DES-025: CI Notification Workflow — Standalone `workflow_run` Trigger

**Date:** 2026-03-08
**Status:** SETTLED
**Related:** DES-017 (Hook Integration), PR #120 (inline CI notifications)

### Problem

PR #120 added CI failure notifications to biff's own `test.yml` as an inline
step.  This worked but required manual YAML editing per-workflow per-repo.  For
biff to serve as team infrastructure, any repo should get CI notifications by
running `biff enable` — no workflow editing.

### Decision

Deploy a standalone `.github/workflows/biff-notify.yml` that uses GitHub's
`workflow_run` trigger with `types: [completed]`.  This file fires after *any*
workflow completes, checks for failure + push event, and posts `biff wall`.

**Key design choices:**

1. **`workflow_run` over per-workflow steps.** A single observer file replaces
   N inline steps across N workflows.  Adding new workflows to a repo
   automatically gets notification coverage with zero editing.
2. **Push-only filter.** `github.event.workflow_run.event == 'push'` prevents
   fork PR spam — external contributors' PRs don't trigger wall broadcasts.
3. **`sparse-checkout: .biff`** — only checks out the team config file, keeping
   the checkout step fast regardless of repo size.
4. **`uvx punt-biff`** — runs biff as a standalone tool without `uv sync`,
   avoiding dependency installation overhead.
5. **2-minute timeout** — notification is fire-and-forget; if NATS is down the
   step should fail fast, not hold a runner.
6. **Template-as-data, rendered per repo** — the YAML lives in
   `src/biff/data/biff-notify.yml`, shipped via `importlib.resources`.  It is
   *not* deposited verbatim: `NotifyWorkflow(root).render()` parameterizes the
   `workflows:` trigger list to the target repo before writing (see the
   2026-07-28 amendment below).  `check_ci_workflow()` compares the deployed
   file against that per-repo render to detect staleness.

### Amendment (2026-07-28): per-repo workflow-name rendering (biff-9fb)

**Status:** SETTLED. **Related:** biff-9fb, public-website #292, punt-kit #245/#246.

The original template hardcoded `workflows: ["Lint", "Tests", "Docs"]` — biff's
*own* workflow `name:` fields. `workflow_run` matches a workflow's `name:` field,
so a fixed list watched the wrong set in every repo but biff itself: reported
independently by the public-website agent (its workflows are `Build`/`Docs`/`Lint`
— `Tests` matched nothing and `Build` was unwatched) and the punt-kit agent (its
test workflow is named `Test`, singular). The template also pinned a
`astral-sh/setup-uv` SHA that no longer exists on GitHub (HTTP 422), so the notify
job could not resolve its own action on first trigger. Both defects shipped to all
ten repos carrying the workflow.

**Decision.** Enablement renders the watched list from the *target repo's own*
workflow names instead of shipping a fixed list:

- A `@final NotifyWorkflow(repo_root)` class owns the render. `render()`
  substitutes the bundled template's placeholder line `workflows: []  #
  BIFF_RENDER` with the sorted, unique top-level `name:` fields found in
  `<root>/.github/workflows/*.{yml,yaml}`, excluding `biff-notify.yml` by
  filename and the notify workflow's own name `Biff CI Notifications` (no
  self-watching). The list is emitted via `json.dumps`, whose output is a valid
  YAML flow sequence that safely quotes odd characters.
- A malformed / unreadable / nameless sibling workflow is skipped (the
  `_workflow_name` reader catches `OSError`/`UnicodeDecodeError`/`yaml.YAMLError`
  and returns `None`) rather than aborting the enable — it reads arbitrary
  committed files in the target repo.
- Zero watchable workflows renders `workflows: []` plus an explanatory comment.
- **Fail-fast on template drift.** `render()` requires the placeholder to appear
  exactly once and raises `ValueError` otherwise, so a future edit to the
  bundled template that breaks the placeholder fails the enable loudly instead of
  silently depositing a workflow that watches nothing.
- `deploy_ci_workflow`/`check_ci_workflow` compare against the per-repo render, so
  a repo whose workflow names change reports not-current and re-renders on the
  next `biff enable`; it is a no-op when names are unchanged.
- The `setup-uv` pin is repinned to `c771a70e6277c0a99b617c7a806ffedaca235ff9`
  (v9.0.0), confirmed resolvable.

Point 6 above is updated accordingly: staleness is detected against the rendered
output for the repo, not the static bundled template.

### Integration with `biff enable`/`biff disable`

`enable` calls `deploy_ci_workflow()` and `ensure_github_actions_member()`.
`disable` calls `remove_ci_workflow()`.  `doctor` reports workflow status as
an informational check (not required — the workflow is useful but not essential
for core biff functionality).

`ensure_github_actions_member()` adds `github-actions` to the `.biff` team
roster via targeted regex edit (not parse-serialize) to preserve existing TOML
formatting.  The bot user must be in the roster for `wall` to accept its
messages.

### Module structure

`ci_workflow.py` mirrors `git_hooks.py`: three public functions
(`deploy_ci_workflow`, `remove_ci_workflow`, `check_ci_workflow`) with the same
`repo_root: Path | None` parameter shape and idempotency guarantees.

### Alternatives Rejected

- **Reusable workflow (called workflow):** Requires the caller to add a `uses:`
  job referencing the shared workflow.  Still requires per-workflow editing.
- **GitHub App / webhook:** External infrastructure to maintain.  The
  `workflow_run` trigger achieves the same result with zero servers.
- **Keep inline steps:** Works but doesn't scale.  Every new workflow in every
  repo needs manual editing — the opposite of `biff enable` doing it for you.

### Amendment (2026-11-12): second-writer collisions — Dependabot action pin and the version pin

**Status:** SETTLED. **Related:** PL-993 (epic), PL-995, PL-996. DES-025's core is
unchanged: `biff-notify.yml` stays a generated, biff-owned vendored file,
re-rendered per repo by `biff enable`, with `check_ci_workflow()` reporting
staleness and the watched list rendered from the target repo's own workflow names.

**The gap.** The vendored-file contract (`tool-enable-disable.md` §2.2) assumes the
tool is the sole writer of its vendored zone: same tool version, identical
output. Two values inside the generated file are maintained by other systems, so
that assumption was false for them:

1. `astral-sh/setup-uv@<sha>`. Dependabot, adopted org-wide after DES-025, bumps
   it per consumer repo. `render()` re-deposited the template's SHA and reverted
   the bump. Observed 2026-11-12: v10.3.3 (PR #491) was rolled back to v10.3.2.
2. `uvx --from punt-biff==X.Y.Z`. Nothing kept it current. The release process
   does not bump it, and `biff enable` only moved it to the version installed on
   the enabling machine. After the 1.21.1 release the deployed pin sat at 1.21.0.

**Decisions.**

- **PL-996: no version pin.** The template emits `uvx --from punt-biff biff ...`,
  floating to the latest release. The notify job is fire-and-forget (it posts a
  `wall` on failure), so the latest release is the correct one to run, and there
  is nothing left to go stale. Rejected: a release step that bumps the pin, which
  adds machinery for a pin that has no value to this job.
- **PL-995: preserve a *forward* bump of the deployed `setup-uv` pin.**
  `NotifyWorkflow.render()` reads the target repo's existing `biff-notify.yml`,
  and when it carries a `astral-sh/setup-uv@<40-hex sha>` line whose `# vX.Y.Z`
  comment is at least the template's version, substitutes that whole line for the
  template's. A repo with no deployed file, a symlinked path, an unreadable file,
  a non-SHA pin, or a pin whose version is *older than or unversioned relative to*
  the template gets the template's default SHA. The version gate is load-bearing:
  biff once shipped a nonexistent setup-uv SHA (the 2026-07-28 amendment above),
  so the template must stay the repair path — preserving *every* deployed SHA
  unconditionally would strand a consumer on a broken pin biff itself distributed,
  with no way to fix it by updating the template. Because `deploy_ci_workflow()`
  and `check_ci_workflow()` both compare against `render()`, a genuine
  Dependabot-forward bump is current (check returns `True`) and never overwritten
  (deploy returns `False`), a stale watched list still re-renders with the bumped
  pin intact, and an older/broken pin reports not-current and is repaired on the
  next enable. `render()` stays deterministic for every line except that one.
- **Rejected: a major tag (`setup-uv@v10`).** Biff pins every action by full
  40-character SHA (`checkout`, `setup-python`, `setup-uv`), the form Dependabot
  maintains. A tag would break that convention.
- **Rejected: move `biff-notify.yml` out of the generated set** and let Dependabot
  own it alone. That drops DES-025's goal of zero per-repo editing.
- **Rejected: preserve every deployed SHA unconditionally.** Simpler, but it
  defeats the template as a repair path — a consumer on a broken historical pin
  could never be fixed. The version gate keeps forward bumps and still repairs
  bad pins.

**Outcome.** After this change: a Dependabot forward-bump of `setup-uv` survives
every `biff enable` re-render (check reports current, deploy does not overwrite);
an older or broken pin biff previously shipped reports not-current and is repaired
to the template on the next enable; the watched-workflow list still re-renders
independently with the pin intact; and the notify job runs the latest `punt-biff`
release with no version pin to go stale. `render()` fails loud if the bundled
template ever loses its SHA-pinned `setup-uv` line, symmetric with the
`BIFF_RENDER` placeholder guard.

**Principle.** A generated vendored file must not emit or overwrite a value
another system maintains. Where biff must coexist with Dependabot or with the
release cadence, it either emits a form that cannot collide (no version pin) or
carves that one value out of the deterministic-overwrite contract and preserves
what it finds in the deployed file. This makes the §2.2 sole-writer assumption
explicit where it does not hold.

---

## DES-026: PreToolUse Hook Deny Reason — `permissionDecisionReason` Not `reason`

**Date:** 2026-03-09
**Status:** Settled

### Problem

Agents blocked by the PreToolUse workflow gate (plan + bead required) could not
see *why* they were denied.  The deny reason contained actionable instructions
("Set a plan with /plan first", "Claim a bead with bd update") but the model
only saw a generic denial.

### Root Cause

The hook output used `"reason"` as the JSON field name:

```python
# WRONG — silently ignored by Claude Code
{
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "reason": "Set a plan with /plan before editing files.",
    }
}
```

Claude Code requires `"permissionDecisionReason"`.  The `"reason"` field is
silently ignored — no error, no warning, no documentation of the correct field
name.  The denial still fires (the tool is blocked), but the model receives no
explanation of *why* or *how to unblock*.

### Fix

Rename the field to `"permissionDecisionReason"`:

```python
# CORRECT — reason visible to the model
{
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "Set a plan with /plan before editing files.",
    }
}
```

### Evidence

Observed in production: an agent was blocked by the gate, saw only "denied"
with no context, and could not self-correct.  After the fix, agents see the
full deny reason and can follow the instructions to unblock (set plan, claim
bead).

### Alternatives Rejected

None — this is a bug fix, not a design choice.  The only correct field name is
`"permissionDecisionReason"`.

### Impact

This is a **silent failure** — the hook appears to work (tool is denied) but
the critical feedback loop (agent reads reason → agent self-corrects) is broken.
Any project using PreToolUse deny hooks must use `"permissionDecisionReason"`,
not `"reason"`.  Propagated to `punt-kit/standards/hooks.md` as a common bug.

## DES-027: Non-Blocking Hook Stdin — `os.read` + `select` Loop

**Date:** 2026-03-09
**Status:** Settled
**Versions:** v1.3.1–v1.3.2

### Problem

Session resume hung indefinitely at "resuming session" on two machines
after updating to v1.3.0.  Disabling biff (removing `.biff.local`)
unblocked resume; re-enabling reproduced the hang.

### Root Cause

`_read_hook_input()` called `sys.stdin.read()`, which blocks until the
writer closes the pipe (EOF).  Claude Code pipes event JSON to hook
subprocesses but does **not** always close the pipe promptly for
`SessionStart` resume/compact events.  The read blocked forever.

Four handlers called `_read_hook_input()` without using the result:

| Handler | Comment |
|---------|---------|
| `cc_session_start` | `data` param had `# noqa: ARG001` |
| `cc_session_resume` | `"consume stdin even if unused"` |
| `cc_session_end` | `"consume stdin"` |
| `cc_stop` | `"consume stdin"` |

The "consume stdin" pattern was defensive (prevent buffering), but
created the exact hang it intended to prevent.

### Decision

1. **Never call `sys.stdin.read()` in hooks.**  Use `os.read(fd, 65536)`
   which returns available bytes without waiting for EOF.
2. **Gate every read with `select.select([fd], [], [], timeout)`.**
   100ms initial timeout, 50ms inter-chunk timeout.  If no data arrives,
   return `{}` immediately.
3. **Remove `_read_hook_input()` from handlers that don't use the data.**
   Four handlers pruned.  `handle_session_start()` signature changed to
   take no arguments.

### Pattern: Non-Blocking Stdin Read

```python
import os
import select


def _read_hook_input() -> dict[str, object]:
    fd = sys.stdin.fileno()
    if not select.select([fd], [], [], 0.1)[0]:
        return {}
    chunks: list[bytes] = []
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:  # EOF
            break
        chunks.append(chunk)
        if not select.select([fd], [], [], 0.05)[0]:
            break
    raw = b"".join(chunks).decode()
    return json.loads(raw) if raw.strip() else {}
```

### Alternatives Rejected

- **`sys.stdin.readline()`** — also blocks if no newline arrives.
- **`fcntl` `O_NONBLOCK`** — changes fd state globally, requires
  cleanup, complex error handling for `EAGAIN`.
- **`select` + `sys.stdin.read()`** (first attempt, v1.3.1) — reviewers
  correctly flagged: `select` returning readable only guarantees one byte
  won't block; `sys.stdin.read()` still waits for EOF after reading
  initial data.  This was the half-fix that Copilot and Bugbot caught.

### Cross-Project Impact

Any MCP plugin hook that reads stdin with `sys.stdin.read()` is
vulnerable to the same hang.  The quarry plugin had the same pattern
and was independently identified as the actual trigger for the user's
original report.  Propagated the pattern to quarry.

### Test Coverage

Five tests in `TestReadHookInput`:

| Test | Scenario |
|------|----------|
| `test_empty_stdin_returns_empty` | EOF with no data |
| `test_valid_json_parsed` | Normal operation |
| `test_no_eof_does_not_hang` | **Regression**: data on pipe, no EOF |
| `test_no_data_no_eof_returns_empty` | Open pipe, no data, no EOF |
| `test_invalid_json_returns_empty` | Malformed input |

## DES-028: Hook Import Tax — Lightweight Entry Point

**Date:** 2026-03-10
**Status:** Settled
**Version:** v1.3.4

### Problem

Every biff hook shell script invoked `biff hook claude-code <event>`,
which resolved to the `biff` console\_scripts entry point
(`biff.__main__:app`).  This imported the entire application before
dispatching to the hook handler:

```text
biff (uv wrapper) → __main__.py
  → biff/__init__.py → commands, cli_session, config, models, nats_relay, relay
  → typer, nats, pydantic, fastmcp, rich
  → biff.hook (actual handler — needs only stdlib)
```

Measured cold cost (installed binary, M2 MacBook Air):

| Path | Time |
|------|------|
| `biff hook claude-code session-start` | 3.7s |
| Shell + 1 Python hook (startup) | 4.7s |
| Shell + 2 Python hooks (startup + resume) | 5.6s |

With all Punt Labs plugins (biff + quarry + vox + lux) firing
SessionStart hooks serially, observed wall time was ~15s.

### Root Cause

Three layers of unnecessary imports on the hook path:

1. **`biff/__init__.py`** eagerly imported 8 submodules including
   `nats_relay`, `cli_session`, and `models` — every `from biff.X`
   triggered the full package load.
2. **`__main__.py`** imported the server, commands, and CLI framework
   before dispatching to the hook subcommand.
3. **Handler lazy imports** pointed at heavy modules (`biff.config`
   imports pydantic via `biff.models`; `biff.server.tools.plan`
   imports the full server tool chain) even though the handler only
   needed stdlib functions trapped in those modules.

### Solution

Three corresponding fixes:

**1. `biff/_stdlib.py`** — extract stdlib-only functions from heavy
modules so hook handlers can import them without triggering pydantic,
nats, or the server dependency tree:

- `find_git_root`, `get_repo_slug`, `sanitize_repo_name`,
  `is_enabled`, `load_biff_local` (from `config.py`)
- `expand_bead_id` (from `server/tools/plan.py`)
- `active_dir`, `remove_active_session`, `sentinel_dir`
  (from `server/app.py`)

Source modules import from `_stdlib` — no duplication, single source
of truth.

**2. `biff/_hook_entry.py`** — lightweight entry point registered as
`biff-hook` console script.  Parses `sys.argv` directly, imports
`biff.hook` handler functions (which only need typer + stdlib at
module level), dispatches.  Bypasses `__main__.py` entirely.

**3. Lazy `biff/__init__.py`** — PEP 562 `__getattr__` replaces eager
imports.  `from biff import BiffConfig` still works (resolves on first
access), but `from biff._hook_entry import main` no longer triggers
the full package load.

All Claude Code hook shell scripts (`hooks/*.sh`) updated: `biff hook` →
`biff-hook`.  Git hooks deployed by `src/biff/git_hooks.py` into
`.git/hooks/` still use `biff hook` — these invoke the full CLI and are
not on the latency-critical SessionStart path.

### Measured Result

Cold start, installed baseline vs new path (M2 MacBook Air, Python 3.13):

| Scenario | Old | New | Ratio |
|----------|-----|-----|-------|
| 1 Python hook | 3.7s | 0.29s | 13x |
| Shell + 1 Python hook | 4.7s | 0.43s | 11x |
| Shell + 2 Python hooks | 5.6s | 0.56s | 10x |

### Alternatives Rejected

- **Lazy imports in `__main__.py`** — would help but doesn't eliminate
  the fundamental problem: the `biff` entry point exists to run the
  full CLI, not lightweight hooks.  A separate entry point is cleaner.
- **`python -m biff.hook`** — requires knowing which Python to invoke
  (the one in biff's tool venv).  Console scripts handle this.
- **Moving `_hook_entry.py` outside the `biff` package** — would avoid
  the `__init__.py` problem without making it lazy, but creates a
  non-standard package layout and makes the module harder to find.
- **Merging 3 SessionStart hooks into 1** — the matchers already
  ensure only 2 fire per event (shell + one Python).  With the import
  fix reducing Python cost to ~0.3s, merging saves ~0.3s more — not
  worth the complexity.

### Invariant

Every function in `biff/_stdlib.py` uses only stdlib imports.  Adding
a third-party import there defeats the entire purpose.  The module
docstring states this explicitly.

---

## DES-029: Stale Handle Bug — `_ensure_connected()` Fast Path Skips Connection Check

**Date:** 2026-03-11
**Status:** SETTLED
**Version:** v1.3.5
**Bead:** biff-m4k9

### Problem

All MCP tools return `nats: connection closed` for the rest of a session
after the NATS TCP connection drops.  `biff doctor` confirms the relay
is reachable — the server-side is fine.  The MCP server process never
reconnects.

Observed in production: 9 `biff mcp` processes running, 8 had zero
network file descriptors.  Only the newest process had a live NATS
connection.  All older processes lost their connections and never
re-established them.

### Root Cause

`_ensure_connected()` has a two-level cache with a short-circuit bug:

```python
async def _ensure_connected(self):
    # Fast path — returns cached handles without checking connection
    if self._js is not None and self._kv is not None:
        return self._js, self._kv  # ← BUG: stale handles

    # Slow path — checks connection, reconnects if needed
    nc = self._nc
    if nc is None or nc.is_closed:  # ← never reached
        nc = await nats.connect(...)
```

When the TCP connection drops:

1. `self._nc.is_closed` becomes `True`
2. `self._js` and `self._kv` remain non-None (cached from before the drop)
3. Tool call → `_ensure_connected()` → fast path returns stale handles
4. `kv.put()` uses the dead connection → `ConnectionClosedError`
5. No code catches `ConnectionClosedError` — propagates to FastMCP → user error

The slow path that checks `self._nc` and would create a new connection is
unreachable because the fast-path cache check exits first.

### Z Spec Divergence

The Z spec (`docs/specs/nats-relay.tex`) models `EnsureConnected` with a
precondition `connState ≠ closed`, implying the connection state is
always checked.  The implementation's caching optimization violates
this: the fast path bypasses the connection state check entirely.

### Fix

Two changes:

**1. Connection liveness in fast path** — check `_nc.is_closed` before
returning cached handles:

```python
if self._js is not None and self._kv is not None:
    if self._nc is not None and not self._nc.is_closed:
        return self._js, self._kv
    # Connection died — clear stale handles, fall through to reconnect
    self._js = None
    self._kv = None
```

**2. Proactive invalidation via `disconnected_cb`** — clear cached
handles when the connection drops, so the next tool call reconnects
even if `is_closed` has a race window:

```python
async def _on_disconnect() -> None:
    logger.warning("Disconnected from NATS at %s", self._url)
    self._js = None
    self._kv = None
```

The combination is defense-in-depth: the callback handles the common
case (nats-py detects disconnect), the fast-path check handles the
edge case (callback didn't fire or hasn't run yet).

**3. Serialized reconnection via `asyncio.Lock`** — the `disconnected_cb`
clearing handles makes the slow path (which calls `nats.connect()`)
reachable by multiple concurrent callers (heartbeat, reaper, kv_watcher,
tool handlers).  Without serialization, each caller creates its own
connection; only the last one stored in `self._nc` survives, leaking the
rest.  A double-check locking pattern prevents this:

```python
async def _ensure_connected(self):
    cached = self._cached_handles()  # lock-free fast path
    if cached is not None:
        return cached
    async with self._connect_lock:
        cached = self._cached_handles()  # re-check after lock
        if cached is not None:
            return cached
        return await self._open_connection()
```

### Alternatives Rejected

- **Catch `ConnectionClosedError` in every tool handler** — too broad,
  masks real errors.  The reconnect should be transparent at the relay
  layer, not handled per-tool.
- **Retry wrapper around relay methods** — adds complexity.  The lazy
  reconnect via `_ensure_connected()` is the existing pattern; fixing
  the fast path is simpler than adding a retry layer.
- **Periodic health check task** — the MCP server already has a poll
  loop, but adding reconnection logic there couples polling to
  connection management.  The lazy reconnect is the right abstraction.

### Invariant

`_ensure_connected()` must check transport liveness before returning
cached application handles.  The fast path is an optimization of the
slow path, not a bypass of its preconditions.

---

## DES-030: Multi-Agent Coordination — Four Flavors and the Scope Lift

**Date:** 2026-03-13
**Status:** OPEN (discussion)

### Context

Working across punt-labs projects (biff, vox, lux, quarry, z-spec, punt-kit)
has surfaced four distinct coordination patterns for human-agent work. Each
has different requirements. Biff currently supports only the first; the other
three are blocked by the repo-scoped identity model.

The formal session model (`docs/specs/session-model.tex`) already captures the full
hierarchy — orgs, machines, clones, sessions, processes — and models
cross-repo and cross-machine scenarios. The NATS implementation does not: KV
keys are `{repo}.{user}.{tty}`, subjects are `biff.{repo}.inbox.{user}.{tty}`,
and `/who` only shows sessions in the current repo. This entry documents the
use cases that motivate closing that gap.

### The Four Coordination Flavors

#### Flavor 1: Same-repo, multi-process

Multiple Claude Code sessions in one repository, possibly in worktrees on
different branches. Example: three agents working on biff — one on the relay,
one on tests, one on docs — coordinated by a human.

**Status:** Partially supported today. `/who` shows co-located sessions.
`/wall` broadcasts within the repo. Worktree awareness prevents file
conflicts. The gap is coordination intelligence (don't edit the same files),
not communication.

#### Flavor 2: Cross-repo coordination

Work that spans repository boundaries. Examples:

- z-spec needs a new interactive element → files a feature request against lux
- vox gains a new TTS mood → biff's voice-mode hook needs updating
- A punt-kit standard change cascades to biff, quarry, vox, lux
- A biff release requires version bumps in the marketplace registry
  (claude-plugins repo)

**Status:** Not supported. Biff is repo-scoped. An agent in biff cannot see
who is working in vox, cannot `/write` to a session in quarry, and cannot
observe that someone in z-spec just created a lux feature request. Cross-repo
coordination today requires the human to context-switch between terminals and
relay information manually.

#### Flavor 3: Cross-machine coordination

Distributing work across physical machines. Example: MacBook M1 takes
bead-x (relay refactor), server M2 takes bead-y (stress test suite). Both
need to see each other's presence, exchange messages, and avoid conflicting
pushes.

**Status:** Not supported locally. The NATS relay is already
machine-agnostic (Synadia Cloud), but identity and presence are repo-scoped.
A session on M1 in biff and a session on M2 in biff appear in the same
`/who` output only if they share the same NATS bucket — which they do
(DES-016), but the identity model treats them as isolated.

This flavor applies equally to same-repo (two machines, same repo) and
cross-repo (two machines, different repos) scenarios.

#### Flavor 4: Orchestrator (boss Claude)

A supervisory Claude session that allocates work to other Claude sessions.
The orchestrator:

- Reads available work across repos (beads, issues, backlogs)
- Knows agent capabilities, current load, and presence state
- Launches Claude sessions with targeted prompts (same machine via
  `claude --prompt` or cross-machine via SSH/remote dispatch)
- Monitors progress, detects stalls, reassigns on failure
- Operates on the same machine or across machines — the transport is
  identical

**Status:** Not supported. Requires all of flavors 1-3 plus the ability to
launch and monitor sessions programmatically. The orchestrator is a
privileged peer on the same message bus, not a separate system.

### Decision: Org-Scoped Commands with Org-Unique TTYs (biff-8l4k)

The unlock is allowing biff to operate cross-repo within an organization.
A user who has access to multiple repos can interact in any repo's biff
scope from any repo. The key design choice that makes this clean:

**TTY names stay per-repo. Cross-repo addressing resolves by querying
visible repos in parallel.**

A user can have `tty1` in biff and `tty1` in beadle — these are
different sessions. `@user:tty1` resolves by querying each visible repo's
KV in parallel and returning the first match. If ambiguous, the user can
qualify with a repo filter. Org-wide TTY uniqueness was considered but
rejected: it requires an org-wide KV scan on every session startup, which
is too slow on hosted NATS and couples session identity to peer config.

#### Command Scoping

| Command | Default scope | Narrowing |
|---------|--------------|-----------|
| `/who` | visible repos | `repo="X"` |
| `/wall` | visible repos | `repo="X"` |
| `/write @user:tty` | visible repos (parallel query) | n/a |
| `/talk @user:tty` | visible repos (parallel query) | n/a |
| `/finger @user` | visible repos (parallel query) | n/a |
| `/write @user` | current repo only | n/a |

Cross-repo commands query each visible repo's KV in parallel using
server-side `subjects_filter`. No org-wide scan needed.

#### Example Scenario

Repos A–D belong to organization Foo. User 1 has access to A and B.
These repos have a dependency relationship.

1. User 1 is working in Repo A and needs a change in Repo B.
2. `/who` shows sessions across both A and B (with repo as a column).
3. User 1 sees User 2 is active in Repo B on `tty4`.
4. `/write @user2:tty4 "Need the new parser API exported"` — works
   from Repo A because biff queries visible repos in parallel.
5. `/talk @user2:tty4` to clarify the interface details in real time.

No context switching. No leaving the current session. No `@repo` noise.

#### `/who` Output (Cross-Repo)

```text
USER     TTY   REPO    BRANCH     PLAN                  IDLE
kai      tty1  biff    main       DES-030 discussion    0s
kai      tty3  vox     feat/mood  new TTS mood          5m
eric     tty4  quarry  main       indexer refactor       2m
eric     tty5  biff    fix/relay  connection pool        30s
```

Repo is a column, not part of the address. Filtering: `/who @biff`
shows only the biff rows.

#### `/wall` Behavior

`/wall "deploying biff v1.4.0"` — broadcasts to all repos the user has
access to. Appropriate because wall announcements (deploys, freezes,
outages) typically affect the whole organization.

`/wall @biff "relay going down for maintenance"` — scoped to sessions
in the biff repo only.

### Decision: Cross-Repo Addressing Requires TTY

Messages use WORK_QUEUE retention with POP semantics — once consumed,
they are gone. This creates a correctness constraint for cross-repo
messaging:

**Bare `@user` addressing is repo-local. Cross-repo requires `@user:tty`.**

#### Why

A targeted message (`@user:tty`) is safe cross-repo because:

1. Biff queries each visible repo's KV in parallel to find the tty.
2. On ambiguity (same tty_name in multiple repos), prefers the
   sender's own repo.
3. Publishes to `biff.{target_repo}.inbox.{user}.{tty}` — the target
   repo's subject, not the sender's.
4. The target's consumer — scoped to their repo — picks it up.
5. No other session can consume it because the subject is tty-specific.

A broadcast message (`@user` without tty) cannot work cross-repo because:

1. No tty means no way to determine which repo's subject to publish to.
2. The target user may have sessions in multiple repos.
3. Publishing to the sender's repo is wrong if the target is elsewhere.
4. Publishing to all repos creates duplicate consumption — whichever
   session reads first destroys the message for other sessions.

#### NATS Subject and KV Design

**KV keys keep `{repo}` — presence is queried per-repo, not org-wide.**
The peer config declares which repos to query; `get_sessions()` does N
parallel `subjects_filter` calls (one per visible repo), each server-side
filtered. No key scheme change needed.

| Concern | Scope | Key/Subject scheme | Repo in key? |
|---------|-------|--------------------|--------------|
| **Presence (KV)** | Per-repo, queried in parallel | `{repo}.{user}.{tty}` | Yes (unchanged) |
| **Message subjects** | Repo-scoped | `biff.{repo}.inbox.{user}.{tty}` | Yes (unchanged) |
| **Message consumers** | Repo-scoped | Consumer filters on `biff.{repo}.inbox.>` | Yes (unchanged) |
| **Wall (KV)** | Per-repo | `{repo}.wall` | Yes (unchanged) |
| **Talk notify** | Repo-scoped | `biff.{repo}.talk.notify.{user}` | Yes (unchanged) |

Cross-repo `/write @user:tty` works by querying session KV across
visible repos (parallel per-repo queries), finding the target's repo,
then publishing to the *target's* repo subject. The sender crosses the
repo boundary at publish time. The consumer never changes.

#### Cross-Repo Write Flow

```text
User 1 (repo A) → /write @user2:tty4 "need the parser API"

1. Look up tty4 in org-wide session KV → belongs to user2, repo B
2. Publish to biff.B.inbox.user2.tty4  (repo B's subject)
3. User 2's consumer in repo B picks it up on /read
```

The sender's repo is irrelevant to delivery. The target's repo —
derived from the tty lookup — determines the subject.

#### Addressing Rules

| Address form | Same-repo | Cross-repo | Mechanism |
|-------------|-----------|------------|-----------|
| `@user` | Yes | No | Publish to sender's repo subject |
| `@user:tty` | Yes | Yes | Look up tty → target repo → publish to target's repo subject |

#### `/talk` Cross-Repo

Same rule: `/talk @user:tty` works cross-repo because the talk
notification subject includes repo, and the tty lookup resolves which
repo to use. Bare `/talk @user` is repo-local.

### Decision: Per-Repo Peer List

Each repo has a config listing which other repos it collaborates with.
This list controls visibility and reachability — a session only sees
sessions in repos on its peer list, and can only send cross-repo
messages to those repos. The peer list is not necessarily symmetrical:
repo A may list repo B as a peer without repo B listing repo A.

The peer list lives in per-repo config (`.biff/config` or equivalent).
It is not derived from NATS credentials or GitHub org membership.
Explicit configuration means the user controls exactly which repos are
visible from each working context.

#### Visibility Rules

- `/who` shows sessions in the current repo plus all peer repos.
- `/who @repo` filters to a specific repo (must be current or a peer).
- `/write @user:tty` resolves the tty via org-wide session KV, but
  delivery only succeeds if the target's repo is the current repo or
  a listed peer.
- `/wall` broadcasts to the current repo plus all peer repos.
- `/wall @repo` targets a specific repo (must be current or a peer).
- Bare `@user` addressing is always current-repo only (no peer
  expansion).

#### Example Config

```text
# .biff/config in the biff repo
peers = vox, lux, quarry, punt-kit
```

From a biff session, `/who` shows sessions in biff, vox, lux, quarry,
and punt-kit. `/write @eric:tty4` works if eric's tty4 is in any of
those repos. A session in z-spec would not be visible unless z-spec is
added to the peer list.

### Decision: Cross-Repo Is NATS-Only

`LocalRelay` (file-based, `.biff/` directory) is test infrastructure.
It does not need to support cross-repo. Cross-repo messaging requires
`NatsRelay`. This keeps the `LocalRelay` simple and avoids introducing
a `~/.punt-labs/biff/` shared directory for the file-based path.

### Decision: No Migration

KV keys stay as `{repo}.{user}.{tty}` — no key scheme change, no
migration needed. The only new data is the `repo` field on `UserSession`
(defaults to empty, backfilled on first tool call) and the `[peers]`
section in `.biff` config.

### What Must Change

The core change is **multi-repo querying**: commands query multiple repos
in parallel using the existing `subjects_filter` mechanism. No KV key
scheme changes. No org-wide scans.

1. **Peer list config** — `[peers]` section in `.biff` listing peer
   repos. `visible_repos` computed property on `BiffConfig` returns
   `{self.repo_name, *self.peers}`. Peers are ephemeral — can change
   mid-session.

2. **`repo` field on `UserSession`** — metadata for display (REPO
   column in `/who`). Set at session creation, backfilled on pre-upgrade
   sessions. Not part of the KV key.

3. **`get_sessions_for_repos(repos)`** — new NatsRelay method. Runs N
   parallel `stream_info` calls with `subjects_filter` scoped to each
   repo (`$KV.{bucket}.{repo}.>`), then N parallel `kv.get()` batches.
   Each query is server-side filtered — fast on hosted NATS.

4. **Cross-repo publish** — `_subject_for_key` accepts an optional
   `target_repo` override. When resolving `@user:tty` for a cross-repo
   write, query session KV across visible repos, find the target's repo,
   verify it is in the peer list, and publish to the target's repo
   subject.

5. **`/who` and `/wall` commands** — gain `repo` parameter for
   filtering. Default scope widens to `visible_repos`. `/who` shows
   repo as a column.

6. **Wall broadcast** — `/wall` writes to `{repo}.wall` for each repo
   in `visible_repos`. `/wall repo="X"` writes to a single repo.

7. **TTY assignment** — stays repo-scoped. A user can have `tty1` in
   biff and `tty1` in beadle. Cross-repo addressing uses `@user:tty`
   which resolves by querying visible repos — ambiguity resolved by
   first match or repo qualification.

### What Does Not Change

- The formal session model (`docs/specs/session-model.tex`) — already correct
- The addressing syntax — `@user` and `@user:tty` unchanged
- The NATS relay architecture (shared streams, DES-016) — already supports
  multi-repo on a single NATS deployment
- Message subjects — `biff.{repo}.inbox.{user}.{tty}` unchanged
- Message consumers — still scoped to `biff.{repo}.inbox.>` (unchanged)
- `LocalRelay` — remains repo-scoped, test-only
- The BSD command vocabulary — `/who`, `/write`, `/wall`, `/finger` all
  generalize naturally to wider scope
- The security model — human-in-the-loop, explicit permissions, audit trail

### Decision: KV Keys Stay Repo-Scoped (Revised)

**Date:** 2026-03-14
**Status:** DECIDED — supersedes the `{user}.{tty}` key scheme in the
original biff-8l4k implementation.

The first implementation of cross-repo presence (PR #131) changed KV
keys from `{repo}.{user}.{tty}` to `{user}.{tty}`, making
`get_sessions()` do an org-wide wildcard scan. This was deployed and
tested live between biff and beadle repos on Synadia Cloud. Result:
**unacceptably slow.** Every `/who`, `/finger`, and `/write` triggered a
full KV bucket enumeration — N round-trips to the cloud for N sessions
across all repos, not just visible ones.

**Root cause of the design error:** conflating KV key scheme with
visibility scope. Org-wide visibility does not require org-wide keys.
The peer config already declares which repos to query — the KV layer
should query those repos individually using server-side `subjects_filter`,
not dump everything and filter client-side.

**What NATS KV offers for this pattern:**

- `subjects_filter` on `stream_info` — server-side key enumeration by
  prefix. Fast, no client-side waste. This is what we had pre-DES-030.
- `watchall()` — push-based local materialization. Canonical NATS pattern
  for maintaining a local cache. Already used by the KV watcher for wtmp.
- No server-side "get all values" primitive exists. `watchall()` is the
  intended mechanism, not a workaround.
- Direct Get Batch (NATS 2.11) exists server-side but nats.py does not
  expose it yet.

**Corrected design:**

- KV keys: `{repo}.{user}.{tty}` (unchanged from pre-DES-030)
- `get_sessions_for_repos(repos)`: N parallel `subjects_filter` queries,
  one per repo. Server-side filtered. CLI stays fast.
- `repo` field on `UserSession`: display metadata, not structural
- TTY assignment: repo-scoped (not org-wide)
- Peer groups: ephemeral config, can change mid-session
- Write-through cache on NatsRelay: secondary optimization for MCP server
  path (long-lived process benefits from `watchall()`-backed cache)

**Lesson:** Do not change a data structure's key scheme without
understanding the performance contract the existing scheme serves. The
`{repo}` prefix in KV keys was not just organizational — it was the
server-side query boundary that made reads O(repo-sessions) instead of
O(all-sessions).

### Open Questions (Flavor 4, Future)

1. **Orchestrator trust:** When a boss Claude launches a worker Claude,
   what permissions does the worker inherit? Can the boss read the worker's
   output? Can it terminate the worker? This intersects with biff's
   existing `mesg y/n` permission model.

2. **Bead distribution:** Should the orchestrator use beads directly
   (assign beads to sessions) or a separate task queue? NATS JetStream is
   a natural fit for work distribution, and beads already have assignee
   fields.

### Relationship to Session Model

The Z specification in `docs/specs/session-model.tex` models the state space:
what entities exist and what invariants hold. This design entry is the
use-case complement: what coordination patterns real users need and what
implementation changes they require. The spec is already ahead of the
implementation — it models cross-repo scenarios
(`OpenSession(s6, server, punt-labs, quarry, main, kai)`) that the code
cannot yet support.

### Next Steps

All blocking questions resolved. Implementation sequence:

1. Add `[peers]` config to `.biff` with `visible_repos` property
2. Add `repo` field to `UserSession` (metadata, not key scheme)
3. Add `get_sessions_for_repos()` — parallel per-repo server-side queries
4. Cross-repo publish (query visible repos → resolve tty → publish to target subject)
5. `/who` and `/wall` with repo column and cross-repo visibility
6. Test end-to-end between peered repos
7. Future: `/dispatch` or equivalent for launching sessions (flavor 4)

---

## DES-031: PreToolUse Gate — `additionalContext` Not `permissionDecision`

**Date:** 2026-03-15
**Status:** Settled
**Supersedes:** DES-026 (field name fix remains valid; decision type changed)

### Problem

The PreToolUse Edit/Write gate (plan + bead check) used
`"permissionDecision": "ask"` to nudge Claude into setting a plan before
editing files. This caused every Edit and Write call to trigger a user-facing
permission prompt — identical in appearance to a Claude Code permission prompt —
even when `acceptEdits` mode was active. The result was 30-40 permission
approvals per session, making Claude Code unusable for normal development.

The bug was misdiagnosed across 10+ sessions as a Claude Code platform issue
(punt-kit DES-017 investigation). Root cause was identified via controlled
testing with a clean repo: disabling biff eliminated the prompts.

### Root Cause

`permissionDecision: "ask"` is part of the **permission system**, not the
**context system**. It tells Claude Code "ask the user whether to allow this
tool call" — which produces the same UI as a missing permission rule. The
`acceptEdits` mode cannot override a hook that explicitly requests `ask`.

The original design intent (biff-nxtb, DES-026) was a soft nudge: "suggest
setting a plan, but don't block." The implementation used `deny` initially
(DES-026), then downgraded to `ask` to be less aggressive. Neither achieves
the design intent — both interact with the permission system rather than the
context system.

### Fix

Replace `permissionDecision: "ask"` with `additionalContext`:

```python
# Before (DES-026): hijacks permission system, prompts user
{
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": "Set a plan before editing files.",
    }
}

# After (DES-031): injects context, no user prompt
{
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "additionalContext": "Set a plan before editing files.",
    }
}
```

`additionalContext` injects the suggestion into Claude's context as a system
message. Claude sees the nudge and can comply — but the user is never prompted.

### Trade-offs

| Mechanism | User prompt? | Model sees reason? | Blocks tool? |
|-----------|-------------|-------------------|-------------|
| `deny` | No (hard block) | Yes (`permissionDecisionReason`) | Yes |
| `ask` | **Yes** (permission dialog) | Yes (`permissionDecisionReason`) | User decides |
| `additionalContext` | **No** | Yes | No |

`additionalContext` is the only mechanism that achieves "nudge without blocking
or prompting." If a hard gate is ever needed (e.g., preventing edits to
protected files), `deny` is correct. `ask` has no valid use case for
hook-driven workflow nudges — it should only be used when the user genuinely
needs to make a per-call security decision.

### Rules

1. Never use `permissionDecision: "ask"` for workflow nudges.
2. Use `additionalContext` for suggestions that the model should follow but
   the user should not be interrupted for.
3. Use `permissionDecision: "deny"` only for hard security gates where the
   tool must not execute.

## DES-032: Lux Session Status Dashboard — File-Based Coupling

**Date:** 2026-03-15
**Status:** Settled

### Problem

The statusline command receives rich session JSON from Claude Code every few
seconds (workspace, context window, cost) but discards it after formatting two
lines of text. Meanwhile, Lux provides a visual display surface. How should the
session data reach the lux applet?

### Decision

File-based coupling via `~/.punt-labs/biff/session-data/{session_key}.json`. The
statusline tees raw stdin JSON to disk before parsing. The lux applet reads
it on a 5-second interval.

### Alternatives Considered

1. **Shared memory / IPC between statusline and applet.** Rejected: the
   statusline is a short-lived subprocess invoked by Claude Code. No long-lived
   process to share state with.
2. **MCP server pushes session data to lux.** Rejected: the MCP server never
   sees the raw session JSON — Claude Code sends it to the statusline command
   via stdin, not to the MCP server.
3. **Lux applet calls Claude Code API for session data.** Rejected: no such API
   exists.

### Architecture

```text
Claude Code --stdin JSON--> statusline.py
                              |-- renders status bar (existing)
                              +-- atomic_write -> ~/.punt-labs/biff/session-data/{key}.json

MCP server tools --> _write_unread_file -> ~/.punt-labs/biff/unread/{key}.json

Lux applet thread (every 5s):
  |-- reads session-data file
  |-- reads unread file
  |-- build_status_elements() -> [Element, ...]
  +-- client.show_async() -> Lux display
```

### Key Decisions

1. **Daemon thread, not asyncio task.** The lux applet uses `LuxClient` (sync
   socket I/O with its own listener thread). Running it in the asyncio event
   loop would require wrapping every call in `run_in_executor`. A daemon thread
   is simpler and avoids blocking the event loop.
2. **Typed elements via punt-lux.** `build_status_elements()` returns
   `list[Element]` using `TextElement`, `ProgressElement`, `SeparatorElement`
   from `punt_lux.protocol`. Compile-time validation catches typos in element
   construction.
3. **Optional dependency.** `punt-lux` is in `[project.optional-dependencies]`
   under `[lux]`. Import is guarded by `try/except ImportError`. When absent,
   the applet silently does not start.
4. **Extracted shared types.** `SessionUnread`, `DisplayItemView`,
   `read_session_unread`, and `parse_display_items` moved from `statusline.py`
   to `src/biff/unread.py` to avoid duplication between the statusline and the
   lux applet.
5. **Extracted `is_lux_enabled`.** Moved from `hook.py` to `_stdlib.py` since
   it uses only stdlib (Path, str ops) and is needed by both hooks and the
   integration module.

### Rules

1. The statusline must tee raw JSON before parsing — never re-serialize.
2. The lux applet must tolerate missing or corrupt session-data files.
3. `build_status_elements` is a pure function (no I/O) for testability.
4. The daemon thread must be joined with a timeout on shutdown.

---

## DES-033: Lux Applet Multi-Session Architecture

**Superseded:** `biff serve` was removed (PR 699, PL-1670 part 3); see DES-103. `biff mcp` is the only MCP server process.

**Date:** 2026-03-16
**Status:** IN PROGRESS

### Architecture

The biff lux applet follows the lux-975 (GitHub widget) pattern:

1. **Shared frame, per-session scenes.** All biff MCP servers render into a
   single `frame_id="biff-session"` frame. Each session sends its own scene
   with a unique `scene_id` = `biff-status-{repo}-{tty}` (e.g.,
   `biff-status-biff-tty1`, `biff-status-lux-tty7`).

2. **Each MCP minds its own data.** A session reads only its own
   `session-data/{find_session_key()}.json` and `unread/{key}.json`. No
   cross-repo reads. Peers are for relay routing, not applet data.

3. **Stacked layout.** Scenes use `frame_layout="stack"` (lux PR #77) so lux
   renders them as collapsible sections, not tabs. Each section title is
   `{repo}:{tty}`.

4. **Element ID namespacing.** Element IDs are prefixed with `{tty}-` (e.g.,
   `tty1-identity`, `tty2-ctx-bar`) so `update_async` patches target the
   correct elements when multiple sessions coexist.

5. **Steady-state uses `update_async`.** The initial render sends
   `show_async` (creates the scene). Subsequent 5-second ticks send
   `update_async` patches when the element structure hasn't changed. This
   preserves z-order and minimized state (lux PR #76 removed focus-on-update).

### Runtime facts

- Claude Code invokes `biff mcp` (stdio) per session via the plugin.
- Each `biff mcp` process runs `_active_lifespan` → `_start_lux_applet`.
- `biff serve` (PID-based daemon) is a separate process; it also runs
  `_active_lifespan` if present, but is NOT the Claude Code MCP server.
- All processes share the same installed binary (`~/.local/bin/biff`).
  There is no distinction between "dev" and "prod" code at runtime — the
  wheel installed via `uv tool install` is the single source.
- `find_session_key()` walks to the topmost `claude` ancestor PID. This PID
  keys both `session-data/{pid}.json` (written by the statusline hook) and
  the applet's data reads.
- `is_lux_enabled()` reads `.punt-labs/lux.md` from `find_git_root()`. Both
  biff and lux repos have `display: "y"`.

### Open issue

**Resolved.** Root cause was lux frames being single-owner
(`display.py:1913`) — the first client to send a scene became the owner and
subsequent clients were rejected. Fixed in lux PR #81 (shared frame
ownership, punt-lux 0.15.0). Multi-session stacking confirmed working:
per-tty scenes render as collapsing headers in the shared frame.

**Remaining cosmetic issue:** Collapsing headers show raw `scene_id`
(e.g., `biff-status-biff-tty4`) instead of `scene.title` (e.g.,
`biff:tty4`). This is a lux-side rendering detail — the stack layout
should use `scene.title` as the header label.

### Rules

1. Scene IDs must be per-session (`{repo}-{tty}`), not per-repo.
2. Frame layout must be `"stack"`, not tabs.
3. Element IDs must be namespaced by tty to avoid patch collisions.
4. Do not render when `repo` is empty (session data not yet written).
5. `update_async` for steady-state; `show_async` only on structure change.

---

## DES-034: Org-Based Peer Discovery via `stream_info` Subject Enumeration

**Date:** 2026-03-17
**Status:** Settled
**Extends:** DES-030 (cross-repo coordination)

### Context

Biff's `.biff` config requires listing peer repos individually:

```toml
[peers]
repos = ["punt-labs/beadle", "punt-labs/lux", "punt-labs/vox", ...]  # 14 repos
```

All 14 are `punt-labs/*`. Adding `orgs = ["punt-labs"]` would auto-discover
repos from NATS KV subject metadata, eliminating per-repo config maintenance.

DES-030 decided on repo-scoped KV keys (`{repo}.{user}.{tty}`) with N parallel
per-repo `stream_info` queries. The key question for org discovery: can a single
`stream_info` with `subjects_filter="$KV.biff-sessions.punt-labs__>"` replace
the N per-repo calls without degrading `/who`, `/finger`, and `/write` latency?

### Performance Spike Results

Benchmark against Synadia Cloud (hosted NATS), measuring the **full end-to-end
operations** that `/who` and `/write` perform:

- `/who` path: `stream_info` (discover subjects) then N × `kv.get` (fetch sessions)
- `/write` path: same as `/who` (resolve target) + `js.publish` (deliver message)

Three approaches tested:

- **A) Current**: N parallel `_get_sessions_for_repo` calls (each = `stream_info` +
  parallel `kv.get` for that repo's sessions)
- **B) Org discovery only**: single `stream_info` with org-scoped `subjects_filter`
- **C) Org combined**: single `stream_info` (discover all repos) then parallel `kv.get`
  for ALL discovered sessions in one `asyncio.gather`

#### `/who` Results (discover + fetch all session values)

| Scale | A (current) p50 | C (org) p50 | Delta p50 | A p95 | C p95 | Delta p95 |
|-------|---------|---------|-------|-------|-------|-------|
| 3 repos, 6 sessions | 61ms | 26ms | -57% | 104ms | 31ms | -70% |
| 15 repos, 30 sessions | 116ms | 32ms | -73% | 178ms | 183ms | +3% |
| 15 repos, 45 sessions | 95ms | 24ms | -74% | 174ms | 28ms | -84% |

#### `/write` Results (resolve target + publish)

| Scale | D (current) p50 | E (org) p50 | Delta p50 | D p95 | E p95 | Delta p95 |
|-------|---------|---------|-------|-------|-------|-------|
| 3 repos, 6 sessions | 96ms | 24ms | -75% | 343ms | 41ms | -88% |
| 15 repos, 30 sessions | 146ms | 25ms | -83% | 388ms | 28ms | -93% |
| 15 repos, 45 sessions | 244ms | 25ms | -90% | 444ms | 39ms | -91% |

**Why the org approach is faster:** The current approach fires 15 parallel
`stream_info` requests multiplexed on one TCP connection — they queue behind
each other on the NATS request-reply path. The org approach does 1 `stream_info`
(1 round trip) then fires 30-45 parallel `kv.get` calls. Replacing 15 index
scans with 1 broader scan is the core win.

### Decision

Add `[peers].orgs` config field. At session startup, a single `stream_info` with
org-scoped `subjects_filter` discovers all repos with active sessions under that
org prefix. Discovered repos are merged with explicit `[peers].repos` into
`visible_repos`.

### What Does Not Change

- **KV key scheme**: `{repo}.{user}.{tty}` — unchanged (DES-030 settled this)
- **Per-repo session fetch**: `kv.get()` calls still fetch individual session
  values — org discovery replaces the *enumeration* step, not the *read* step
- **DES-030 rejection of wildcard KV *value* reads**: still rejected. This uses
  subject-only metadata from `stream_info`, not value fetches
- **Explicit `repos` config**: still supported. `orgs` is additive — the union
  of explicit repos and org-discovered repos forms `visible_repos`

### Implementation

1. **Config**: `[peers].orgs` in `.biff` (list of org prefixes)
2. **Model**: `orgs: tuple[str, ...]` on `BiffConfig`
3. **NatsRelay**: `discover_repos_for_org(org_prefix)` — single `stream_info`,
   extract repo names from subject metadata, return `frozenset[str]`
4. **Lifespan**: call `discover_repos_for_org()` at startup for each org, merge
   with explicit peers, store as `visible_repos` on app state
5. **Callsites**: replace `state.config.visible_repos` with `state.visible_repos`
   (property that combines config repos + org-discovered repos)

### Alternatives Rejected

**KV `watchall()` for org-wide presence cache.** Push-based materialization
would give sub-millisecond reads after warm-up, but adds complexity (watcher
lifecycle, stale cache on disconnect). The `stream_info` approach is 24-32ms
at realistic scale — fast enough for interactive commands. `watchall()` remains
a future optimization if latency requirements tighten.

**Per-session discovery (no caching).** Running org discovery on every `/who`
call wastes a round trip when the repo set changes rarely. Discover once at
startup, refresh on-demand or on reconnect.

### Benchmark Script

`.tmp/bench_cross_repo.py` — connects to hosted NATS, creates test sessions,
times all three approaches at multiple scales. Run with:

```bash
BIFF_TEST_NATS_URL=tls://connect.ngs.global \
BIFF_TEST_NATS_CREDS=src/biff/data/demo.creds \
uv run python .tmp/bench_cross_repo.py
```

---

## DES-035: Atomic TTY Name Reservation via NATS KV `create()`

**Date:** 2026-03-29
**Status:** SETTLED
**Topic:** How tty names are assigned and guaranteed unique across all repos
**Related:** DES-002 (session key format), DES-007a (slug-based namespace),
DES-008 (long-lived sessions), DES-016 (shared NATS streams),
DES-030 (multi-agent coordination), DES-034 (org-based discovery)

### The Problem

TTY names (the human-readable `tty1`, `tty2`, etc.) are assigned via an
optimistic write-yield-verify algorithm in `tty.py`. This is fundamentally
broken for three independent reasons:

1. **Scope mismatch.** CLI session startup and the `/tty` tool call
   `assign_unique_tty_name()` without `visible_repos` — they see only
   their own repo's sessions. Two repos independently assign "tty1" to
   the same identity. `/who` then shows two rows with the same address
   (`@claude-puntlabs:tty1`) but different repos. Safety scripts cannot
   distinguish them.

2. **TOCTOU race.** Even with cross-repo visibility, two processes
   starting simultaneously can both read "no tty1 exists" before either
   writes. The `asyncio.sleep(0)` yield only helps coroutines in the
   *same* event loop — not separate processes on different machines.

3. **Two conflicting collision strategies.** `assign_unique_tty_name()`
   uses "first writer wins, others retry." `verify_tty_name()` uses
   "deterministic tie-breaking via lowest session key." Having both
   means neither is trusted to be sufficient.

### Invariant

**Every `(user, tty_name)` pair is globally unique across all repos sharing
a NATS relay.** If `@kai:tty2` appears in `/who`, there is exactly one
session behind that address — regardless of which repo it runs in.

### Design

Replace optimistic write-yield-verify with **atomic reservation via NATS
KV `create()`**. `create()` is a server-side CAS operation: it succeeds
only if the key does not already exist (or was previously deleted). No
client-side coordination, no yield tricks, no dual collision strategies.

#### New KV Bucket: `{stream_prefix}-names`

Name reservations live in a **separate** KV bucket from sessions.

| Property | Value |
|----------|-------|
| Bucket name | `{stream_prefix}-names` (e.g., `biff-names`) |
| Key format | `{user}.{tty_name}` (two tokens, no repo prefix) |
| Value | session key (`{user}:{hex_tty}`) |
| TTL | `_KV_TTL` (3 days, same as sessions) |
| Max bytes | 1 MiB (names are ~30 bytes each) |

**Why a separate bucket, not the sessions bucket:**

- The sessions bucket key format is `{repo}.{user}.{tty_hex}`. Org
  discovery (`_discover_repos_for_org_inner`) parses the first dot-token
  as a repo name. A name reservation key `{user}.name.{tty_name}` would
  create phantom repos in org discovery output.
- Separate TTL/size controls. Session data is ~500 bytes; name reservations
  are ~30 bytes.
- Clean enumeration: `stream_info` with `$KV.{bucket}.{user}.>` returns
  only name reservations, no session data mixed in.

Cost: one additional NATS stream (KV buckets are backed by streams).
Current usage is 3 shared streams (DES-016). Synadia Cloud R1 limit is 25.

**Why keys are NOT repo-scoped:** The invariant is that `@kai:tty2` is
globally unique. Repo-scoping the reservation would allow two repos to
both reserve `@kai:tty2` — defeating the purpose.

#### Assignment Flow

```text
claim_tty_name(relay, user, session_key, preferred=None) -> str:
  1. Enumerate existing names for user:
     stream_info(subjects_filter="$KV.{names_bucket}.{user}.>")
     → extract tty_name from each subject
  2. Compute candidate:
     if preferred: candidate = preferred
     else: candidate = lowest ttyN not in existing set
  3. Try kv.create("{user}.{candidate}", session_key):
     success → return candidate
     KeyWrongLastSequenceError → candidate is taken
  4. On failure: increment N (or error for custom names), goto 3
  5. After max retries: raise (do not silently return a duplicate)
```

**Error handling:** `nats-py`'s `kv.create()` raises
`KeyWrongLastSequenceError` on collision — not a fictional
`KeyAlreadyExistsError`. After `kv.delete()`, a DEL tombstone remains
until it ages out, but `create()` detects tombstones and succeeds via
the update-at-last-revision path. This means `release → re-claim` works
correctly.

#### Cleanup Flow

```text
release_tty_name(relay, user, tty_name):
  kv.delete("{user}.{tty_name}")
  suppress KeyNotFoundError (idempotent)
```

Called from:

- Session cleanup (`delete_session` in `cli_session.py` and `app.py` lifespan)
- SessionEnd hook (`biff hook claude-code session-end`)
- TTL expiry handles crash cases (no cleanup runs)

#### Heartbeat

The reservation key must be refreshed alongside the session heartbeat to
prevent TTL expiry during long-running sessions. `heartbeat()` uses a
compare-and-set (CAS) refresh: read the current owner, verify it matches
our session key, then update at the last revision. This prevents a stale
session from overwriting a reservation that was legitimately reclaimed by
another session after TTL lapse.

```python
entry = await names_kv.get(key)
if entry.value.decode() != session_key:
    return  # another session owns this name now
await names_kv.update(key, session_key.encode(), last=entry.revision)
```

One additional KV read+write per heartbeat (~every 60s). Negligible overhead.

#### Relay Protocol Extension

```python
class Relay(Protocol):
    async def reserve_tty_name(
        self, user: str, name: str, session_key: str
    ) -> bool: ...
    async def release_tty_name(self, user: str, name: str) -> None: ...
    async def refresh_tty_reservation(
        self, user: str, name: str, session_key: str
    ) -> None: ...
    async def list_reserved_names(self, user: str) -> list[str]: ...
    async def get_tty_reservation_owner(self, user: str, name: str) -> str | None: ...
```

| Relay | Implementation |
|-------|---------------|
| `NatsRelay` | NATS KV `create()` / `delete()` / CAS `update()` / `stream_info` |
| `LocalRelay` | `open(path, "x")` (`O_CREAT \| O_EXCL`) lockfile at `{data_dir}/ttyname-{user}-{name}.lock` |
| `DormantRelay` | `reserve` returns `True` unconditionally; others are no-ops |

The `O_CREAT | O_EXCL` lockfile for `LocalRelay` provides the same
atomicity guarantee on POSIX — `open()` fails if the file exists.

#### What Gets Deleted

| Component | Action |
|-----------|--------|
| `assign_unique_tty_name()` | Replaced by `claim_tty_name()` |
| `verify_tty_name()` | Deleted — no second verification needed |
| `/tty` tool repo-local duplicate loop (lines 47-60) | Deleted — reservation is sole authority |
| `visible_repos` parameter on assignment | Gone — reservation keys are global by construction |

#### What Gets Modified

| Component | Change |
|-----------|--------|
| `tty.py` | New `claim_tty_name()` using relay protocol methods |
| `nats_relay.py` | New `biff-names` bucket, 4 new methods, heartbeat extension |
| `relay.py` | 4 new protocol methods + `LocalRelay` / `DormantRelay` impls |
| `cli_session.py` | Call `claim_tty_name()`, `release_tty_name()` in cleanup |
| `server/app.py` | Call `claim_tty_name()`, `release_tty_name()` in lifespan |
| `server/tools/tty.py` | Call `claim_tty_name(preferred=name)`, remove duplicate loop |
| `nats_relay.py` `purge_data()` | Skip `biff-names` — names are global, expire via TTL |

### Migration

No migration script. Same stance as DES-007: sessions rebuild on next
restart. Existing sessions have `tty_name` in their `UserSession` KV
entry but no corresponding reservation key. On restart, `claim_tty_name()`
creates the reservation. If two sessions currently share a name (the bug
this fixes), the first to restart wins; the second gets the next available
name. This is the correct behavior.

### Alternatives Rejected

**Fix scope only (pass `visible_repos` everywhere).** Closes the scope
gap (problem 1) but leaves the TOCTOU race (problem 2) and dual collision
strategies (problem 3). A point fix that doesn't eliminate the class of
bug — we'd be back here when two machines start simultaneously.

**Distributed lock (advisory lock on a NATS key).** Over-engineered.
`create()` is a lock in a single atomic operation. Advisory locks require
acquire/release lifecycle management and are harder to make crash-safe.

**Encode repo in tty name (e.g., `biff-tty1`).** Changes the user-facing
address format. Addresses become `@kai:biff-tty1` — ugly, leaks
implementation details, and doesn't actually guarantee uniqueness (two
repos could still pick the same number independently if using a repo
prefix instead of a global reservation).

### Test Plan

| Tier | Test | Verifies |
|------|------|----------|
| 1 (unit) | `claim_tty_name` with mock relay: sequential claims → distinct names | Basic assignment |
| 1 (unit) | `claim_tty_name(preferred="deploy")` when "deploy" is taken → error | Custom name collision |
| 2 (integration) | Two sessions start, both get distinct tty names | In-process concurrency |
| 3b (NATS E2E) | Two `NatsRelay` instances, concurrent `reserve_tty_name` → one wins, one loses | Cross-process atomicity |
| 3b (NATS E2E) | `release_tty_name` then `reserve_tty_name` on same name → succeeds | Tombstone handling |
| 3b (NATS E2E) | `reserve_tty_name` heartbeat refreshes TTL | TTL management |
| 1 (unit) | `LocalRelay.reserve_tty_name` with concurrent threads → no collision | Filesystem atomicity |

### Build Sequence

#### Phase 1: Infrastructure (relay protocol + bucket provisioning)

Files: `relay.py`, `nats_relay.py`

- Add 4 methods to `Relay` protocol
- Implement on `DormantRelay`, `LocalRelay`, `NatsRelay`
- Provision `biff-names` bucket in `_open_connection()`
- Add `"name"` to `RESERVED_KV_NAMESPACES`
- Extend `reset_infrastructure()` to purge `biff-names`

#### Phase 2: Core logic (replace assignment algorithm)

Files: `tty.py`

- New `claim_tty_name(relay, user, session_key, preferred=None) -> str`
- Delete `assign_unique_tty_name()` and `verify_tty_name()`
- Update `next_tty_name()` (pure function, unchanged — still computes
  lowest available N from a list of existing names)

#### Phase 3: Call sites (wire new logic into session lifecycle)

Files: `cli_session.py`, `server/app.py`, `server/tools/tty.py`

- Replace `assign_unique_tty_name()` calls with `claim_tty_name()`
- Remove `verify_tty_name()` call in `cli_session.py`
- Remove repo-local duplicate loop in `/tty` tool
- Add `release_tty_name()` to all cleanup paths
- Add `refresh_tty_reservation()` to heartbeat

#### Phase 4: Tests

Files: `tests/test_tty.py`, `tests/test_integration/`, `tests/test_nats_e2e/`

- Unit tests for `claim_tty_name` with mock relay
- Integration tests for concurrent sessions
- NATS E2E tests for cross-process atomicity
- Update existing tty tests that reference deleted functions

## DES-036: Two-Layer Message Polling and Auto-Poll on Write

**Date:** 2026-04-12
**Status:** PROPOSED
**Topic:** How biff ensures incoming messages are detected and acted upon
**Related:** DES-004 (description mutation), DES-020 (tools/list_changed),
DES-021 (NATS callback wakeup), biff-5esx (Channels adoption),
biff-m1i9 (persistent polling bead)
**Reference:** beadle DESIGN.md DES-015 (email polling architecture)

### The Problem

`tools/list_changed` is a metadata signal — it tells Claude Code that
tool descriptions changed, but it does NOT cause the model to act. An
MCP server can detect events autonomously, but detection alone is
useless without a mechanism that triggers the model to process them.

Today, biff users must manually run `/loop 5m /biff:read` every session
to poll for messages. Worse, when an agent sends `/biff:write @someone`,
there is no automatic mechanism to catch the response. The sender must
manually set up `/loop Nm /biff:read` after writing — tedious and
frequently forgotten.

### Design

Two independent layers, adopted from beadle's proven architecture
(DES-015).

#### Layer 1: Detection (MCP server, autonomous)

The MCP server owns a background loop that detects new messages and
fires `tools/list_changed`. Biff's `_active_tick` already does this.

Additions:

1. Persist the user's preferred tick interval to `.biff.local`
   (or a dedicated config path under `~/.punt-labs/biff/`).
2. On server startup, read the persisted interval and restore the loop.
3. Expose `set_poll_interval` and `get_poll_status` MCP tools for
   user control (matching beadle's interface).

#### Layer 2: Processing (Claude Code, durable CronCreate)

A durable CronCreate job fires `/biff:read` as a real prompt on a
schedule. This is what causes the model to actually read and act on
messages.

- `/loop 5m /biff:read` with `durable: true` persists to
  `.claude/scheduled_tasks.json` and survives session restarts.
- 7-day auto-expiry on recurring jobs is a known platform limitation.

#### Auto-poll on /write

When the `/biff:write` skill executes, it automatically sets up a
temporary polling loop to catch the response:

1. Check if a `/biff:read` cron already exists (avoid duplicates).
2. If not, create `/loop 5m /biff:read` with `durable: false` and
   a 1-hour TTL.
3. After 1 hour, the cron expires — the sender is no longer actively
   waiting for a response.

This eliminates the manual step entirely. Send a message, polling
starts, response arrives, polling expires.

#### Future: Channels replaces both layers

Claude Code Channels (`notifications/claude/channel`) lets the MCP
server push content directly into Claude's prompt queue:

```text
notifications/claude/channel {
  content: "New biff message from @rmh. Check /read."
}
```

When Channels ships as stable API:

- Layer 1 fires a channel notification instead of `tools/list_changed`
- Layer 2 (CronCreate) becomes unnecessary
- No `/loop`, no polling, no two-layer dance
- See biff-5esx for adoption plan

### Alternatives Rejected

**CronCreate only (no server-side persistence).** Session-only crons
die when Claude exits. The user must re-run `/loop` every session.
Durable crons survive restarts but auto-expire after 7 days. Neither
is sufficient alone — the server must also restore its own state.

**Server-side polling only (no CronCreate).** The server can detect
events but cannot cause the model to act. `tools/list_changed` updates
descriptions; the model sees updated unread counts but has no prompt
trigger to call `read_messages`. Detection without processing is
silent.

**SessionStart hook injects `/loop` guidance.** Fragile — depends on
the model following injected instructions. A durable CronCreate job
is deterministic: it fires whether or not the model reads the
guidance.

### Implementation Sequence

1. **Server-side interval persistence**: add `poll_interval` to
   `.biff.local`, read on startup, expose MCP tools.
2. **`/biff:write` auto-poll**: skill checks for existing cron,
   creates temporary 1-hour polling loop if absent.
3. **Documentation**: update CLAUDE.md to recommend durable `/loop`
   for persistent polling.
4. **Channels migration** (biff-5esx): when stable, replace both
   layers with direct channel notifications.

---

## DES-037: Zero-Config — Config Migration and Owner Derivation

> **Superseded in part by DES-094 (2026-11-26).** The Trust Assessment section and its hardening roadmap (org NATS accounts, GitHub
> token verification, end-to-end encryption) are replaced by signed events, NATS
> auth callout admission and owner attestation. See `docs/design/trust-model.md`.

**Date:** 2026-04-12
**Status:** SETTLED — implemented and shipped; `.biff` removed entirely in v1.13.1 (see CHANGELOG.md); the demo-relay default is superseded by DES-090
**Topic:** Move config to `.punt-labs/biff/`, YAML format, derive org
scope from git remote, make explicit config optional
**Related:** DES-007a (slug-based namespace), DES-012 (config file),
DES-034 (org discovery), biff-q2q2
**Spec:** `.tmp/q2q2-design-spec.md`

### Problem

Biff requires a `.biff` TOML file per repo with team roster, relay URL,
and org list before it can function. With 30 repos in an org, this is
antithetical friction. The team roster is a social hint that provides
no access control — NATS subject scoping (DES-007a) and org discovery
(DES-034) handle the actual visibility. The only user action to enable
biff should be `/biff enable` (see DES-052 for the committed-marker
enablement model that superseded the original per-user toggle).

### Design

Four changes eliminate the `.biff` requirement:

**1. Config moves to `.punt-labs/biff/`.** Two YAML files replace the
root-level `.biff` and `.biff.local`:

- `.punt-labs/biff/config.yaml` — tracked, shared team config.
- `.punt-labs/biff/config.local.yaml` — gitignored, per-user overrides.

This follows the ethos precedent (`.punt-labs/ethos/`). No dot-files at
the repo root. YAML, not TOML — consistent with the ethos ecosystem
(identities, teams, roles are all YAML).

**2. Two modes with targeted fallbacks.** If `config.yaml` exists,
its values are honored as-is. If absent, everything is derived (demo
relay, owner from remote). Two intentional fallbacks exist in explicit
mode: (a) when `config.yaml` omits `relay`, the demo relay + bundled
creds apply so `/biff enable` alone works; (b) when `config.yaml` omits
`peers.orgs`, the owner is derived from the git remote so writing a
relay-only config via `/biff:relay` doesn't silently break org
discovery. Explicit values in `config.yaml` always win; fallbacks fill
only the gaps.

**3. Owner derivation.** A new `get_repo_owner()` function extracts the
owner (first path segment) from `get_repo_slug()`. In zero-config mode,
the owner becomes the default org scope for `discover_repos_for_org()`.
When no remote exists or the URL doesn't parse to `owner/repo`, the
owner is `None` and the repo operates in isolation.

**4. All config writes through MCP tools.** Config changes go through
biff MCP tools — never Claude Code's `Write()` tool directly. `/biff
enable` writes the committed enablement marker via MCP tool (DES-052).
New `/biff:relay` command writes relay URL (restart required for the
change to take effect).

### Config Schema

Shared config (`.punt-labs/biff/config.yaml`):

```yaml
relay:
  url: "tls://connect.ngs.global"
peers:
  orgs:
    - "punt-labs"
```

Per-user overrides (`.punt-labs/biff/config.local.yaml`):

```yaml
enabled: true
relay:
  auth:
    credentials: "/path/to/private.creds"
```

Note: `enabled` as a per-user `config.local.yaml` key is **superseded by
DES-052** — enablement is now committed repo policy expressed by the
`.punt-labs/biff/enabled` marker, not a gitignored per-user flag. The
`config.local.yaml` file remains for other per-user overrides (relay
auth, poll interval); it no longer carries an `enabled` key.

`config.local.yaml` overrides `config.yaml` at the key level. A local
`relay.url` overrides the shared `relay.url` without clobbering
`relay.auth` from the shared config.

### Precedence

1. CLI flags (`--relay-url`, `--user`)
2. `.punt-labs/biff/config.local.yaml` values
3. `.punt-labs/biff/config.yaml` values
4. Auto-derived values (owner from remote, demo relay) — zero-config
   mode only (no `config.yaml`)
5. Hardcoded defaults (`peers.orgs=[]`)

### Edge Cases

- **No remote:** owner is `None`, no org discovery. Repo-local only.
- **Fork remote:** `origin` is the user's fork (`user/repo`), so the
  derived owner is the user's namespace. Cross-org visibility comes
  from the user's sessions in other repos, not from config.
- **Non-GitHub remotes:** `_parse_repo_slug` handles any
  `host:owner/repo` URL. GitLab nested groups (`group/sub/repo`) fail
  the two-part check and return `None` — correct, no single owner.
- **Devin Git proxy:** an expanded remote URL (`git remote get-url
  origin`, the fallback below) can carry the proxy route.
  **Decision:** unwrap the known HTTPS proxy route for GitHub
  before the two-part check. **Alternatives:** keep falling back to the
  checkout name (loses org discovery), or take the last two segments of
  any nested path (can misidentify the owner). **Outcome:** direct and
  proxied clones share an org and relay namespace; other nested paths
  are still rejected.
- **Git `insteadOf` rewrites (agent containers):** an agent container
  rewrites github remotes through the model gateway, so
  `git remote get-url origin` returns
  `http://<gateway>/github/owner/repo`; the extra route segment fails the
  two-part check and the checkout name was used, putting container
  sessions in a different repo namespace than host sessions.
  **Decision:** `get_repo_slug` parses the raw fetch URL, the first
  usable `remote.origin.url` value (`git config --get-all`), because git
  fetches from the first URL. An empty entry differs by Git version:
  Git 2.43.0 (okinos, the agent image) does not reset the list, so
  `git remote get-url origin` returns the first entry; Git 2.56.1 (CI)
  does, so it returns the first entry after the empty one. The rule lets
  Git decide: with no empty line in the raw list the first line is the
  answer (the versions cannot differ, no extra subprocess); otherwise
  `n` is the entry count of `git remote get-url --all origin` (Git's own
  effective list), the last `n` raw entries are kept, and the first
  non-empty one is the URL. Tests use Git's effective list as the oracle
  and simulate both versions. It runs and parses the expanded
  `git remote get-url origin` only when the raw value does not parse (a
  shorthand such as `gh:owner/repo`), so the common case costs one git
  subprocess. This supersedes the expand-first approach of the
  Devin entry above. **Alternatives:** a gateway route-prefix parse
  (hard-codes gateway knowledge; the raw value already holds the canonical
  URL), or the raw value alone (loses shorthand aliases). **Outcome:**
  container and host clones share a namespace. A clone made directly from
  the gateway URL carries the gateway form in both values and still
  resolves to `None`; no such clone has been observed.
- **Multiple remotes:** only `origin` is read. `upstream` is ignored.

### Trust Assessment

The demo relay creds are bundled in source. With zero-config, anyone
who reads the repo can connect. This is unchanged — the team roster
was client-side social convention, not an auth mechanism. Org-scoped
NATS subject isolation is sufficient for the current use case (small
team, pre-1.0). Hardening roadmap: per-org NATS accounts, then GitHub
token verification at connect, then E2E encryption (DES-016).

### Migration

No legacy users exist. The implementation has no `.biff` TOML parsing,
no migration path, and no fallback. Repos with leftover `.biff` files
must delete them manually and run `/biff enable`.

- **New repos:** `/biff enable` writes the committed `.punt-labs/biff/enabled`
  marker only (DES-052). No `config.yaml` needed — zero-config mode.
- **Detection order:** `config.yaml` (explicit mode with local
  overrides) > neither (zero-config, derive everything).

### Alternatives Rejected

**Keep `.biff` at repo root.** Contradicts the `.punt-labs/` convention
established by ethos. Config scattered across root-level dot-files does
not scale to 30 repos with shared team settings.

**TOML format.** Every other ethos ecosystem file is YAML (identities,
teams, roles). TOML is an outlier that adds a parsing dependency for
no benefit.

**Merge derived values into explicit config.** The original spec said
"when `.biff` exists but has no `[peers] orgs`, the derived owner is
appended." This violates the principle that explicit config is complete.
If the file exists, it says what it means.

**Derive owner from GitHub API (`gh api user`).** This gives the
*user's* namespace, not the *repo's* namespace. A user working in
`punt-labs/biff` should see `punt-labs` scope, not `jmf-pobox` scope.
The git remote is the correct source.

**Per-org NATS accounts before shipping zero-config.** Premature.
The trust boundary is unchanged by this change — the bundled creds
already share the demo account. Auth hardens the relay for external
users; it is not a prerequisite for removing client-side config.

## DES-038: Three-Layer Message Delivery Architecture

**Date:** 2026-04-14
**Status:** SETTLED
**Topic:** How incoming biff messages reach the model and get processed
**Related:** DES-004 (description mutation), DES-020 (tools/list_changed),
DES-036 (two-layer polling), biff-m1i9, biff-5esx (Channels),
biff-c3ap (persistence parity with beadle DES-015)
**Supersedes:** DES-036 (which described two layers; this documents the
full three-layer architecture as shipped)

### The Problem

An MCP server can detect events autonomously (new messages, presence
changes). But detection alone does not cause Claude to act.
`tools/list_changed` is a metadata signal — it tells Claude Code that
tool descriptions changed. Claude re-fetches descriptions and sees
"2 unread" but has no prompt trigger to call `read_messages`.

Three separate mechanisms cooperate to close this gap. Each has
different properties: frequency, persistence, and whether it causes
model action.

### The Three Layers

```text
Layer 1: Detection (MCP server, continuous, autonomous)
  _active_tick polls relay every 2s
  → mutates read_messages description: "Check messages (2 unread)"
  → fires tools/list_changed
  → writes unread.json for status bar
  Result: tool descriptions are current. Model CAN see the count.
  Does NOT cause model action.

Layer 2: Session Nudge (hooks, one-shot, per session start/resume)
  SessionStart hook injects additionalContext:
    "Check /read for unread messages."
  Session-resume (after compact) injects same.
  Result: model sees a direct suggestion to check messages.
  Fires once per session boundary. Not recurring.

Layer 3: Processing (CronCreate, recurring, session-scoped)
  /biff:write auto-creates CronCreate:
    cron: */5 * * * *
    prompt: /biff:read
    durable: false
  Result: model is prompted to call read_messages every 5 minutes.
  Only mechanism that reliably triggers repeated message processing.
```

### Layer 1: Detection — MCP Server Background Tick

The `_active_tick` loop in `_descriptions.py` runs inside the MCP
server process. Every 2 seconds (slowing to 30 seconds after 2
minutes of inactivity), it:

1. Calls `relay.get_unread_summary()` to check the NATS inbox.
2. If the count changed, mutates the `read_messages` tool description
   from `"Check your inbox for new messages."` to
   `"Check messages (N unread). Marks all as read."`.
3. Fires `notifications/tools/list_changed` so Claude Code re-reads
   the tool list.
4. Writes `unread.json` for the status bar to display.

This layer is fully autonomous — no model cooperation needed. It runs
inside the server process, not inside Claude Code. It does NOT cause
the model to call any tool. It only updates metadata that the model
*might* notice.

The tick interval is currently hardcoded. biff-c3ap tracks making it
configurable and persistent (matching beadle's `set_poll_interval`
MCP tool pattern).

### Layer 2: Session Nudge — Hook-Injected Suggestion

Two hook entry points inject "Check /read for unread messages." into
the model's `additionalContext`:

- **SessionStart(startup)** — `handle_session_start()` in `hook.py`
  (line 664). Fires once when the session begins.
- **SessionStart(resume|compact)** — `handle_session_resume()` in
  `hook.py` (line 691). Fires once after context compaction.

This is a one-shot nudge, not a recurring prompt. The model sees the
suggestion and typically acts on it. After that, the suggestion is
consumed — it does not repeat until the next session boundary.

This layer was originally a Stop hook (removed in PR #176 because
Claude Code doesn't support `additionalContext` on Stop events and
the blocking format caused agents to consume messages via POP before
users saw them). The SessionStart/resume path is the surviving form.

### Layer 3: Processing — CronCreate Polling Loop

The `/biff:write` skill (PR #198) auto-creates a CronCreate job after
sending a message:

1. Checks `CronList` for an existing `/biff:read` cron.
2. If none exists, creates one: `*/5 * * * *`, `durable: false`.
3. The cron fires `/biff:read` as a real prompt every 5 minutes.
4. Session-only — dies when Claude exits.

This is the only mechanism that reliably triggers the model to call
`read_messages` on a recurring schedule. Without it, messages sent
to the agent accumulate unread (Layer 1 updates the description but
the model doesn't act; Layer 2 fires once and is consumed).

Users can also create this layer manually via `/loop 5m /biff:read`.

### Why All Three Layers

| Without Layer 1 | Without Layer 2 | Without Layer 3 |
|-----------------|-----------------|-----------------|
| Status bar shows stale count. Tool descriptions don't reflect new messages. Cron still fires but the model has no context about what's waiting. | Agent starts a session with unread messages and never checks them until the cron fires (up to 5 min delay). First-session experience is poor. | Messages accumulate unread. Description says "2 unread" but nothing prompts the model to act. SessionStart nudge fires once and is consumed — after that, silence. |

All three layers are needed because each covers a different failure
mode. Detection keeps metadata current. The nudge handles the cold
start. The cron handles steady-state processing.

### Persistence Gap (biff-c3ap)

As shipped, Layers 1 and 3 are session-scoped:

- Layer 1 tick interval is hardcoded (not configurable, not persisted).
- Layer 3 CronCreate is `durable: false` (dies with session).

Beadle's DES-015 demonstrates the persistent variant: poll interval
saved to `email.json`, durable CronCreate persisted to
`scheduled_tasks.json`. Both survive session restarts. biff-c3ap
tracks bringing biff to parity.

### Future — Channels (replaces Layer 3)

Claude Code Channels (`notifications/claude/channel`) lets the MCP
server push content directly into Claude's prompt queue:

```text
notifications/claude/channel {
  content: "New biff message from @rmh. Check /read."
}
```

When Channels ships as stable API:

- Layer 1 fires a channel notification instead of `tools/list_changed`.
- Layer 3 (CronCreate) becomes unnecessary — the push IS the prompt.
- Layer 2 (session nudge) remains for cold-start orientation.
- See biff-5esx for adoption plan.

---

### Amendment (2026-09-11): Layer 2 extended to continuous; Layer 1's model-facing half declared dead

Live canary evidence (biff-5ex, PR #428) closed a question this entry left
implicit. The server-side pipeline is fully correct — a message arrival
mutated the description, fired `tools/list_changed`, and the client
re-fetched the tool list within seconds (`biff.log`: CallToolRequest
06:03:09 → ListToolsRequest 06:03:20) — **and the model still never saw
it**: the conversation's tool list is a session-start snapshot, and
ToolSearch serves the same stale base. The refreshed description reaches
the client process but not the model's view, ever. A real message sat
unread for 3+ minutes while the status bar (the file, channel 2) showed it
correctly and the marker-gated `/biff:read` no-op'd on a marker the model
cannot see. This is the same failure the operator has reported across
roughly a dozen prior fix efforts (PRs 65, 91, 124/128/139, 176,
198/199, 204, 410/420, 414) — every one of which fixed a real
server-side defect without touching this hop, because this hop is harness
behavior no MCP server can change.

Consequences, now normative:

1. **Description markers are display metadata only.** Nothing may gate
   model behavior on reading a tool-description marker. `/biff:read`'s
   check now gates on `biff statusline`'s per-session unread count (the
   same file the status bar reads) — commit 3e41eb8.
2. **Layer 2 is extended from one-shot to continuous.** A change-gated
   `unread-nudge` hook on `UserPromptSubmit` + `PostToolUse` injects
   "You have N unread biff messages — call read_messages now" via
   `additionalContext` — the one channel proven to reach the model
   (DES-031's plan gate uses it daily). Change-gated on the count (fires
   on rising change, silent on repeats, state cleared at zero) to avoid
   context spam — DES-020's discipline applied to a working channel.
   Pure bash, `find_session_key()`'s PID walk ported into the plugin
   script, fail-silent on every error path — commit b8ba643. The Stop
   variant removed in #176 failed for Stop-specific reasons (no
   `additionalContext` support on Stop; POP-consumption); this is the
   never-tried cell: recurring injection on events that support it.
3. **Coverage after this amendment**: active sessions learn of arrivals
   within one tool call (hook); idle sessions within the cron interval
   (Layer 3, now file-gated). The model's awareness is bounded by the
   harness's turn model — that ceiling stands until Channels (biff-5esx).

## DES-039: Dual-Session Registration via Ethos Roster

**Date:** 2026-04-14
**Status:** SUPERSEDED by DES-075 (PL-231). The ethos-roster subprocess went
first in DES-064; DES-075 then removed the remaining dual-session companion
machinery outright (the second session row, its TTY/KV/NATS subscriptions, and
the companion branches in the server lifecycle) and replaced the intent with a
static "reports to MANAGER" label on `/who`. The companion is not reintroduced.
Kept as history.
**Topic:** Registering both human and agent as separate biff sessions
**Related:** DES-002 (session key format), DES-009 (identity),
DES-030 (multi-agent coordination), DES-035 (TTY name reservation),
DES-040 (agent-first identity),
`docs/archive/ethos-integration.md` (removed 2026-11-26; in git history), `docs/archive/dual-session.md` (removed 2026-11-26; in git history)

**Note (biff-8fg3, 2026-05-10):** Decision 5 ("Roster read once at
startup") is superseded by DES-040. The companion is no longer
registered during lifespan startup; the heartbeat loop polls the
roster on each tick and registers the companion when it first
becomes available. The primary identity is now resolved from
``.punt-labs/ethos.yaml`` on disk, not from ``ethos whoami``.

### Context

A Claude Code session has two actors: the human who launched the
session and the AI agent doing the work. Biff registers one session
per MCP server process, using whichever identity `ethos whoami`
resolves. The other actor is invisible: not in `/who`, not
addressable via `/write`, no separate plan or idle time.

The ethos session roster provides both identities. Biff can use it
to register a second session from the same MCP server process.

### Design

One MCP server registers two sessions when the ethos roster provides
two distinct identities (root + primary). The primary identity owns
all tool calls. The companion identity is registered for presence
and addressability only.

Key decisions:

1. **Separate TTYs.** Each identity gets its own 8-char hex TTY and
   its own `ttyN` name reservation. Sharing would violate the DES-002
   invariant that `{user}:{tty}` is unique and the DES-035 invariant
   that every active name has a KV reservation.

2. **Companion is presence-only.** The companion does not originate
   tool calls. This avoids the v1 design doc's open question ("how
   does the tool handler know which actor called?") — the model is
   always the caller.

3. **Combined inbox polling.** `_active_tick` checks both inboxes.
   The `read_messages` tool reads from both and merges
   chronologically. One `tools/list_changed` notification covers
   both because there is one MCP tool list.

4. **Dual heartbeat, dual cleanup.** Both sessions get heartbeats,
   login/logout events, sentinel files, and TTY name releases.
   The companion must not silently expire while the MCP server is
   alive.

5. **Roster read once at startup.** Consistent with
   `get_ethos_identity()`. Mid-session roster changes are not
   detected. Future work can add roster-watch if needed.

6. **Graceful fallback.** When ethos is absent, the roster call
   fails, or root and primary are the same identity: single session,
   zero new code paths executed.

### State Model

`ServerState` gains a `companion: CompanionSession | None` field.
`CompanionSession` is a frozen dataclass with `user`, `display_name`,
`kind`, `tty`, and `tty_name`. The primary identity remains in
`state.config` and `state.tty` (unchanged). Tool handlers continue
to read `state.config.user` for the "current" identity.

### Addressing

```text
/write @jfreeman    → companion inbox (human)
/write @claude      → primary inbox (agent)
/write @jfreeman:tty3  → targeted to companion session
```

Both inboxes are read by the same MCP server. The model sees both.

### /who Output

```text
NAME             K    REPO              IDLE  S  P  HOST
jfreeman:tty3         punt-labs/biff    0m    +  -  okinos
claude:tty4      [A]  punt-labs/biff    0s    +  +  okinos
```

### Rejected Alternatives

**Shared TTY.** Considered registering both identities under the
same TTY hex. Rejected: violates DES-002 (session key uniqueness)
and DES-035 (one reservation per session key). Would require
changing the fundamental session key scheme.

**Two BiffConfigs.** Considered holding two full config objects.
Rejected: creates ambiguity about which config drives tool handlers.
The companion needs only identity fields, not relay/team/org config.

**Process tree model.** The v2 design doc proposes a full process
tree with PIDs, parent-child relationships, and `/ps`. This is the
right long-term model for subagents and agent teams but is premature
for the dual-session use case. Companion session is a stepping stone
that does not preclude the process tree.

### Full Spec

See `docs/archive/dual-session.md` (removed 2026-11-26; in git history) for the complete design including message
routing, edge cases, implementation sequence, and file change list.

## DES-040: Agent-First Identity Resolution

> **Authorship identity: see DES-094 (2026-11-26).** This ADR remains the authority for display
> names. Keys and owner attestation decide authorship. See `docs/design/trust-model.md`.

**Date:** 2026-05-10
**Status:** SETTLED — amended by DES-064. The disk resolution of *agent* identity
(question A: who is the agent of this repo) stands and is the foundation DES-064
builds on. The `get_ethos_roster` / `get_ethos_team` CLI calls this ADR left in
place for team/companion enrichment are removed by DES-064; *caller* identity
(question B) moves to the harness-declared channel. The companion half of this
ADR is superseded by DES-075 (PL-231), which removed the dual-session machinery;
the disk-based agent identity is untouched and DES-075's `/who` manager label
builds on it.
**Topic:** Primary identity from disk; companion deferred to heartbeat
**Bead:** biff-8fg3
**Related:** DES-009 (identity — GitHub login), DES-039 (dual-session
registration), DES-053 (bot-GitHub-login rejection),
`docs/archive/spec-agent-first-identity.md` (removed 2026-11-26; in git history),
`docs/archive/agent-first-identity.md` (removed 2026-11-26; in git history)

### Context

DES-039 resolved both identities at lifespan startup: the primary
from ``ethos whoami --json`` and the companion from
``ethos session roster --json``. Both calls depend on the
SessionStart hook having already run ``ethos iam``. On
``claude --resume`` the MCP server starts before the hook fires.
The result was an identity race: ``config.user`` sometimes resolved
to the human (root) and sometimes to the agent (primary), forcing
``_try_late_companion_registration`` to encode "whichever identity
is NOT ``config.user``". Eight releases of patches accreted around
this race.

The ethos identity registry lives on disk:
``.punt-labs/ethos.yaml`` names the agent for the repo, and
``.punt-labs/ethos/identities/{handle}.yaml`` carries the identity
details. These files are available the instant the process starts.
The race was created by reading them through a subprocess that
depended on a hook.

### Decision

1. **Primary identity is resolved from disk.**
   ``resolve_agent_identity_from_disk(repo_root)`` reads
   ``.punt-labs/ethos.yaml`` for the ``agent`` field, validates it
   against ``^[a-z0-9][a-z0-9_-]{0,63}$``, resolves
   ``.punt-labs/ethos/identities/{agent}.yaml``, and requires
   ``kind: agent``. No subprocess; no race. Failures fall through
   to ``gh api user`` then OS username.

2. **The MCP and CLI entry points are split.** ``load_mcp_config``
   uses the agent-first chain
   (``user_override`` → disk resolver → GitHub → OS).
   ``load_cli_config`` uses the human-identity chain
   (``user_override`` → GitHub → OS). The biff CLI is invoked by a
   human at the terminal; it must identify as the human, not the
   agent. The split avoids the "default value silently
   mis-identifies the other caller" trap. ``get_ethos_identity()``
   has no caller and is deleted.

3. **Companion is deferred to the heartbeat loop.** ``_active_lifespan``
   no longer registers the companion or writes its login event;
   ``_create_mcp_server`` no longer creates a ``CompanionSession``
   from ``ResolvedConfig``. The ``root_identity`` field is removed.
   The heartbeat path owns companion registration via
   ``_poll_companion_registration`` (renamed from
   ``_try_late_companion_registration``), which runs on every tick
   while ``state.companion is None``.

4. **The companion is always ``roster.root``.** The "whichever
   identity is NOT ``config.user``" rule is gone. With agent-first
   resolution, ``config.user`` is always the agent, so
   ``roster.root`` is unambiguously the human. When
   ``roster.root.handle == config.user`` the agent is also the root
   and there is no human to register.

5. **The heartbeat must not block the event loop.**
   ``get_ethos_roster()`` runs through ``asyncio.to_thread(...)``.
   Its 2-second subprocess timeout now applies to a worker thread
   and never stalls inbox polling or tool dispatch. Spec invariant
   11 makes this binding.

### Path-traversal guard

The ``agent`` field in ``.punt-labs/ethos.yaml`` is repository
content. The implementation guards path-traversal in two layers:

- A regex pre-check rejects ``../``, ``\``, leading ``.``, and any
  character outside ``[a-z0-9_-]`` before any filesystem operation.
- After ``Path.resolve()``, the result must remain under
  ``{repo_root}/.punt-labs/ethos/identities/``. This catches any
  payload that slips past the regex (locale normalization, future
  grammar changes).

A repo-controlled ``ethos.yaml`` also cannot elevate a human into
the agent slot: the resolved identity YAML must have
``kind: agent`` or the disk-resolution path is rejected.

### State Model

```text
STARTUP --> AGENT_ONLY --> DUAL_SESSION
                       \-> AGENT_ONLY (permanent)
```

**STARTUP -> AGENT_ONLY** when the primary session is registered in
KV. ``config.user`` is the agent identity from disk (or the fallback
chain). ``state.companion`` is ``None``.

**AGENT_ONLY -> DUAL_SESSION** when a heartbeat tick reads a roster
whose root is different from ``config.user``. The companion is
registered (KV row, TTY name claim, active marker, wtmp login).
``state.companion`` is set. No further polling.

**AGENT_ONLY (permanent)** when ethos is absent, identity files are
missing, or the roster never provides a second identity. Users see
the agent in the status bar and ``/who``; the system operates
indefinitely with no error.

### Rejected Alternatives

**Single ``load_config`` with a ``context`` flag.** A
``load_config(context="mcp" | "cli")`` API requires every caller
to pass the flag. Whichever value is chosen as the default
silently mis-identifies callers in the other context. Two named
functions make the choice explicit at every call site and are
visible to grep/IDE navigation.

**Keep ``get_ethos_identity()`` for ad-hoc debugging.** Dead helpers
violate the project's "no backwards-compatibility shims" rule
(CLAUDE.md). The function had no caller after the split and was
deleted.

**Cache the previous roster as a warm start for the companion.** A
different human could resume the session. Heartbeat polling is
correct and adds at most 60s of latency to companion registration.

### Full Spec

See ``docs/archive/spec-agent-first-identity.md`` (removed 2026-11-26; in git history) for the formal spec,
``docs/archive/agent-first-identity.md`` (removed 2026-11-26; in git history) for the change plan, and the
six commits referenced by biff-8fg3 for the implementation.

---

## DES-041: Half-Open NATS Connection Wedge — Liveness Proven from the Z Model, Fixed by Keepalive Tuning

**Date:** 2026-07-04
**Status:** SETTLED
**Bead:** biff-tww
**Spec:** ``docs/specs/nats-relay.tex`` (fuzz-clean, ProB deadlock-free)
**Related:** DES-016 (streams), DES-019 (persistent connection),
DES-021 (session capture), DES-029 (stale-handle invalidation),
biff-wr3 (bounded connect-time provisioning)

The connection lifecycle was patched six times at the code level
(DES-016, DES-019, DES-021, DES-029, biff-wr3, biff-tww) because the
Z model was too coarse to contain the failing state. This entry
records both halves of the durable fix: the extended model that now
*forbids* the wedge, and the keepalive tuning that makes the code
satisfy it.

### Problem

A running MCP server's NATS connection wedges at runtime: the TCP
socket stays up but the server stops responding (a *half-open*
connection). Every JetStream and KV request then raises
``nats.errors.TimeoutError: nats: timeout``, and the two background
loops that drive presence — the description poller (``_active_tick`` →
``get_unread_summary`` → ``stream_info``) and the heartbeat
(``_heartbeat_loop`` → ``heartbeat`` → ``kv.get``) — retry the *same*
wedged connection forever, logging "Poller tick failed, will retry"
every tick. Talk, presence, and wall inbound are dead for the affected
server for the entire window.

Observed in production (1.10.4, 2026-07-04): both loops crash-looping
on ``nats: timeout`` with no recovery.

### Root Cause

nats-py 2.13.1 defaults ``ping_interval=120s`` and
``max_outstanding_pings=2``. A half-open connection is only declared
dead after roughly ``ping_interval * max_outstanding_pings`` ≈ **240s**,
because that is how long it takes the client's PING loop to accumulate
enough unanswered PONGs to trigger ``_process_op_err``. Until then,
``nc.is_closed`` stays ``False`` and ``nc.is_connected`` stays ``True``,
so the DES-029 machinery never fires:

- ``_cached_handles()`` sees a live-looking connection and returns the
  stale JetStream/KV handles on the fast path.
- ``_on_disconnect`` (which invalidates those handles, DES-029) only
  runs once nats-py declares the connection down — i.e. after ~240s.

biff-wr3 bounded *connect-time* provisioning (``_open_connection``
``asyncio.wait_for``) and added ``closed_cb``, but it does not cover
*runtime* request timeouts on an already-established connection. The
240s detection latency is the gap.

### What Changed in the Model

The Z model in ``docs/specs/nats-relay.tex`` had only three connection
states — ``disconnected | connected | closed`` — with no way to
represent "TCP up, ``is_closed`` false, requests timing out." Because
the model lacked the state, no invariant could catch it. The model
was extended:

1. **Two new states.** ``ConnState`` now reads
   ``disconnected | reconnecting | connected | halfOpen | closed``.
   ``halfOpen`` is the wedge; ``reconnecting`` is nats-py's background
   reconnect window (distinct from a deliberate ``disconnect()``).
2. **Runtime operations the code had but the model omitted.**
   ``Request`` (a JetStream/KV round-trip) yields ``reqOk`` (stay
   ``connected``) or ``reqTimeout`` (→ ``halfOpen``, handles cleared);
   ``WedgeDetected`` (keepalive ping-timeout → teardown →
   ``reconnecting``); ``Reconnect`` (nats-py auto-reconnect completes).
3. **Strengthened invariants.** *Handle validity* (generalises
   DES-029): valid ``js``/``kv``/``names`` handles exist **iff**
   ``connState = connected`` — stale handles cached during a wedge are,
   in the model, no handles at all. *Wedge liveness* (biff-tww): no
   reachable state is stuck in ``halfOpen``; from ``halfOpen`` the
   recovery ``WedgeDetected → Reconnect`` is always enabled.

jms also found the *old* spec's session/watcher operations were only
animated, never truly model-checked — ProZ promoted the un-gated
component operations to always-enabled ``connState`` self-loops that
masked the ``halfOpen`` deadlock. Making ``InitConnection`` the sole
initialisation and gating the session/watcher operations on
``connState = connected`` (faithful — they all call
``_ensure_connected()`` first) makes ``Connection`` the single
well-posed model-checked machine.

### biff-tww Is a ProB Counterexample Against the Old Transitions

Removing the single ``WedgeDetected`` operation (modeling the pre-fix
code, whose ~240s keepalive default never fired within the crash-loop
window) makes ``halfOpen`` a reachable terminal state. probcli
surfaces it as a deadlock:

```text
*** COUNTER EXAMPLE FOUND ***
deadlock
*** TRACE (length=4):
 1: SETUP_CONSTANTS(...)
 2: INITIALISATION(connState=disconnected,...)
 3: EnsureConnected(connState=connected,...)
 4: Request-->reqTimeout        <- state id 4 = halfOpen, deadlock
```

That deadlock **is** biff-tww: TCP up, ``is_closed`` false, every
request timing out, no recovery. With ``WedgeDetected`` present,
``z-spec test docs/specs/nats-relay.tex`` reports ``ok:true``, 6 states,
deadlock-free, all operations covered. The frozen pre-fix spec and its
trace are retained as regression artifacts:
``docs/specs/nats-relay-passA-nowedge.tex``,
``docs/specs/nats-relay-passA-nowedge.report.json``, and
``docs/specs/nats-relay-wedge-counterexample.txt``.

### The Fix — Keepalive Tuning

Tune nats-py keepalive on ``nats.connect`` so a dead connection is
detected in ~60-80s instead of ~240s, letting nats-py's own reconnect
fire promptly:

| Parameter | Default | biff |
|-----------|---------|------|
| ``ping_interval`` | 120s | 20s |
| ``max_outstanding_pings`` | 2 | 3 |
| ``max_reconnect_attempts`` | 60 | -1 (infinite) |
| ``reconnect_time_wait`` | 2s | 2s (explicit) |

- **Detection ≈ 60-80s** (``20 * (3 + 1)`` — nats-py trips when the
  outstanding-PING count *exceeds* the max): fast enough to restore presence
  within a poller tick or two, slow enough that a single slow PONG on a
  healthy connection does not flap the connection (three consecutive
  missed PINGs are required).
- **Infinite reconnect**: a bounded attempt count (nats-py default 60 ≈
  120s of retrying) lets a prolonged outage exhaust reconnects, fire
  ``closed_cb``, and — while the next ``_ensure_connected`` would
  eventually rebuild — leave a window where each poll tick issues a
  fresh synchronous ``nats.connect``. Infinite reconnect keeps the
  persistent connection (DES-019) alive across any outage; nats-py
  reconnects on the same client, ``_on_reconnect`` fires, and the next
  ``_ensure_connected`` rebuilds the handles that ``_on_disconnect``
  cleared. ``_on_closed`` still fires on explicit ``disconnect``/
  ``close``. Two caveats (djb review): (a) if an outage outlasts a poll
  tick, the biff-wr3 provision timeout in ``_open_connection`` can
  ``safe_close`` the still-reconnecting client and revert to per-tick
  ``nats.connect`` — liveness is unaffected (both paths retry and
  rebuild on server return), so "persistent connection across any
  outage" holds only until the first slow tick; (b) infinite reconnect
  means many clients retry every ~2s through a long outage and
  re-converge at recovery — nats-py's default TLS reconnect jitter
  spreads the herd over ~2-3s, and a stranded MCP server is the worse
  failure.

The recovery chain after tuning: half-open wedge → PING loop detects
dead socket in ~60-80s → ``disconnected_cb`` clears cached handles
(DES-029) → nats-py reconnects the same client → next relay call
re-provisions JetStream/KV on the live connection. No bespoke wedge
detector is needed; prompt keepalive makes the existing DES-029
machinery sufficient.

### Rejected Alternatives

**Proactive wedge detector (N consecutive runtime timeouts → force
reconnect).** Deferred here: keepalive tuning alone restores liveness
and reuses the DES-029 reconnect path, so the extra machinery was not
needed *for correctness*. **Superseded by DES-042 (biff-3hp):** the
operator flagged the ~60-80s keepalive recovery as too slow, so the
detector was implemented as a complementary *speed* layer (~15s),
acting on the consecutive-timeout counter the biff-6px diagnostic
logging already tracks. Keepalive remains the correctness backstop.

**Catch ``TimeoutError`` in the poller/heartbeat and reconnect there.**
Couples connection management to the polling loops and duplicates the
reconnect logic the relay already owns (rejected for the same reason in
DES-029). The relay layer is the right place for transport liveness.

**Even shorter ``ping_interval`` (e.g. 10s).** Halves detection to ~30s
but triples idle PING traffic and raises the risk of flapping a healthy
connection on transient latency. 20s / 3 pings hits the 40–90s target
with margin.

### Invariant

A half-open connection must be detected and recovered within a bounded
time (~60-80s), not looped on indefinitely. Keepalive parameters are the
mechanism; ``ping_interval * max_outstanding_pings`` is the detection
budget and must stay well under the ~240s nats-py default that caused
the wedge. The regression test in ``tests/test_nats_reconnect.py``
(``TestHalfOpenWedgeRecovery``) locks this budget in.

### Model ↔ Code ↔ History Traceability

| Modeled transition / invariant | ``nats_relay.py`` location | DES / bead |
|---|---|---|
| ``InitConnection`` (disconnected, no handles) | ``__init__`` (handles ``None``) | DES-019 |
| ``EnsureConnected`` (from disconnected/connected; **not** halfOpen) | ``_ensure_connected``, ``_open_connection``, ``_provision``; fast-path ``_cached_handles`` | DES-019, DES-029 |
| ``Disconnect`` (connected → disconnected) | ``disconnect()`` | DES-019 |
| ``Close`` (→ closed; not from halfOpen) | ``close()`` | — |
| ``Request`` reqOk / reqTimeout (connected → connected / halfOpen) | ``get_unread_summary`` (``js.stream_info``), ``heartbeat``/``get_session`` (``kv.get``) | biff-tww |
| ``WedgeDetected`` (halfOpen → reconnecting) | keepalive ``ping_interval=20``/``max_outstanding_pings=3`` → ``_on_disconnect`` clears handles | biff-tww, biff-wr3, DES-029 |
| ``Reconnect`` (reconnecting → connected) | ``max_reconnect_attempts=-1`` auto-reconnect → ``_on_reconnect`` | DES-019, biff-wr3 |
| Handle-validity invariant (handles iff connected) | ``_cached_handles``, ``_on_disconnect``, ``_on_closed`` clear ``_js/_kv/_names_kv`` | DES-029 |
| Session/watcher ops gated on ``connState = connected`` | every method calls ``_ensure_connected()`` first | DES-016, DES-019 |

### Gate

Connection-lifecycle PRs (anything touching ``_ensure_connected``,
``_open_connection``, the NATS callbacks, keepalive/reconnect tuning,
or handle caching) are gated on ``z-spec check docs/specs/nats-relay.tex``
(fuzz OK) **and** ``z-spec test docs/specs/nats-relay.tex`` (deadlock-free,
liveness holds). The model is the authority the code must satisfy.

### Why the Model Makes This Fix Durable

The handle-validity invariant is stronger than the DES-029 fast-path
check alone: it requires that whenever the connection is **not**
``connected`` — including ``reconnecting`` and ``halfOpen`` —
``_js``, ``_kv``, and ``_names_kv`` are all cleared. The gap the model
exposes: in ``halfOpen``, ``nc.is_closed`` is **false**, so
``_cached_handles`` returns the stale handles and ``_ensure_connected``
never reconnects. The code satisfies the modeled invariant *only*
because keepalive ping-timeout fires ``_on_disconnect`` promptly to
clear them. If that tuning regresses toward the nats-py defaults, the
code violates the modeled invariant and biff-tww returns — which is
exactly what the ``z-spec test`` gate and the keepalive-budget
regression test now guard against, together.

## DES-042: Proactive Wedge Detector — Force Reconnect for Faster Recovery

**Date:** 2026-07-04
**Status:** SETTLED
**Bead:** biff-3hp
**Spec:** ``docs/specs/nats-relay.tex`` (``ForceReconnect`` transition)
**Related:** DES-041 (keepalive tuning — the correctness backstop),
DES-029 (handle invalidation), DES-019 (persistent connection),
biff-6px (diagnostic logging — the consecutive-timeout counter)

### Problem

DES-041's keepalive tuning restores a wedged half-open connection in
~60-80s. The operator flagged that as too slow — a user-visible
outage of talk/presence/wall for over a minute per wedge. Keepalive
detection is bounded by nats-py's PING cadence
(``ping_interval * (max_outstanding_pings + 1)`` ≈ 80s) and cannot go
much lower without flapping healthy connections on transient latency.
The recovery-vs-detection floor is inherent to the keepalive mechanism.

### Decision

Add a proactive wedge detector that acts on the consecutive-timeout
counter the biff-6px diagnostic logging already maintains in
``_ConnectionHealth``. After ``_WEDGE_FORCE_RECONNECT_THRESHOLD`` = 3
consecutive runtime JS/KV request timeouts on a still-connected socket,
``_force_reconnect`` tears down the wedged client (``safe_close`` +
null ``_nc/_js/_kv/_names_kv``); the next ``_ensure_connected`` dials a
fresh connection. Recovery ≈ ``N * per-request-timeout`` = 3 × 5s ≈
15s, plus ~1-2s to reconnect — a **4-5x** improvement over keepalive.

**N = 3 rationale.** Three independent failed round-trips (~15s of
sustained unresponsiveness) cannot be a single slow request (cleared by
the next success) or a two-tick blip. It mirrors keepalive's own
three-missed-PING wedge criterion (DES-041). N≥2 is the floor; 3 buys
false-positive margin while staying far under the ~80s keepalive floor.

**Complementary, not a replacement.** Keepalive (DES-041) remains the
correctness backstop — if the proactive path somehow does not fire,
keepalive still recovers. The proactive detector is the *speed* layer.
Both are independent escapes from ``halfOpen``.

### Model

``docs/specs/nats-relay.tex`` gained a ``ForceReconnect: halfOpen ->
disconnected`` transition (clears all handles). The proactive recovery
path is ``connected -> halfOpen -> disconnected -> connected`` (via
``ForceReconnect`` then the existing ``EnsureConnected`` — a fresh
dial), distinct from keepalive's ``halfOpen -> reconnecting ->
connected`` (same client). ``z-spec test``: deadlock-free, 6 states /
32 transitions, liveness holds with two independent escapes from
``halfOpen``. N=3 is kept as a prose latency parameter (symmetric with
how keepalive's PING criterion is abstracted), not modeled as state —
the liveness property only requires that *some* escape be enabled in
``halfOpen``.

### Tradeoff

A genuine ~15s network blip that produces three consecutive timeouts
triggers one reconnect (~2s to the same server). This is deliberately
favored over stranding presence for 60-80s.

### Model ↔ Code

``ForceReconnect`` (``halfOpen -> disconnected``, handles cleared) ↔
``nats_relay.py`` ``_force_reconnect`` (``safe_close`` + null handles),
fired by ``_tracked`` when ``_health.should_force_reconnect(3)``
latches after 3 consecutive runtime timeouts on a still-connected
socket; recovery is the next ``_ensure_connected`` dialing a fresh
client. The latch fires once per wedge episode; success or disconnect
resets the counter and latch.

### Gate

Connection-lifecycle change: passed ``z-spec check`` (fuzz OK) +
``z-spec test`` (deadlock-free, the model contains ``ForceReconnect``),
hosted NATS E2E (33/33), TDD red→green (11 tests), and djb concurrency
review.

## DES-043: Session-Scoped Talk — Talk Made Dual-Session-Aware

**Date:** 2026-07-04
**Status:** SETTLED. Unchanged by DES-075 (PL-231): the companion shadow no
longer exists, but the session-scoping decision never depended on it — the
`@user` ambiguity argument stands with a REPL and several agent sessions. The
"Dual-Session-Aware" title is kept as the historical name.
**Topic:** Talk targets a specific session (``user:tty``), never a bare
user; broadcast belongs to ``/wall``
**Bead:** biff-sqc
**Related:** DES-018 (talk v2 status-line auto-read), DES-020 (talk
tool-description mutation), DES-039/DES-040 (dual-session identity),
``docs/specs/talk.tex``

### Context

DES-040 made one MCP server register **two** sessions: the agent
(primary) and the human (companion, presence-only). The standalone
``biff`` REPL is a third, separate session for the same human. So a
single user — ``jfreeman`` — can be a companion shadow (``tty3``), a
REPL (``tty14``), and stale rows (``tty1``) at the same time.

Talk (DES-018/020) predates that model. Its notify subject is
**per-user** (``{prefix}.{repo}.talk.notify.{user}``), and a message
with no ``to_key`` is accepted by **every** session of that user
(``tty.py`` ``is_notification_for_session``: absent ``to_key`` ⇒ always
accepted). Before dual-session, one user ≈ one session, so
"broadcast to the user" *was* "reach their one session." Dual-session
broke that 1:1 assumption: a bare ``@user`` talk now fans out to the
companion shadow + REPL + stale rows, and an agent could resolve a talk
to *its own* companion — talking to itself. Talk was never updated;
this is that update. The identity model (DES-040) is correct and was
not changed.

### Decision

1. **Talk is session-scoped.** Every talk send — invite, accept,
   message, end, on both the MCP tool and the REPL — sets ``to_key`` to
   the target session key. The shared per-user notify subject is kept;
   the ``to_key`` filter (``tty.py``, ``talk.py`` ``_on_notify``) then
   delivers to exactly one session. A single shared resolver,
   ``resolve_talk_target`` (``src/biff/server/tools/_session.py``),
   serves both surfaces; the two prior duplicate resolvers are deleted.

2. **Broadcast belongs to ``/wall``.** A bare ``@user`` with no ``tty``
   is **rejected** — ``resolve_talk_target`` raises with
   "Talk needs a specific session — use talk @user:ttyN (run /who to see
   ttys)." No heuristic "freshest session" resolution. Users run
   ``/who`` to find the session, then ``talk @user:ttyN``. ``/write``
   and ``/wall`` still broadcast (bare ``to_user`` ⇒ no ``to_key``);
   talk never rides the broadcast path and write/wall never acquire a
   ``to_key``.

3. **A session cannot talk to its own session key.**
   ``resolve_talk_target`` rejects ``target == sender`` (exact
   session-key match). Companion and REPL of one user have distinct keys
   (distinct ttys), so this guards only genuine self-talk, not the
   dual-session pair.

4. **Cross-repo is reachable.** ``resolve_talk_target`` sets
   ``target_repo`` when the peer's session is in a different visible
   repo; the send publishes to that repo's notify subject, and the
   repo-independent ``to_key`` selects the session. A human's REPL in
   another repo is therefore reachable.

5. **Stale invites are superseded; mutual invites are deterministic.**
   ``pending_invites`` is now ``user → inviter-session-key`` — a newer
   invite overwrites the older (supersede). For simultaneous mutual
   invites, the lexicographically-**higher** session key auto-accepts
   and the lower stays inviter, so exactly one side accepts and neither
   blocks forever.

### Rejected Alternatives

- **Resolve a bare ``@user`` to the freshest session by
  ``last_active``.** Rejected by operator ruling (Jim, 2026-07-04):
  "no magic." Implicit session selection is surprising; explicit
  ``@user:ttyN`` (found via ``/who``) is predictable. Broadcast intent
  is served by ``/wall``.

- **Make ``nats_relay``'s ``to_key`` unconditional.** Rejected: the
  ``deliver``/``_publish_talk_notification`` path is shared with
  ``/write`` and ``/wall``, which must broadcast. Setting ``to_key``
  unconditionally would break bare-user ``/write`` and ``/wall``.
  Instead the resolver always returns ``user:tty``, so talk naturally
  takes the existing per-target ``to_key`` branch while write/wall keep
  the broadcast branch.

### Model

``docs/specs/talk.tex`` models the session-scoped protocol: ``Notification``
carries ``nto`` (target session key) and a session queues a
notification only when ``nto = myKey``; ``pendingInvites : USER \pfun
SESSIONKEY`` (supersede via functional override, consume via domain
subtraction); ``SendInvite`` requires ``targetKey \neq myKey``; a
``keyBelow`` strict total order (irreflexive, antisymmetric,
transitive, total) drives ``MutualAutoAccept`` so exactly one side of a
mutual invite accepts.

The notification-queue bound is carried by an abstract given set
``[QSLOT]`` with ``maxQueueLen = \# QSLOT``, so the spec asserts only
that the queue is bounded by *some* natural number — ProB scopes
``QSLOT`` as a pure search-space control (``-card QSLOT n``) rather than
the model asserting a fixed cap the running system does not enforce. A
fixed ``maxQueueLen = 3`` was tried and rejected: it misrepresents the
real system. The exhaustive setsize-2 run (``-card QSLOT 1``,
``MAX_INITIALISATIONS 16``) visits all 10,562 states, deadlock-free,
invariants hold, and covers ``MutualAutoAccept`` 2,112 times across two
distinct session keys and both admissible tiebreak orders — proving the
mutual-accept determinism operationally, in addition to its being a
theorem of the ``keyBelow`` total-order axioms.

### Gate

Protocol/state-machine change: passed ``z-spec check`` (fuzz OK) +
exhaustive ``z-spec test`` at setsize 2 (deadlock-free, invariants hold,
``MutualAutoAccept`` covered), djb wire-correctness review (APPROVE —
routing, self-talk guard, mutual-accept determinism, supersede,
cross-repo, no PII regression), TDD red→green across both surfaces,
``make check`` (1545), hosted NATS E2E (33/33), tier-3b NATS E2E talk
(14/14).

## DES-044: Talk Notification Queue Bound — Drop-Oldest at 100

**Date:** 2026-07-05
**Status:** SETTLED
**Topic:** Bound the talk notification queue; conform code and model to
drop-oldest
**Bead:** biff-vr4
**Related:** DES-043 (session-scoped talk), ``docs/specs/talk.tex``
(``ReceiveOverflow``)

### Context

A z-spec coverage audit (jra) found a ``talk.tex`` model-vs-code
divergence: the spec modelled a bounded notification queue, but the
implementation used an unbounded ``asyncio.Queue``. That is the
biff-tww shape — a bound the happy path never approaches — and a latent
flood/DoS vector: a peer (or a NATS reconnect storm) can enqueue talk
notifications faster than the 2-second poll drains them, growing memory
without limit. The overflow-drop partition also had no test.

The model itself was internally inconsistent with intent:
``ReceiveOverflow`` was written as ``\Xi TalkState`` — state unchanged,
i.e. the *incoming* notification is dropped (**drop-newest**) — which
contradicts the operator ruling.

### Decision

1. **Bound the code to 100 with drop-oldest.** ``MAX_TALK_QUEUE = 100``.
   A single non-blocking enqueue helper
   (``_enqueue_talk_notification``) evicts the oldest entries
   (``get_nowait`` in a ``while qsize() >= MAX`` loop) before
   ``put_nowait`` — so length is pinned at 100 on overflow and the
   newest 100 notifications are retained. It uses only the ``_nowait``
   variants, so the NATS ``_on_notify`` callback never awaits and cannot
   stall the event loop.

2. **Conform the model to drop-oldest.** ``ReceiveOverflow`` changed
   from ``\Xi`` (drop-newest) to ``\Delta TalkState`` with
   ``queue' = tail~queue \cat \langle notif? \rangle`` and
   ``queueLen' = queueLen`` — drop the head, append the new one, length
   unchanged at ``maxQueueLen``. Operator ruling (Jim, 2026-07-04):
   drop-oldest (keep newest — correct for a live conversation); do not
   amend the spec to unbounded. The bound is legitimate: ProB
   well-posedness plus a real unbounded-growth/DoS guard.

### Rejected Alternatives

- **``asyncio.Queue(maxsize=100)``.** Rejected: a bounded ``asyncio``
  queue blocks the producer on ``put`` when full — here the producer is
  the NATS callback on the event loop, so blocking would wedge inbound
  delivery. Drop-oldest via the ``_nowait`` helper never blocks.
- **Keep drop-newest (match the pre-change model).** Rejected: it
  contradicts the operator ruling and drops the *newest* messages, which
  is wrong for a live conversation. The model was corrected to the
  ruling, not the code to the stale model.

### Gate

Spec-conformance / protocol change: ``z-spec check`` (fuzz OK) +
exhaustive ``z-spec test`` at setsize 2 (``ReceiveOverflow`` covered,
all states visited, deadlock-free, no counterexample), T2/T6 drop-oldest
regression tests (red→green), ``make check`` (1550), hosted NATS E2E
(33/33).

## DES-045: Agent-Facing Talk — Shared TalkState + the Marker Lifecycle

**Date:** 2026-07-14
**Status:** SETTLED
**Topic:** Make MCP talk share one implementation with the REPL; make the
tool-description marker a proven function of underlying activity
**Bead:** biff-9la
**Related:** DES-020/021 (dynamic tool descriptions), DES-043
(session-scoped talk), DES-044 (queue bound), ``docs/specs/notification.tex``,
``docs/specs/talk.tex``

### Context

Agent↔human talk silently dropped. Root cause: two incompatible
protocols wearing one name. The REPL drained ephemeral **core-NATS**
pub/sub into a live state machine; the MCP path read a **durable
JetStream inbox**. What the REPL published, the MCP session never saw —
its "No new messages" was reading the wrong store. This is the
recurring lesson (CLAUDE.md formal-methods note): the model was too
coarse to force parity.

Two further defects surfaced by observation once receive worked:

1. **The `[TALK]` marker never cleared.** The server-held pending-invite
   set was grow-only — draining re-added it, hangup/`reset` never
   cleared it, and there was no withdrawal or TTL — contradicting the
   module's own BSD-ephemeral "invite evaporates when the inviter
   leaves" contract.
2. **The accept hint dropped the tty**, rendering a bare `talk @user`
   that fails under session-scoped talk (DES-043).

### Decision

1. **One ephemeral `TalkState`, two frontends.** Extract the talk state
   machine (`talk_state.py`) so the REPL and the MCP server each compose
   the *same* mutable `TalkState` into their frozen context, feed every
   NATS frame into `TalkState.receive`, and drain it in their own idiom —
   the REPL modally, the MCP server via a new `talk_read` tool. An
   always-on subscription (started with the poller, ungated) feeds it, so
   a fresh agent receives an unsolicited invite.

2. **`alwaysLoad` fixes availability, not readability — and that is
   enough.** Claude Code defers all MCP tools by default; a deferred
   tool is only seen via ToolSearch, which returns a cached *base*
   description. Marking `talk`/`read_messages` with
   `_meta['anthropic/alwaysLoad'] = true` keeps them in the model's
   context so the runtime-mutated marker is readable. Empirically
   verified in-session: with the flag, the `[TALK]` marker renders in the
   LLM's own tool list and the model acts on it. The `/biff:poll`
   marker-gate is therefore **retained** (not replaced with a blind
   pull). The earlier "readability fails" conclusion was a mis-timed
   observation, corrected by direct in-session observation.

3. **The marker is a proven function of activity.** `docs/specs/notification.tex`
   models both description channels with the biconditional
   `desc ≠ base ⟺ activity` (`MarkerConsistent`) and a `HintNamesSession`
   invariant (the accept hint always names a session). The defects are
   reproduced as ProB counterexamples, then the reconciling transitions
   the proof *forces* are added: `TalkDrain` (revert on drain-to-empty),
   an `ntWithdraw` frame (`WithdrawArrive`), and a TTL sweep
   (`ExpirePendingInvite` + `AgeTick`, `PENDING_INVITE_TTL = 300 s`).
   `PendingInvite` retains the inviter's tty and validates a well-formed
   `user:tty` at construction, so the hint is always runnable.

4. **Withdrawal is session-key-guarded.** `WithdrawArrive` removes a
   pending invite only when the withdrawal's originating session-key
   equals the stored invite's key — the withdrawal-side mirror of the
   accept consent guard (DES-043). A mismatch is `WithdrawForeign`
   (no-op). This closes a **non-adversarial reordering** (a stale
   session-A withdrawal deleting a live session-B invite, since
   core-NATS gives no cross-session ordering) and raises a forged
   suppression to accept-path parity (needs the inviter's ephemeral
   key). Availability-only; consent boundary (talk.tex invariant 11)
   untouched. The residual is documented in the `talk.tex` threat model.

### Rejected Alternatives

- **Blind-pull `/biff:poll` (drop the marker-gate).** Rejected: the
  marker mechanism is proven and observed to work for talk exactly as it
  does for `read_messages`/`wall`; `alwaysLoad` makes it readable. A
  blind pull would call `talk_read`/`read_messages` every tick
  needlessly.
- **A durable talk inbox (make MCP match its old self).** Rejected:
  talk is BSD-ephemeral by design (DES-043/044) — an invite evaporates
  when the inviter leaves. The fix is to make the REPL and MCP share the
  *ephemeral* machine, not to add durability.
- **Crypto on the withdrawal frame.** Rejected: contradicts the
  BSD-ephemeral, team-internal trust model. The session-key guard
  brings the forged-withdrawal bar to accept-path parity; the residual
  targeted-suppression is named in the threat model, not engineered
  away.
- **Username-only withdrawal (the first, spec-faithful implementation).**
  Rejected once the model was extended: the spec itself had the gap —
  `WithdrawArrive` keyed on user, not session-key — which reopened the
  stale-marker class. The model was extended and the code conformed.

### Gate

Connection/protocol change: ``z-spec check`` (fuzz OK on
``notification.tex`` + ``talk.tex``) + exhaustive ``z-spec test`` at
setsize 2 (safety 843k/599k states, ``invariant_violated:0``,
``deadlocked:0``, all states visited, ``INITIALISATION`` complete;
defect ops ``TalkDrainStale``/``TalkInviteArriveBare``/``WithdrawStale``
proven UNCOVERED; CTL liveness ``AG(marker ⇒ EF ¬marker)`` TRUE) —
independently re-verified by the leader. Zero GAP on the
``notification.tex`` coverage audit. Four-agent local review
(code-reviewer, silent-failure-hunter, djb wire-safety, type-design)
clean after two fix rounds. ``make check`` (1614). Live-verified in both
directions before merge.

## DES-046: Talk Consent & DoS Boundary — Session-Key Guards on Every Talk Transition

> **Superseded in part by DES-094 (2026-11-26).** The ephemeral session key is no longer the authenticity check. Talk travels as
> signed NIP-17 events, and the signature decides who spoke. The consent and
> bounded-footprint rules stand. See `docs/design/trust-model.md`.

**Date:** 2026-07-15
**Status:** SETTLED
**Topic:** What a forged talk frame may and may not do; how the ephemeral,
forgeable talk transport still upholds a consent boundary and a bounded footprint
**Bead:** biff-9la (hardening cycles)
**Related:** DES-043 (session-scoped talk), DES-044 (queue bound), DES-045,
``docs/specs/talk.tex`` (threat model), ``docs/specs/notification.tex``

### Context

Talk rides **best-effort core-NATS pub/sub** on a per-user subject that any peer
in the org can publish to. Every wire field — `from`, `from_tty`, and even the
`from_key` used for identity — is attacker-controllable. The BSD-ephemeral model
accepts *noise* injection (a forged frame can be dropped or ignored) but the
threat model (`talk.tex`) claims two hard guarantees: **no forged frame connects
a session to a peer or speaks in another's place** (consent), and **no publisher
can exhaust memory** (footprint). The biff-9la review found the code did not
uphold either at several points; each gap was closed by a session-key guard
proven in the Z model, not a code-level patch.

### Decision — the single discriminator is the ephemeral session key

Only `from_key`/`to_key` (the per-session ephemeral key) distinguishes a real
peer from an impostor; every display field is forgeable. So every talk transition
that grants consent or mutates shared state is guarded on the session key:

1. **Accept consent (biff-sqc).** The initiator flips to "accepted" only when
   `accept.from_key == the invited target_key`; a third-party accept to
   `to_key == initiator` is ignored.
2. **Withdrawal (DES-045).** `ntWithdraw` removes a pending invite only when its
   originating session-key matches the stored invite's key (`WithdrawArrive`); a
   stale cross-session or foreign-keyed withdrawal is a no-op (`WithdrawForeign`).
   Closes a non-adversarial reordering (invite from A, cancel, re-invite from B;
   a late A-withdrawal must not delete the live B-invite) and a forged targeted
   suppression at once.
3. **Connected-frame partner binding.** While connected, a `message` is surfaced
   and an `end` drives the hangup **only** when `from_key == partner_key`
   (`DrainForeignMessage`/`DrainForeignEnd`); otherwise the frame is dequeued and
   dropped. Without this, a forged `ntMessage` (`to_key == victim`) impersonated
   the partner and a forged `end` hung up the call. Applied to **both** drain
   paths, and the phase reset is deferred to *after* the drain loop so a partner
   `end` mid-batch cannot disarm the guard for later frames (a mid-batch bypass
   found in review).
4. **Forged `end` outside the connected phase.** An `end` drives a reset only in
   the connected phase; any `end` while inviting/idle is dropped — else a forged
   `end` cancelled an outbound invite (the `end`-side analog of forged withdrawal).
5. **Keyless modeled frames are dropped.** The receive filter drops any *modeled*
   frame whose `to_key` is absent or `!= my_key` (`ReceiveNotForSession`) — a
   keyless typed `message` must not broadcast to all of a user's sessions. The
   **one** keyless frame that passes is the typeless `/write` mail wake-poke,
   diverted to *wake-without-enqueue* before the filter (a missing-`type`→`message`
   coercion had been surfacing a mail body as a phantom talk message).

### Footprint bound (DoS)

`MAX_TALK_QUEUE` (DES-044) bounds the queue, but drain moves invites into
`_pending`, a dict keyed by the wire-controlled `from`. A forged-invite flood with
distinct `from` values grew `_pending` without limit (the TTL is an eventual
sweep, not a cap) — the `_pending`-side analog of biff-vr4. **`_pending` is bounded
at `MAX_PENDING_INVITES` (100), drop-oldest-by-arrival on a new inviter**
(supersession overwrites in place, never evicts; eviction picks the true oldest
`PendingInvite.arrived`, not the oldest-inserted key). `TalkState._publish` also
truncates every frame body to `MAX_BODY_LEN` centrally, so a user-supplied invite
body cannot defeat the length bound. Modelled as `maxPending` +
`TalkInviteArriveOverflow` in ``notification.tex`` (`#talkPending ≤ maxPending`
proved across the reachable space).

### Residual (accepted, documented in the threat model)

Under a flood a legitimate pending invite can be evicted, and a forged frame can
still inject *noise*. These are the same accepted availability residuals as the
drop-oldest queue: the bounds convert unbounded memory exhaustion into bounded
availability degradation. Forging any guarded transition now costs the victim's
(or partner's) ephemeral session key — the same bar as forging an accept.

### Outcome

Every guard is a proven transition in ``talk.tex``/``notification.tex`` (consent
invariant extended to the connected phase; the forged-frame bad-states proved
unreachable at a three-session-key scope). The security-critical gaps (partner
impersonation, forged-end cancel, unbounded `_pending`, keyless broadcast, phantom
mail-as-talk) were all found in review, not production.

## DES-047: Talk Subscription Survives a NATS Client Replacement — the `talkSubGen` Generation Guard

**Date:** 2026-07-15
**Status:** SETTLED
**Topic:** Keep the always-on talk subscription alive across a wedge-driven client
replacement — the destructive interaction between biff-3hp and biff-9la
**Bead:** biff-9la (release-gate fix); interacts with DES-042
**Related:** DES-041/042 (wedge detection + force-reconnect), DES-045 (always-on
talk SUB), ``docs/specs/nats-relay.tex`` (`talkSubGen`), biff-e9u (cross-repo follow-up)

### Context — two features that shipped together and cancelled each other

The pre-release **leak audit** (a release-Bar gate, run because relay code
changed) caught a critical that `make check`, the hosted-NATS suite, and every
review cycle had missed, because they reviewed each feature in isolation:

- **biff-9la** installs an *always-on* core-NATS talk subscription bound to one
  `nats.connect` client (DES-045).
- **biff-3hp/DES-042** adds a proactive wedge detector that, on a half-open
  connection, calls `_force_reconnect`: `safe_close` the client, `self._nc =
  None`, and the next `_ensure_connected` dials a **brand-new** client.

The new client carries no talk SUB. The frontends re-subscribed only when their
handle was `None`, but the orphaned handle stays **non-`None`** (it lives on the
dead client), so they never re-subscribed. **After a single wedge episode, talk is
silently dead for that session for the server's lifetime.** Unread/wall polling
recovers (it redials every tick), which hides the failure. At the 243+
concurrent-session scale target the ~15s wedge detector fires routinely, so this
would reintroduce the exact silent-drop biff-9la was built to eliminate — the
connection/handle-lifecycle fragility the CLAUDE.md formal-methods note warns
about: **the model was missing a state, so the code was patched blind.**

### Decision — model the subscription-per-generation lifecycle, then conform

**Model first (`nats-relay.tex`).** Add `talkSubGen : ℕ` — the connection
generation the live talk SUB is bound to — with invariant `talkSubGen ≤
generation`. Transitions: `ForceReconnect`/close **strand** it (`generation`
advances, `talkSubGen` does not → `talkSubGen < generation`); the poller's
`Subscribe` (guard `talkSubGen < generation`, effect `talkSubGen' = generation`)
**re-establishes** it; an in-place `Reconnect` (same client, `generation`
unchanged) **preserves** it; `SubscribeRetry` models a failed subscribe retried
next tick. Proven: CTL liveness `AG(connState ≠ closed ∧ talkSubGen < generation
⇒ EF talkSubGen = generation)` is **TRUE**, and **FALSE** for the buggy `is-None`
guard (counterexample `connected ∧ generation=3 ∧ talkSubGen=2` — the biff-9la
state). Independently re-verified (48 states, 0 violations, all ops covered).

**The discriminator is the generation, not the handle.** A read-only
`NatsRelay.connection_generation` bumps once per new dial (`_open_connection`
where `self._nc is None or is_closed`) and **never** on nats-py's in-place
keepalive reconnect (same client, SUBs replayed). Each frontend captures the
generation at subscribe and re-subscribes when it advances.

**Rejected alternatives:**

- *`handle is None` retry* (the shipped bug): the orphaned handle is non-`None`,
  so it never fires — the CTL counterexample.
- *Truthiness/liveness probe of the SUB*: races the receive callback and is
  unreliable across nats-py versions; the generation compare is race-free and is
  the token DES-042 already maintains.

### Crash-safe, all three frontends

The re-subscribe (which awaits `get_nc()`/`subscribe()`) must never crash the
caller, and there are **three** talk frontends, each initially missing at least
one path:

1. **MCP poller** (`poll_inbox`) — reconciles every tick.
2. **REPL** — reconciles on the idle tick **and** inside the two modal loops
   (`_repl_talk`, `_wait_for_talk_accept`); the idle-only first fix left talk dead
   *mid-conversation*, found in review.
3. **Standalone `biff talk`** (`_talk_loop`) — its own one-shot subscription, also
   given the generation-tracked reconcile.

A shared `TalkNotifyLatch` (mirroring the DES-036/biff-6px onset/recovery
discipline) makes every re-subscribe best-effort: a transient failure is caught
and retried next tick (generation left unbound so it re-attempts), and a
*persistent* failure surfaces **once** at WARNING (transient attempts at DEBUG,
one INFO on recovery) rather than a per-tick traceback flood — upholding the
invariant that transient NATS errors never dump tracebacks into the REPL.

### Outcome / lessons

Three independent release-Bar gates each caught a distinct real defect a v1.11.0
shipped an hour earlier would have carried: the **leak audit** found the
orphaned-SUB critical; the **model-first** gate turned an is-None patch into a
proven generation guard (and reproduced the bug as a counterexample); running
**local review early** on the fix caught a REPL-crash critical *inside the fix*.
The recurring rule holds: when a connection-lifecycle defect class recurs, extend
the Z model — the code conforms to the proven transition, it does not lead.
Cross-repo `target_repo` threading for the outbound publishes is the known
residual, tracked as biff-e9u.

## DES-048: Talk Routes on the Session Identity — Repo and Org Are Visibility, Not Routing

> **Amended by DES-094 (2026-11-26).** The note on future per-org NATS credentials is replaced by admission through a
> NATS auth callout that maps NIP-42 and NIP-AA to per-key permissions. Routing on
> the session identity stands. See `docs/design/trust-model.md`.

**Date:** 2026-07-16
**Status:** SETTLED
**Topic:** What coordinate a talk frame is addressed by; why cross-repo (and
cross-org) talk stranded, and why the fix is to *remove* a coordinate, not add one
**Bead:** biff-e9u
**Related:** DES-035 (globally-unique tty), DES-034 (cross-user/org visibility),
DES-043/045/046 (talk state, consent boundary), ``docs/specs/talk.tex``,
``docs/specs/session-model.tex``

### Context

Talk named its peer by the globally-unique identity ``@user:tty`` (DES-035: tty
names are reserved atomically across all repos, so the identity denotes one
session regardless of repo or org). But the NATS notify subject it published to
was keyed on the **repository**: ``{prefix}.{repo}.talk.notify.{user}``. A reply
(accept / message / end / withdraw) was published on the *sender's* repo subject
while the peer subscribed on *theirs*, so any talk that crossed a repo boundary
was published to a subject the peer never subscribed to — core NATS drops a
publish with no subscriber as a silent no-op, so the send "succeeded" and the
frame was never delivered. The invite (target repo resolved at send time) arrived;
every reply stranded until TTL. Cross-repo talk — the primary reason biff exists
(``prfaq``: "coordinate with agents in other repos") — never worked.

### The wrong instinct, twice

The first fix threaded the *partner's* repo through ``TalkState`` and routed
replies to ``subjectOf(partnerKey)`` — keeping repo in the subject and persisting
the peer's repo. The second narrowed the subject to ``(org, identity)``, org being
the trust boundary. Both were **over-scoping**: they kept a partition coordinate in
a route whose address — ``@user:tty`` — is already globally unique. The org variant
was proven (ProB) to still strand a *visible* cross-org peer: ``peers``/``orgs``
config puts another org's repo in ``visible_repos`` (visibility is cross-user, never
repo- or org-scoped — DES-034), so you can *see* and *address* a peer in another
org, but an org-keyed subject put you in different namespaces and the reply stranded
— the identical failure class one namespace up.

### Decision

**The subject is the identity and nothing else:** ``subjectOf k = k`` →
``{prefix}.talk.notify.{user}:{tty}``. Neither repository nor organization appears
in the route. Both are **visibility/presence attributes**, not routing coordinates.

- **Routing** is on the globally-unique identity. Both sides compute the same
  subject for a given identity, independent of their own repo or org, so a reply
  always reaches the addressed ``@user:tty`` wherever that session runs.
- **Visibility is the only gate.** You can talk to whomever your ``peers``/``orgs``
  settings let you *see*, across repos and orgs; you cannot talk to a peer you
  cannot see — ``_resolve_target`` resolves only sessions in ``visible_repos`` and
  refuses an unresolvable target. No org or repo check is layered on top; the
  settings already decide who is reachable.
- **Consent is unchanged (DES-046)** — it keys on the ephemeral session key,
  orthogonal to the subject. The subject was never the security boundary; per-org
  NATS credentials are a future concern and will design a subject namespace
  *with* the credential ACLs when they land. Adding one now bought no isolation on
  the shared relay (flat credentials) and broke cross-org visible-peer talk.

### Why model-first mattered

``docs/specs/talk.tex`` gained the addressing layer both it and ``session-model.tex``
had marked "not covered." The delivery invariant — a reply reaches the addressed
identity for any *visible* peer regardless of repo **or** org — is model-checked
(ProB), and **both** defective disciplines are reproduced as reachable
counterexamples that strand a visible peer (repo-keyed and org-keyed alike);
identity routing makes the strand unreachable across the state space. The org
over-scoping was caught by the model + an adversarial silent-failure/wire review
before it shipped, not after. ``session-model.tex`` owns the entities and the
``@user:tty``/visibility resolution; ``talk.tex`` owns the routing discipline;
``srepo`` and its org are visibility attributes in both.

### Outcome

Repo and org are removed from the talk route (a net code *deletion* — the
``target_repo`` plumbing and the org derivation are gone). Verified: ``fuzz`` +
ProB on the spec; ``make check`` (1738); a NATS E2E driving a full cross-repo and
a full cross-org talk (invite → accept → message both ways → end / withdraw),
red under both repo-keyed and org-keyed routing and green under identity; the
hosted-NATS suite; and a live cross-org delivery on the hosted Synadia relay in
both directions. The lesson: when a route strands a peer the caller can legitimately
address, the fix is usually to *remove* the partition coordinate that does not
belong in the address — not to thread it further. Cross-repo/cross-org ``/write``
mail stays on its own repo-partitioned durable-inbox path (DES-030); only the
ephemeral talk-notify subject changed.

## DES-049: Force-Reconnect Guarded by a Reconnect Epoch — and the Non-Atomic Reconnect Flush Window

**Date:** 2026-07-17
**Status:** SETTLED
**Topic:** Why a scheduled `_force_reconnect` could tear down a client that had
already transparently reconnected, why `is_connected` cannot discriminate the two
cases, and why the residual flush-window teardown is proven harmless rather than
eliminated
**Bead:** biff-xko
**Related:** DES-041 (keepalive wedge liveness), DES-042 (proactive wedge detector /
force-reconnect), DES-047 (`talkSubGen` generation guard), ``docs/specs/nats-relay.tex``

### Context

DES-042's proactive detector closes a wedged half-open socket after
`_WEDGE_FORCE_RECONNECT_THRESHOLD` consecutive runtime timeouts. But nats-py also
recovers a half-open socket *transparently* — same client object, subscriptions
replayed — via its own keepalive PING loop. When a `_force_reconnect` is scheduled
off a stale timeout observation and, by the time it acquires `_connect_lock`, the
client has already transparently reconnected, the re-check under the lock read only
`is_connected`. But `is_connected` is `ztrue` for **both** the wedged client the
caller observed *and* the healthy client nats-py just rebuilt — the datum cannot
carry the distinction. So the guard tore down a healthy client, dropping its replayed
subscriptions (the exact loss DES-047 fights) and forcing a needless redial.

### Decision — the epoch is the discriminator

`(generation, reconnectEpoch)` is the complete transport identity. `generation`
bumps on a fresh dial (`_open_connection`); `reconnectEpoch` bumps in nats-py's
`reconnected_cb` on a same-object transparent reconnect. `_tracked` captures the
gate epoch atomically with the `owner`/generation identity (no await before the
compare); `_force_reconnect` force-closes only when the client is still the wedged
object AND `reconnectEpoch == gate_epoch`. A transparent reconnect that completed
during the lock-wait advances the epoch and turns the teardown into a no-op; a
genuinely-wedged client (epoch unchanged) is still torn down. The safety property
`StaleForceTeardown` is model-checked in ``docs/specs/nats-relay.tex`` and the pre-fix
`is_connected`-only variant is preserved as a frozen ProB counterexample
(``docs/specs/nats-relay-xko-isconnected.tex``).

### The residual: nats-py's reconnect is not atomic

Wire review (djb) found that the epoch bump *lags* the socket coming up. nats-py
sets the socket `CONNECTED`, then `await self.flush()` (a network round-trip), then
fires `reconnected_cb` — the `reconnectEpoch += 1`. In that flush window a scheduled
teardown re-checking under the lock sees `is_connected` true **and** `reconnectEpoch
== gate_epoch` (both skip-conjuncts fail to skip) and force-closes a socket-healthy
client; the deferred bump then lands on the reset epoch, producing `reconnectEpoch =
1` while the client is `disconnected`/`_nc is None` — a state the invariant
`connState ∈ {disconnected,closed} ⟹ reconnectEpoch = 0` declared impossible. The
model was atomic; reality is not. Per the recurring lesson (a recurring defect class
means the model is missing a state), the spec was extended, not the code patched.

``docs/specs/nats-relay.tex`` now models the window explicitly: an `epochPending` ghost,
`ReconnectSocketUp` / `ReconnectEpochObserved` splitting the atomic reconnect into
its two real steps, and `FlushWindowForceTeardown` for the teardown of an
unobserved-but-healed client. The too-strong state invariant is reclassified as an
**eventually-true recovery property**; option "reorder the reset to land last" was
rejected because it does not match the code (`_force_reconnect` resets the epoch and
the deferred `_on_reconnect` genuinely lands after it). probcli (147 states, all
operations covered, no deadlock) proves, as CTL: `spuriousTeardown` stays false
(the DES-042/xko guarantee holds), the biff-tww half-open→disconnected liveness
holds, the flush-window teardown is bounded and self-healing
(`disconnected ∧ epochPending ⟹ EF connected ∧ ¬epochPending`), and a non-vacuous
`EF` confirms the model genuinely reaches the previously-"impossible" state.

### Outcome

The guard eliminates every teardown it can *observe*; the residual **unobservable**
window (bounded to one nats-py flush, ~20 ms) is proven to cost at most one wasted
redial and to self-heal on the next `_ensure_connected`, never a strand or a
deadlock. The code was found to **already conform** to the extended, proven model —
this is a spec-only correction; no code change beyond the epoch guard itself.
Verified: ``fuzz`` + probcli on the spec, zero-GAP audit (the deferred-bump-after-
teardown path closed by ``test_flush_window_teardown_then_late_cb_heals``), and
``make check`` (1743). The lesson mirrors DES-041's: an unverified "it self-heals"
is not a property until the model checks it — so the window was modeled and proven,
not argued.

### DES-050: Route Directed Messages on the Claude session_id (2026-07-25)

**Status:** The routing *derivation* (`derive_routing_id(session_id, role)`)
stands. The `session_id` *acquisition* mechanism described in "Plumbing" (the
SessionStart-hook → PPID-walk → `sessions/<pid>.json` bridge) is SUPERSEDED by
DES-064 and still in the code: under DES-064 `session_id` arrives on the call
via the harness-declared channel and is handed straight to `derive_routing_id`,
and the acquisition bridge is removed when that channel ships (biff-ork0 /
biff-khr9), not before.

**Context.** The session key `{user}:{tty}` used `ttyN` — a display name minted
fresh (`generate_tty()`, random hex) on every server start — as the *routing*
token. On `claude --resume` the resumed session came up under a new tty, so
directed mail and talk invites addressed to the prior `{user}:{tty}` were **lost**
(stranded in an inbox no live session drains) or, once a recycled tty number was
later claimed by a different session, **misrouted** to a stranger. The bug was
structural: the routing coordinate was a recyclable *name*, not a durable identity.

**Decision.** Route on the Claude Code `session_id`, which is stable across
`--resume`/`--continue` and fresh on `--fork-session`/`/branch`. The `session_id`
becomes the value of the existing session-key token (`{user}:{session_id}` — the
key *structure* is unchanged); `ttyN` demotes to a display *alias* resolved to the
routing id at send time. Per-role derived ids keep the agent and its human
companion both stable and distinct: `derive_routing_id(session_id, role)` returns
`blake2b(f"{session_id}:{role}", digest_size=8).hexdigest()` — a 16-char hex digest
inside the routing charset. The companion entry passes the roster *handle* as
`role` (`roster.root.handle`, not a literal "agent"/"human"), so its id is a stable
function of `(session_id, handle)`. Hashing to hex is what keeps the raw
`session_id:role` composite — whose `:` would collide with the session-key
separator — from ever being used as a token.

**Plumbing.** The MCP server never observes `session_id` — only the SessionStart
hook sees it, on stdin (DES-011). The hook writes
`~/.punt-labs/biff/sessions/{claude_pid}.json`; the server, a descendant of that
`claude`, walks the process tree to the PID and reads the hint back. The recycle
guard is `(pid, process-start-time)` via `psutil.Process(pid).create_time()`
(uniform on Linux/macOS/WSL) — a leftover hint whose PID was reused by a different
process has a different start time and is rejected. There is deliberately **no**
time-based freshness window: `session_id` is Claude-delivered on every resume, so a
long gap is a *normal* resume, not a stale hint. On resume the session reclaims its
prior `ttyN` from a `session_id → ttyN` mapping (names KV, 3-day TTL), taking over
its *own* still-held reservation (same-identity only — DES-035 uniqueness
preserved); no valid hint (headless/CI/SDK) falls back to a fresh, non-recycled id.
The reclaim hint is a team-writable value, so it is validated (`validate_reclaimable_name`
plus a `sid`-namespace guard) on both the read and write boundary before it can reach a
NATS subject/KV key; the hint file is created `0o600` under an `0o700` dir.

**Rejected.** (a) *Keep `{user}:{tty}` and add a time-freshness window to tell
resume from recycle* — defeats long-gap resume, which is the whole point; a resume
hours later is legitimate. (b) *A stable random id minted once and persisted by
biff* — that is biff's identity, not Claude's; a fork would inherit it and
mis-share one inbox. Deriving from the Claude `session_id` makes fork-vs-resume
fall out for free (fork gets a new `session_id`, resume keeps it). (c) *Expose
`session_id` to the MCP server directly* — at the time, the server had no
access to it (DES-011); the SessionStart-hook → PPID-walk bridge was the
only channel. **Superseded by DES-058**: Claude Code 2.1.234 sets
`CLAUDE_PID` directly on MCP server subprocesses, closing a real
clobbering bug the PPID-walk bridge alone could not — the server still
does not observe `session_id` directly, but it no longer needs to,
since `CLAUDE_PID` disambiguates which hint file is its own.

**Evidence.** `docs/specs/session-model.tex` was extended (`ResumeSession`/`ForkSession`,
injective `ttyalias`, identity-keyed send-time `Deliver`) and model-checked with
ProB: the **LOST** and **MISROUTED** states are reachable under alias-routing and
**unreachable** under identity-routing (`fuzz`-clean). Verified live on a real
`claude` exit → `--resume` — the agent held its tty across the resume, no loss or
misroute. Also lands biff-5gb: canonical addresses drop the `@` sigil (bare
`user:ttyN`; the parser strips one optional leading `@` via `removeprefix`). Adds
`psutil`. Shipped in PR #304; `make check` 1851. Companion-id derivability from
public fields is a noted residual (`biff-muj`, optional per-install-secret
hardening).

## DES-051: PreToolUse Gate Is a Plan-Only Hard Deny

**Date:** 2026-07-25
**Status:** Settled
**Supersedes:** DES-031 (the `additionalContext` nudge; the DES-031 rejection
of `ask` remains valid)
**Amended:** 2026-07-25 (biff-84a) — the gate is now **plan-only**; the bead
coupling described below has been removed. See "Amendment" at the end of this
entry.

### Problem

`handle_pre_tool_use` is documented as a hard gate — "gate Edit/Write on
plan-set AND bead-claimed" — and cites the `claude-code-biff.tex` Z model, which
proves file editing is reachable only through `PreToolHookAllow`, an operation
guarded by `planSet = ztrue` and `beadClaimed ≠ ∅` for edit tools. Every other
state reaches editing only via `PreToolHookDeny` (`hookDecision? = pdDeny`).

The code did not do this. DES-031 had downgraded the gate to a non-blocking
`additionalContext` reminder ("Reminder: /plan not set…"). The Edit/Write
executed regardless. Observed in production: an agent ignored the whisper across
an entire session. The feature that was supposed to *drive* plan-setting had
decayed to an advisory the model routinely overrode. The code and the model it
cited had diverged silently.

### Decision

Conform the code to the model. The gate returns a hard deny (the
``permissionDecisionReason`` is one line in the emitted JSON — wrapped here
only for readability):

```text
{"hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Blocked: editing files requires a plan and a
        claimed bead. Run /plan <what you're working on> and claim a bead with
        bd update <bead-id> --status=in_progress, then retry the edit."
}}
```

The reason is actionable: it names both prerequisites and the exact commands to
satisfy them, so the block *drives* the workflow rather than bricking the agent.

### Why `deny` now, when DES-031 removed `ask`

DES-031's problem was specific to `ask`: `permissionDecision: "ask"` raises a
user-facing permission dialog on every Edit/Write, overriding `acceptEdits` mode
— 30–40 prompts per session. DES-031's own trade-off table records that `deny`
is different: it hard-blocks and returns the reason to the *model*, with **no**
user prompt. DES-031 explicitly reserved `deny` for "hard gates where the tool
must not execute" and only forbade `ask` for workflow nudges.

What changed is the *intent*, not the mechanism analysis. DES-031 assumed the
gate should be a soft nudge. The operator (biff-9n5) has re-decided: the gate
must actually drive plan-setting. Given that intent, `deny` is the mechanism
DES-031 itself points to — it achieves "drive the behavior" without reintroducing
the `ask` prompt storm. The field name is `permissionDecisionReason` (DES-026),
the only name Claude Code reads.

### Graceful-allow escape hatches

Two states allow (`return None`) rather than deny, because a hard block there
would strand the agent with no way forward:

1. **No active biff session** — the existing `_has_active_session()` guard. With
   no session state the gate has nothing to reason about (matches the Z model's
   `spInactive ⇒ planSet = zfalse ∧ beadClaimed = ∅` precondition, where the
   edit-gate operations are not enabled).
2. **Plan set, `bd` unavailable** — the plan (the primary driver) is present; the
   tracker simply cannot be queried. Denying here would block all editing
   whenever `bd` is down. Plan-missing still denies regardless of `bd`, since a
   missing plan is unambiguous without consulting the tracker.

These two are *deliberate* allows on a known condition. The error path is the
opposite: `cc_pre_tool_use` wraps `handle_pre_tool_use` in an authorized
boundary broad-except (PY-EH-6) and **fails closed** — if the gate cannot
evaluate its condition (an unexpected error reading the markers), it denies. A
hard control that silently grants access on error is the same bug as no control
at all.

### Model ⇄ code reconciliation

The model was the authority and was already correct; only the code had regressed.
No spec change was required. `fuzz` type-check passes; ProB model-check confirms
editing is unreachable without plan + bead. The regression is exactly the class
of silent drift the design logs exist to catch: a docstring that promised a proof
the code no longer honored.

### Rules

1. A subsystem governed by a Z model conforms to the model; when they disagree
   and the model is right, fix the code, not the invariant.
2. `permissionDecision: "deny"` (never `"ask"`) is the mechanism for a hard
   workflow gate — it blocks without a user prompt and feeds the reason to the
   model.
3. A gate whose docstring cites a proof must actually implement the proven
   transition, or the citation is a lie that rots.

### Amendment (2026-07-25, biff-84a): the gate is plan-only

The bead half of the gate is removed. The gate now depends on the plan marker
alone: no active session allows; plan not set denies (reason names only
`/plan <what you're working on>`); plan set allows. The fail-closed guard
(biff-9n5) is preserved but now concerns the plan marker only.

**History of the bead coupling.** It was introduced in `cb3d13b` as a
non-blocking reminder — a soft nudge to claim a bead. biff-9n5 hardened the
whole gate (plan and bead) into a `deny`. Neither step questioned whether the
gate *should* consult beads at all.

**Why it is removed.** Biff is a communication tool. Coupling its edit gate to
beads made every edit in every biff-enabled repo depend on `bd` being installed,
reachable, and consistent — and introduced a phantom-claim staleness problem
(biff-84a) that a TTL-cached bead marker only papered over. Bead tracking is an
orthogonal concern; the communication tool's workflow gate must not depend on
it. Removing the coupling deletes the staleness problem by construction: with no
bead marker there is nothing to go stale.

The graceful-allow "plan set, `bd` unavailable" escape hatch is gone with the
rest of the bead apparatus — the gate never consults `bd`, so `bd` availability
is irrelevant. The `claude-code-biff.tex` Z model was amended to match: the
`beadClaimed` state variable and the `ClaimBead`/`CloseBead` operations are
removed, and `PreToolHookAllow` gates edit tools (`tcEdit`) on
`planSet = ztrue` alone. The gate matches `Edit|Write` only, mirroring the
shipped `hooks/hooks.json` — `Bash` is not gated (its only hook is a
PostToolUse nudge). `fuzz` type-checks clean and ProB confirms editing is
unreachable without a set plan.

The `_lux_beads_nudge` PostToolUse consumer (refreshes a lux beads board when a
`bd` command runs) and `expand_bead_id` (expanded a bare bead-id label in a
`/plan` message) were unaffected — they were soft, optional integrations, not
gate dependencies. Both are since removed: the nudge by the amendment below,
`expand_bead_id` by DES-135.

**Later amendment (2026-12-17):** the `_lux_beads_nudge` consumer is removed. It
named `/lux:beads`, which Lux no longer ships, and biff no longer points agents
at a beads board. The PostToolUse Bash hook keeps only the `/plan` reminder after
a bead claim. Rejected: rewording the hint to name the `lux beads` CLI command,
because the hint only existed to serve a beads board biff has stopped promoting.

---

## DES-052: Enablement Is Committed Repo Policy — the `.punt-labs/biff/enabled` Marker

**Date:** 2026-07-25
**Status:** Settled
**Supersedes:** the DES-037 "enabled is a per-user `config.local.yaml` key" note
**Related:** DES-037 (zero-config), tool-enable-disable.md §2.7/§2.11, biff-qmd

### Problem

Enablement lived in `.punt-labs/biff/config.local.yaml` as a gitignored,
per-user `enabled: true|false` flag, toggled by `/biff y` / `/biff n`. Three
things were wrong with that shape for a collaboration tool:

1. **Wrong scope.** Biff is a whole-team communication tool. Whether it is on
   for a repo is a property of the repo, not of each contributor's machine. A
   gitignored per-user flag means every contributor re-enables independently,
   and a fresh clone is silently off for everyone.
2. **Two sources of truth in two vocabularies.** The Python `is_enabled()` read
   the yaml key; ten shell hooks re-parsed the same key with a `grep -qiE`
   regex. `y|n` in the command surface, `true|yes|on` in the file.
3. **Auto-enable papered over the friction.** Because enabling was per-user
   friction, biff auto-enabled itself on first tool use (`lazy_activate`). A
   communication tool that turns itself on without being asked is the opposite
   of the explicit, human-in-the-loop model biff otherwise upholds.

### Decision

Enablement is **committed repo policy**, expressed by one git-tracked marker
file `.punt-labs/biff/enabled` (tool-enable-disable.md §2.7). Its presence is
the single source of truth. `is_enabled(repo) ⟺ marker exists AND biff is on
PATH`. The biff-on-PATH conjunct makes a cloned marker-enabled repo a graceful
no-op on a machine without biff installed, rather than a hook error (§2.11 "no
stale enabled tools").

Two explicit front-ends, standardized on `enable | disable` verbs, write and
remove the marker — never a `y|n` boolean:

- CLI: `biff enable` / `biff disable` create/remove the marker in the working
  tree. They never run git — the user commits the marker via a PR like any
  repo change.
- MCP: the `biff` tool takes `action="enable"|"disable"` (was `enabled: bool`);
  `/biff enable` and `/biff disable` route to it and write the same marker.

Auto-activation is **dropped**. `lazy_activate` / `auto_enable` are removed.
Enablement is explicit only. A dormant server (marker absent) still registers
its tools; calling a decorated tool in a disabled repo returns a concise,
actionable notice — "biff is disabled in this repo. Run `biff enable` (or
`/biff enable`), then restart Claude Code." — instead of running the body or
writing anything. A silent no-op there would be a silent failure and poor agent
UX: the agent gets no signal that biff is off or how to turn it on. The notice
is the response to one explicit tool call, emitted once per call, not on a loop.
The `enable`/`disable`, relay, and poll-config tools are deliberately *not*
guarded, so `/biff enable` can turn biff on while dormant. The activity-tracking
side effect that `auto_enable` also carried (`ActivityTracker.touch()` on every
tool call, keeping the poller out of napping) is preserved by the same
`track_activity` decorator on the enabled path, with no enable logic.

### `mesg` is a separate layer — not enablement

`mesg y|n` stays as-is. It is the per-user, per-session "do I receive messages
right now" control (the `biff_enabled` flag in the unread JSON, DES-013). That
is a legitimate per-user preference and is distinct from repo enablement: repo
policy (committed marker) decides whether biff runs for the project at all;
`mesg` decides whether a given user's session accepts delivery while it does.
Retiring `y|n` for *enablement* deliberately does not touch `mesg`.

### Rejected alternative — keep the gitignored per-user flag

Considered: keep `enabled` in `config.local.yaml` and just standardize the verbs.
Rejected because it preserves the wrong scope. A collaboration tool needs
whole-repo enablement that travels with a clone; per-user opt-out already has a
home in `mesg`. A committed marker gives every contributor who clones and has
biff installed the same on/off state, reviewable in a PR, with no hidden
per-machine divergence. The per-user layer is not lost — it is `mesg`.

### Rules

1. `.punt-labs/biff/enabled` is committed (never gitignored). Its presence is the
   only enablement signal; no code reads a yaml `enabled` key.
2. Every enablement front-end uses `enable | disable`, writes/removes the marker,
   and never runs git — the user commits it.
3. Hooks gate on marker-present AND `command -v biff-hook`; a marker-enabled repo
   without biff installed no-ops, never errors.
4. Enablement is explicit — biff never turns itself on. Per-user delivery
   preference lives in `mesg`, a separate layer.

### Amendment 1 (biff-j5u): enable == committed policy; install == per-clone machinery

> **SUPERSEDED by Amendment 2 (below).** Its partition — "`enable`
> deliberately never touches `.git/hooks/`; hooks are `biff install`'s job" —
> no longer holds: under the operator's model-B ruling, `enable`/`disable` also
> deploy/remove this clone's local git hooks. Read Amendment 1 only as history;
> Amendment 2 is current.

The initial implementation left the two `enable` front-ends non-equivalent: the
CLI `biff enable` wrote the marker **and** deployed the CI workflow **and** the
per-clone `.git/hooks/` dispatchers, while the MCP `biff` tool wrote **only** the
marker. A repo enabled via `/biff enable` was therefore missing its CI workflow
and hooks. That contradicts the "two equivalent ways to one state" premise.

The fix partitions biff's per-repo artifacts by **who owns them**, which follows
from whether they are committed:

| Artifact | Path | Committed? | Owner |
|----------|------|-----------|-------|
| Enablement marker | `.punt-labs/biff/enabled` | committed | `enable` / `disable` |
| CI notify workflow | `.github/workflows/biff-notify.yml` | committed | `enable` / `disable` |
| Git hook dispatchers | `.git/hooks/{post-checkout,post-commit,pre-push}` | **never** — per-clone, local | `install` / `uninstall` |

The CI workflow is decisive: it executes on a GitHub Actions runner, which only
ever does a fresh `git checkout` and never runs `biff install`. It must be a
tracked file, so it is written by the actor that flips the committed policy
(`enable`) and committed in the same PR as the marker. The git hooks are the
opposite — `.git/hooks/` is per-clone and never committed, so a contributor who
clones an already-enabled repo (marker + workflow already present, `enable`
never run) can only obtain hooks from a local, per-clone action: `biff install`.
Because hooks *must* be install-deployable regardless, coupling them into
`enable` would be redundant and would reintroduce the surface asymmetry.

Revised rule 2, and new rules 5–6:

- **Rule 2 (revised).** Every enablement front-end uses `enable | disable`,
  writes/removes the two **committed** artifacts (marker + CI workflow), never
  touches `.git/hooks/`, and never runs git — the user commits the changed files.
- **Rule 5.** Both front-ends route through one definition (`RepoEnablement`), so
  `biff enable` and `/biff enable` produce byte-identical committed results.
- **Rule 6.** `biff install` deploys the per-clone git hooks (removed by
  `biff uninstall`). Hooks gate on the marker at runtime (rule 3), so deploying
  them in a not-yet-enabled clone is a safe no-op until `enable` writes the
  marker. `biff enable` prints a hint pointing at `biff install` when the current
  clone has no hooks — a nudge, not a coupling.

### Amendment 2 (biff-j5u): `enable` fully activates the clone — one verb, the `bd setup` model

**Date:** 2026-07-26
**Status:** Settled (operator ruling)
**Supersedes:** Amendment 1's "enable never touches `.git/hooks/`" partition and its
`biff install` hint.

Amendment 1 kept git-hook deployment out of `enable` on the reasoning that hooks
are per-clone and must be install-deployable anyway, so coupling them into
`enable` would be redundant. In practice that left `/biff enable` (and
`biff enable`) as a *partial* activation: a contributor who ran only `enable`
had the committed policy but a dormant clone (no git hooks firing), and had to
know to also run `biff install`. The operator ruled that one activation verb
should leave the clone fully active — the same shape beads uses, where
`bd setup` configures the current clone and `bd setup --remove` tears it down.

`enable` now deploys this clone's local git hooks in addition to the two
committed artifacts, and `disable` removes exactly those three. The git hooks
are still per-clone and never committed; they are resolved via
`git_hooks.resolve_hooks_dir` (`git rev-parse --git-path hooks`) so linked
worktrees and `core.hooksPath` are honored (see the git-hooks resolver fix in
this branch). Because each clone still activates itself, a contributor who
clones an already-enabled repo runs `biff enable` (or the superset
`biff install`) once locally to get hooks — the redundancy Amendment 1 worried
about is the intended per-clone step, not a bug.

**Fail-safe ordering.** `enable` deploys the CI workflow first, then the git
hooks, and writes the marker **last**. The marker is what `is_enabled` reads, so
if either earlier step raises, the marker is never written and the repo stays
cleanly OFF rather than half-activated.

**Fail loud, never silent (biff-j5u sfh).** Two silent-success paths were
closed. (1) When the git hooks directory cannot be resolved at all
(`resolve_hooks_dir → None`: not a git repo, or `git` off `PATH`), `enable`
writes *nothing* — not even the marker — and reports `git_hooks_resolved =
False`; both the CLI and MCP surfaces then emit the one shared
`HOOKS_DIR_UNRESOLVED_NOTICE` (the same notice `biff install` uses) and do not
claim success. `git_hooks_resolved` on `EnablementChange` disambiguates an empty
`git_hooks_changed` — "already current" vs "deployed nothing." (2) The helpers
now distinguish a real failure from a no-op: `deploy_ci_workflow` **raises** on
an unusable root and returns `False` only for the "already current" no-op, so
the fail-safe ordering holds on the boolean paths too, not just on exceptions.

**Claude Code hooks need no `enable` action.** The session/tool hooks
(`SessionStart`, `PreToolUse`, `PostToolUse`, …) are registered **globally** by
the marketplace plugin (`hooks/hooks.json`, `${CLAUDE_PLUGIN_ROOT}`), active in
every session across all repos once the plugin is installed, and each shell hook
gates at runtime on the committed marker. Writing the marker (which `enable`
does) is therefore sufficient to activate them; `enable` never edits
`.claude/settings.json`.

Revised rules 2 and 6:

- **Rule 2 (revised again).** Every enablement front-end uses `enable | disable`
  and routes through one `RepoEnablement` definition. `enable` writes the two
  **committed** artifacts (marker + CI workflow) **and** deploys this clone's
  local `.git/hooks/` dispatchers; `disable` removes exactly those three. The
  marker is written last (fail-safe). Both invoke git read-only (`rev-parse`)
  to resolve the hooks dir but never create commits — the user commits the
  tracked files via a PR; the hooks are per-clone and never committed.
- **Rule 6 (revised).** `biff install` remains the superset entry point (plugin +
  CLI + hooks) and deploys the same per-clone git hooks via the same code path;
  `biff uninstall` removes them. The Amendment 1 "run `biff install`" hint from
  `enable` is dropped — `enable` now deploys the hooks itself.

---

## DES-053: CLI Rejects a Bot's GitHub Login — Amendment to Agent-First Identity Resolution

> **Authorship identity: see DES-094 (2026-11-26).** This ADR remains the authority for display
> names. Keys and owner attestation decide authorship. See `docs/design/trust-model.md`.

**Date:** 2026-08-08
**Status:** SETTLED
**Bead:** biff-if2
**Related:** DES-040 (agent-first identity resolution — the chain this
amends), DES-009 (identity — GitHub login)

### Context

DES-040 split identity resolution into two chains: `load_mcp_config` uses
the agent-first chain, `load_cli_config` uses the human-identity chain
(`user_override` → `get_github_identity()` → `get_os_user()`). The CLI
chain assumed `gh api user` always resolves a human, because a human runs
the CLI from their own terminal.

That assumption breaks for a specific, common case at Punt Labs: a
durable Claude Agento shell sources a bot's `GH_TOKEN` into its
environment for the entire session (org `CLAUDE.md`, `~/.punt-labs/
git-identity.env`). If a human then runs `biff` from inside that same
shell — or a shell that inherited its environment — `gh api user`
resolves to the bot's login (`claude-puntlabs`), not the human's. Nothing
in the DES-040 chain treated this as a distinct case: the bot's GitHub
identity would be silently adopted as the human's biff identity, so
`biff write` and `biff talk` would attribute the human's messages to the
bot.

### Decision

`_resolve_human_identity` cross-checks the login `get_github_identity()`
resolves against the repo's own agent-identity registry
(`.punt-labs/ethos/identities/*.yaml`) before trusting it. A login that
matches any `kind: agent` entry's `github` field is rejected exactly as
if `get_github_identity()` had returned `None`, and resolution falls
through to `get_os_user()`.

**Scope is deliberately repo-local, matching `resolve_agent_identity_from_disk`.**
The scan reads only `{repo_root}/.punt-labs/ethos/identities/`, the same
directory `resolve_agent_identity_from_disk` (DES-040) already reads for
agent-first MCP resolution. There is no query against a global identity
registry, no network call, and no dependency on `ethos.yaml` naming a
specific agent — the scan collects every `kind: agent` entry's `github`
field it can find in the repo's own registry, independent of which agent
(if any) is configured to run there. This keeps the check inert in repos
with no ethos integration at all (empty scan, nothing rejected — see the
amendment below for the one case where an empty scan is *not* inert) and
keeps its failure domain identical to the resolver it protects: same
directory, same trust boundary, same repo-local scope.

**An incomplete scan is treated the same as a confirmed match.** The scan
returns not just the set of known bot logins but whether the scan itself
was complete (every identity file was readable and parseable, and every
`kind: agent` entry's `github` field, when present, was well-formed). If
any file was unreadable, corrupted, or had a malformed `github` field,
the scan is incomplete — and `_resolve_human_identity` refuses to trust
the resolved GitHub login rather than treating "not found in an
incomplete scan" as "confirmed not a bot." Reviewed and live-reproduced
during the fix: a corrupted or permission-denied identity file for the
bot's own registration would otherwise silently zero out the known-bot
set and let the exact leak this decision closes reopen through a
different door. See `_AgentLoginScan` and `_list_identity_yaml_files` in
`src/biff/config.py`.

A `github` field that is simply **absent** from a `kind: agent` entry is
not treated as incomplete — most agent identities are not registered bot
accounts and have no reason to carry that field. Only a field that is
*present but broken* (null, wrong type, empty string) counts against
completeness, since that is evidence of a specific, nameable
registration gone wrong rather than an ordinary unpopulated field.

### Amendment — an uninitialized ethos submodule is unverifiable, not empty

Two independent reviews of this decision converged on the same gap: an
absent `.punt-labs/ethos/identities/` directory was unconditionally
treated as "confirmed no bots" (`complete=True`). That is correct when a
repo has no ethos integration at all, but wrong when the ethos submodule
*is* declared (`.gitmodules` names `.punt-labs/ethos`) and simply was
never checked out — `git clone` without `--recurse-submodules`, or
`git worktree add`, which never initializes submodules, are both
ordinary and common (the org `CLAUDE.md` documents the first as a
routine mistake). Both cases leave the identities directory equally
absent; a missing directory alone cannot distinguish "genuinely no
ethos" from "unverifiable — the registry that would prove or disprove a
bot login exists but isn't populated." Live-reproduced in the repo's own
`.tmp/wt-review-if2` worktree during review: `.gitmodules` declared the
submodule, but it had never been initialized there, so the identities
directory was absent and the original code trusted the empty scan.

`_known_agent_github_logins` now consults `.gitmodules` — via
`_ethos_submodule_declared` — whenever the identities directory is
absent or empty. `.gitmodules` is an ordinary git-tracked file present
in every checkout and worktree regardless of submodule-init state, so it
carries no ambiguity about init state the way directory presence does.
If `.gitmodules` declares a submodule at `.punt-labs/ethos` and the
identities directory has no files, the scan reports `complete=False` —
the same fail-closed path an unreadable identity file already takes —
with a warning naming the specific remediation (`git submodule update
--init`). If `.gitmodules` has no such entry, the directory's absence is
trusted as before: `complete=True`, no warning, inert.

### Amendment — `_ethos_submodule_declared` inherited the same fail-open bug it was written to close

Two further independent reviews converged on the same gap, one function
after the amendment above landed: `_ethos_submodule_declared`'s own
`.gitmodules` read used a bare `except OSError: return False`, folding a
confirmed-absent `.gitmodules` together with one that exists but is
unreadable (permission denied, I/O error) into the same `False` — exactly
the collapse this whole decision exists to close, reopened one function
later with zero log line. `UnicodeDecodeError` (raised by
`Path.read_text(encoding="utf-8")` on invalid UTF-8) is not an `OSError`
subclass, so it wasn't caught at all: a corrupted `.gitmodules` would
propagate uncaught through `_known_agent_github_logins` and crash the CLI.

Rather than patch this instance in isolation — the same mistake had
already been made once and fixed correctly once, in `_read_identity_yaml`
— the fix extracts `_read_text_or_fail_closed`, a shared helper returning
the file's text, `None` for a confirmed-absent file
(`FileNotFoundError`), or an `_Unreadable` sentinel (carrying the
triggering `OSError`/`UnicodeDecodeError`) for any other read failure.
Both `_read_identity_yaml` and `_ethos_submodule_declared` route through
it, so a third call site inherits the fail-closed distinction by
construction instead of being free to reimplement it, correctly or not.

`_ethos_submodule_declared`'s return type changes from `bool` to a
three-state `_SubmoduleDeclaration` enum (`ABSENT` / `DECLARED` /
`UNVERIFIABLE`) so `_known_agent_github_logins` can keep distinguishing
"confirmed not declared" (safe, inert) from "declared or unverifiable"
(fail closed, for two distinct reasons that each get their own warning)
through the refactor.

The same review pass also fixed a latent false negative: the declaration
regex's trailing `[ \t]*$` did not match a `.gitmodules` checked out with
CRLF line endings (the `\r` immediately before `\n` isn't consumed by
`[ \t]`). The pattern now ends `[ \t]*\r?$`.

### Rejected alternative — check a global/org-wide bot registry

Considered cross-checking resolved logins against an org-wide list of
known bot accounts (e.g. a Punt Labs-maintained registry independent of
any one repo). Rejected: it would add a network dependency (or a second
on-disk source of truth) to a resolution chain that DES-040 specifically
moved off of subprocess/network calls to eliminate a startup race. The
repo-local `.punt-labs/ethos/identities/` registry is already the
authoritative source for exactly this data in the context that matters —
the repo the CLI is running in — and keeps the two identity resolvers
(agent-first for MCP, human-first for CLI) reading from the same file
tree with no new dependency.

### Full detail

See `_resolve_human_identity`, `_known_agent_github_logins`,
`_ethos_submodule_declared`, `_SubmoduleDeclaration`,
`_read_text_or_fail_closed`, `_Unreadable`, `_AgentLoginScan`,
`_list_identity_yaml_files`, and `_scan_agent_logins` in
`src/biff/config.py`, and their tests in `tests/test_config.py`
(`TestReadIdentityYaml`, `TestEthosSubmoduleDeclared`,
`TestKnownAgentGithubLogins`, and the `test_rejects_bot_github_login_*` /
`test_corrupted_bot_identity_file_*` / `test_uninitialized_ethos_submodule_*`
cases in `TestLoadCliConfig`).

---

## DES-054: Plan-Gate Marker Scoped by (Repo-Common-Root, Identity)

**Date:** 2026-08-09
**Status:** Settled
**Beads:** biff-ar1, biff-om9
**Related:** DES-051 (the gate this marker feeds — "must actually drive
plan-setting," unchanged by this decision), DES-017 (hint-file
architecture), biff-7ak (`SessionHint` / `session_id.py`, reused
read-only here)

### Problem

biff-ar1 and biff-om9 were one design gap wearing two symptoms: the
`plan-active` marker the `PreToolUse` gate reads (`hook.py`) was keyed by
worktree root alone (`markers.py`), with no session dimension.

- **ar1** — the hook's root resolution and the MCP/CLI writer's root
  resolution could disagree (main vs. linked worktree, or an outer
  session's cwd vs. a dispatched subagent's own cwd), so the gate read
  the wrong file and denied an edit whose plan really was set. A fifth
  documented occurrence (biff-if2) traced this to a second, distinct
  cause: the hook never received or used the `cwd` Claude Code already
  delivers on every hook payload — it resolved git state against
  whatever ambient OS cwd the hook subprocess happened to start with,
  which for a dispatched subagent does not always match the subagent's
  own assigned directory even when its own shell commands do.
- **om9** — two concurrent sessions in one repo shared one marker file;
  either session's `SessionStart` cleared it out from under the other,
  so a gate that was satisfied a moment ago denied mid-task with no
  warning.
- **PL-PA-3 (a named parity gap, biff-ar1's third occurrence)** —
  `commands/plan.py`'s `plan()` (what `biff plan` calls) never wrote the
  marker at all; only the MCP `plan` tool did. A CLI-only session (every
  ethos-mission worker in this org — no MCP tools) running `biff plan`
  saw a success message while the gate kept denying every subsequent
  edit.

A companion design (`.tmp/plan-gate-design/biff-ar1-om9-design.md`,
mission m-2026-08-09-018) resolved two design options — fix the marker's
scoping (Option A) vs. narrow the gate to exempt worktrees/subagents
(Option B) — and one empirical open question about how ethos-mission
workers are actually dispatched. Both were ratified by the operator
before implementation (m-2026-08-09-021): **Option A**, broad scope (the
shared root-resolution primitive changes for every consumer, not just
the plan gate), and in-process `AgentTool` dispatch confirmed (a
dispatched worker shares its leader's OS `claude` PID), making
`SubagentStart` hook registration required, not a hedge.

### Decision

**Root: `git rev-parse --git-common-dir`'s parent, not `--show-toplevel`.**
`_stdlib.get_repo_common_root()` replaces `hook.py`'s old
`_get_worktree_root()` (`git rev-parse --show-toplevel`). Empirically
verified (design §2a, and `tests/test_stdlib.py`): the parent of
`--git-common-dir`'s output is the same absolute path from a repo's main
checkout and every linked worktree, where `--show-toplevel` reports each
worktree's own nearest root and isolates them. `hints.py`'s own
`repo_common_root(data)` wrapper additionally threads the hook's
delivered `data["cwd"]` through to the subprocess call instead of
trusting the ambient process cwd — the second, independent half of the
ar1/biff-if2 fix; git-flag-switching alone does not close the
manifestation where the hook process's ambient cwd never reflects the
invoking subagent's directory at all.

**Broad scope, per the operator's ratification**: `hints._hint_dir()` (backing
both plan and wall *hints* — the git-hook-driven `/plan`/`/wall`
suggestion text, distinct from the plan/wall *markers*) and
`collisions.detect_collisions()` now resolve "worktree" as repo-common-root too — a
repo's linked worktrees are one coordination unit, not isolated islands.

**Identity: `agent_id` preferred over `session_id`.**
`hook.py`'s `_resolve_identity(data)` reads `data.get("agent_id")` first,
falling back to `data.get("session_id")`, then `None`. This distinguishes
a dispatched in-process subagent's own tool calls (Claude Code delivers
the subagent's own `agent_id` on payloads it can see) from its leader's
— both share one OS `claude` process and therefore one `SessionHint`
file, so without this preference a subagent's own edits would be gated
against its leader's plan, not its own.

**Marker file layout: `plan/{identity_or_"shared"}`.** `markers.py`'s
`hint_dir()` stays a per-repo directory (unchanged — also backs wall
markers, which are deliberately shared across every session in a repo).
Only the plan marker's layout inside that directory changes:
`write_plan_marker`/`clear_plan_marker`/`has_plan_marker`/
`read_plan_marker` all take an `identity: str | None` parameter now.
`clear_plan_marker` in `SessionStart` (`handle_session_start`) removes
only the starting session's own file — the direct, one-line fix for
om9's core mechanism. An identity read from an untrusted hook payload is
sanitized (`markers._identity_component`) before it can reach a
filesystem path: anything outside a safe charset (or absent) degrades to
the shared bucket rather than being used as a path component, closing a
path-traversal class of bug the design didn't need to introduce.

**PL-PA-3 closed**: `commands/plan.py` gained `sync_plan_marker(message)`
— resolves root via `get_repo_common_root()` and identity via
`SessionHint.resolve_routing_id()` fresh on every call (never cached at
process startup, so a long-running MCP server and a one-shot CLI
invocation always agree with the hook's own resolution), then
writes/clears the marker. Both `commands.plan.plan()` (the CLI's
orchestration function) and `server/tools/plan.py`'s MCP `plan` tool
call this same function — the MCP tool's own session-state management
(`get_or_create_session`/`update_current_session`/
`refresh_read_messages`, and the "auto can't overwrite manual" special
case) is unchanged; only its marker-writing half was extracted and
shared. A CLI-only session running `biff plan` now satisfies the gate
for its own subsequent edits.

### Why session_id.py needed no state-machine change

`SessionHint.resolve_routing_id()` is reused read-only, exactly as
`server/app.py` already used it for tty routing (biff-7ak) — no change
to its recycle-guard or resolution logic. No second write path was added:
a subagent's own identity is discovered from the hook payload directly
(see the "Amendment: two-key fallback" below), which makes an on-disk
per-agent hint unnecessary.

### Broad-scope closure: `state.repo_common_root` on the server side

The initial fix ran out of file-scope before it could reach the two
server-side consumers that also resolved root the old way
(`server/tools/wall.py`'s `_update_wall_marker`, `server/app.py`'s
`_write_marker`/`write_active_session` third line). A follow-up round
carried the operator's ratified broad-scope decision through to those
consumers by adding `repo_common_root: Path` to `_BaseConfig`,
`ResolvedConfig`, and `ServerState` (populated in `_load_base_config`
via `get_repo_common_root(str(repo_root))`, with a `repo_root` fallback
on a git failure) and switching those two call sites to
`state.repo_common_root`. `state.repo_root` deliberately stays as the
nearest-worktree toplevel because the three other consumers
(`server/tools/biff_toggle.py`, `biff_relay.py`, `poll_config.py`) write
committed per-worktree files (`.punt-labs/biff/enabled`,
`config.yaml`/`config.local.yaml`) — for those, collapsing to the
common root would write outside the user's current checkout, the
opposite of the intended UX. A `/wall` posted from a linked worktree is
now written under the same hash a hook read in *any* linked worktree
of the same repo will look up, and two sessions in *different* linked
worktrees are detected as colliding rather than silently coexisting.

### RISK-2 (CLOSED): in-process subagent's own CLI writes and PreToolUse gate

A subagent's `Bash`-invoked `biff plan` still has no channel to learn
its own `agent_id`, so it writes the marker under the leader's
`session_id` — that half of the constraint is unchanged and Claude-Code
side, outside biff's control. What DES-054's original write closed by
scoping the marker file, this amendment closes on the *read* side.

#### Amendment: two-key fallback closes RISK-2

The gate's read path (`hook.handle_pre_tool_use`) now walks a
preference ladder of *this caller's own* identities — `agent_id` first,
`session_id` second, `None` (shared bucket) third — and allows if any
one has a marker. The write path is unchanged: `SessionStart`'s
`clear_plan_marker` still targets a single identity, and every write
(`sync_plan_marker`, MCP `plan`) still writes to one identity's file,
so om9's core invariant (a sibling `SessionStart` cannot wipe another
identity's marker) is untouched. Only the READ side falls back.

The preference order is deliberate:

- `agent_id` first — the caller's own most-specific identity; when the
  subagent has itself called `/plan` via an MCP-visible path or the
  future case where Claude Code exposes a channel for `Bash` to learn
  the agent id, this is the marker the subagent actually wrote.
- `session_id` second — the leader's shared identity; the RISK-2 case
  where the subagent's `Bash`-invoked `biff plan` wrote there because
  no other channel exists. Reading this satisfies the subagent's own
  gate without ever pointing at any *other* session's marker.
- `None` (shared bucket) third — the headless/CI/SDK path already
  falls through here at write time; keeping the read consistent means
  a plan set in that mode still satisfies subsequent gate reads.

Never any-identity-in-worktree. A sibling session's marker never
satisfies this caller's gate: the ladder only reads keys the caller
itself would have written to. RISK-2's remaining "the subagent can't
learn its own agent_id" gap is closed at biff's boundary because the
gate does not require the subagent to know its own agent_id in order to
unblock — the leader's session marker (which the subagent's `Bash` CAN
write to) is enough. `tests/test_hook.py::test_session_id_fallback_
allows_when_agent_id_has_no_marker` locks this in; `test_other_identity_
plan_does_not_satisfy_own_gate` locks in the negative — a sibling's
plan does not satisfy me.

#### Amendment: SubagentStart / per-agent hint persistence removed

The original DES-054 registered a `SubagentStart` hook
(`hooks/subagent-start.sh` → `hook._capture_subagent_hint` →
`SessionHint.capture_for_agent` + `write_agent_hint` →
`sessions/{claude_pid}/{agent_id}.json`) on the reasoning that a
subagent needed a distinguishable, persisted identity. The two-key
fallback above obsoletes that: the read path takes `agent_id` from the
hook payload directly (`_resolve_identity(data)`); no on-disk read ever
consults an agent hint file. The persisted hint was dead code — written
on every subagent start, never read by anything — carrying its own
attack surface (the `agent_id` path-traversal class that commit 0b0f809
had to close, now impossible because the code no longer composes an
`agent_id` into a filesystem path at all).

Removed accordingly: `hooks/subagent-start.sh`; the `SubagentStart`
entry in `hooks/hooks.json`; `hook.cc_subagent_start`,
`hook._capture_subagent_hint`; `session_id.SessionHint.
capture_for_agent`, `SessionHint.write_agent_hint`,
`session_id.is_safe_agent_id`, `session_id._agent_hint_path`,
`session_id._require_agent_hint_contained`, and the
`_SAFE_AGENT_ID_RE` constant they depended on. Their tests
(`tests/test_hook.py::TestCaptureSubagentHint*`,
`tests/test_session_id.py::TestAgentHintPathSafety`, `TestAgentHint`,
and the `test_subagent_start_*` cases in
`tests/test_hooks_registration.py`) come out with them — a test for
absent code is dead too.

The `StartSubagent` schema in `docs/specs/claude-code-biff.tex` STAYS. It is
the formal model of what Claude Code does when a subagent boots — an
abstract "a new agent identity enters `planSet` with no plan of its
own" — and remains correct. That identity is created *lazily* the first
time the subagent writes a marker, not eagerly via a persistence step;
the model's `planSet` was never identified with an on-disk file.

If Claude Code ever exposes `agent_id` into a subagent's `Bash` tool
environment (e.g. via env-var), revisit this decision: at that point a
subagent could write its OWN marker directly and neither the fallback
nor the per-agent hint would be needed to close RISK-2.

#### Amendment: root-resolution failure — fail-open with observability

`_stdlib.get_repo_common_root()` returns `""` (the "shared/default"
hash bucket) on any git failure: `FileNotFoundError` (git not on PATH),
`subprocess.TimeoutExpired` (5s cap), `OSError` (I/O), or a non-zero
git exit. Downstream, `markers.hint_dir("")` composes `hints/default/`
— a single per-user bucket that unifies every repo's markers under one
hash if git ever fails.

Choice: **fail-open with observability**, not fail-loud. A hook
subprocess raising here would break the invoking tool call
(`PreToolUse` `deny`, `PostToolUse` no-op silent nudge), and git
transiently failing (a slow disk, a permission blip, a git upgrade
mid-session) would take biff down with it — worse than a shared bucket
for the failure window. But silence is the wrong other end of that
tradeoff: the shared bucket cross-contaminates markers across repos
for as long as the failure lasts, which is exactly the "silent failure
we already got bitten by" class this branch's whole history has been
about. So both sites now log:

- `_stdlib.get_repo_common_root()` logs at `logger.debug` when git is
  not installed (the common non-broken case on a fresh machine —
  noise if elevated) and at `logger.warning` for every other failure
  (`TimeoutExpired`, non-zero git exit with `stderr` included, other
  `OSError`).
- `markers.hint_dir("")` logs at `logger.warning` when it composes
  the shared default bucket, naming the cross-contamination
  consequence so an operator reading logs can trace a misrouted plan
  or wall back to a root-resolution outage rather than believing it a
  marker-file bug.

Recovery path is a normal biff invocation: once git resolves cleanly
again, every subsequent hook and MCP call goes back to the correct
per-repo hash. No sticky failure state, no manual cleanup.

### RISK-3: on-disk plan-marker format change (breaking, self-healing)

`plan/{identity}` replaces the single flat `plan-active` file. A stale
`plan-active` file left by a pre-upgrade biff session is simply not read
by the new code — DES-051's graceful-allow/fail-closed paths make a
resulting spurious deny recoverable (re-run `/plan`), not silent or
destructive. No migration code was written; none is needed.

### Full detail

See `_stdlib.get_repo_common_root`, `hints.py`'s `repo_common_root`,
`_resolve_identity`, `_capture_subagent_hint`, `cc_subagent_start`, and
the updated `collisions.detect_collisions`/`handle_session_start`/
`handle_pre_compact`/`handle_pre_tool_use`; `markers.py`'s
`_identity_component`/`_plan_marker_path` and the four plan-marker
functions' new `identity` parameter; `session_id.py`'s
`SessionHint.capture_for_agent`/`write_agent_hint`/`_write_to`/
`_agent_hint_path`; `commands/plan.py`'s `sync_plan_marker`; and their
tests in `tests/test_stdlib.py`, `tests/test_markers.py`,
`tests/test_hook.py`, `tests/test_session_id.py`,
`tests/test_hooks_registration.py`, and `tests/test_plan_gate_scoping.py`
(the four documented-occurrence regressions, each reproduced against a
real git repo rather than a git mock).

### Amendment 2026-12-10: identified plan markers are repo-independent (PL-2118)

**What changed.** An identified session's plan marker moved from
`hints/{sha256(root)[:16]}/plan/{identity}` to `plans/{identity}` under
`biff_data_dir()`. Session and agent ids are UUIDs, unique across repos, so a
repo dimension adds nothing to them. Only the identity-less shared bucket
(headless/CI/SDK callers, which pass no identity) keeps the repo-scoped path
`hint_dir(root)/plan/shared`, because two repos' unscoped plans must stay
apart. An identity outside the safe charset is not "no identity": it owns no
marker, so a read finds nothing, a clear removes nothing, a write raises
`ValueError`, and the gate denies it; it never falls into the shared
bucket, where it could read or delete a headless plan. The four public
functions in `markers.py` keep their signatures; `_identity_component` is
gone and `_plan_marker_path` makes the choice, so every writer and reader gets
the same key. The identity ladder
(`agent_id`, then `session_id`) and the guarantee above are unchanged: a
sibling session's marker never satisfies this caller's gate.

**Why.** The decision above fixed the *reader*: the hook resolves the repo
from the payload `cwd`. The *writer*, the MCP `plan` tool, still resolved it
from the MCP server's own working directory, which is the folder the Claude
Code session started in, and the server cannot know which repo its caller
will edit. A session started in `punt-labs` and editing in its child repo
`anthropic-sdk-pharo` wrote its marker under hash `8508096f69f3b0b8` while
the gate read `fad26cd3c4fcff74`. Every Edit and Write was denied with
"Blocked: editing files requires a plan" however often `/plan` ran
(observed on disk 2026-12-10). Keying on the one thing both sides know, the
session identity, removes the disagreement instead of narrowing it.

**Consequences.**

- *Root resolution.* Because an identified marker no longer depends on the
  repo, the gate's allow-on-unresolved-root exit applies only to an
  identity-less caller. An identified caller whose root is unresolved is
  checked against its own marker and denied when it has none. `PreCompact`
  likewise reads an identified plan whatever the root.
- *Upgrade window.* A `biff mcp` server started before the upgrade keeps
  writing the old `hints/{hash}/plan/{identity}` file. The gate does not read
  it, but when it denies and that file exists for the caller's identity, it
  logs a WARNING naming the file and says an older biff MCP server wrote the
  plan. After upgrading, reconnect the biff MCP server (`/mcp`) or restart
  Claude Code sessions.
- *Write failure.* The marker is written to a temp file and renamed into
  place. A failed write raises `OSError` naming the path and saying
  the edit gate will deny until it can be written; the MCP tool turns it into
  a `ToolError` and the CLI prints it and exits 1, after biffd has already
  published the plan.
- *Cleanup.* Identity-keyed files have no repo directory to be cleared with.
  `SessionStart` removes the session's own marker; `SessionEnd` removes it only
  once biffd accepts the end as the current run's, because a late exit of a
  replaced run must not erase the plan a resumed run of the same session id has
  set. A refused, unconfirmed or unreachable end leaves it to the sweep. The
  gate renews the marker's modification time on every allowed edit, and
  biffd's session sweep deletes `plans/` files unrenewed for the session
  retention (3 days), which covers sessions that died without a `SessionEnd`.

**Rejected.**

- *Pass the caller's cwd through the MCP call.* The MCP tool-call protocol
  carries no caller cwd, so the server has nothing to receive.
- *Read both the old and the new path.* A fallback read keeps the defective
  key alive and is a backwards-compatibility shim. SessionStart already
  clears the starting session's marker, so stale files at the old path are
  never read and need no migration.

**Test.** `tests/test_plan_gate_scoping.py::TestSessionStartedInParentEditsInChildRepo`
writes the marker with the process cwd in repo A and gates an edit whose
payload `cwd` is repo B; it failed on main and passes now. A different
session id in repo B is still denied.

---

## DES-056: Liveness and Activity Are Two Clocks — `last_active` vs `last_tool_at`

**Date:** 2026-08-14
**Status:** Settled
**Beads:** biff-liu, biff-teh, biff-r91, biff-hvi
**Related:** biff-mue (the liveness filter this decision deliberately
leaves untouched), biff-b3e (the still-open question of whether dead
sessions should be shown as stale rather than hidden), DES-011a
(process-tree walk, the mechanism behind the orphan class below)

### Problem

`UserSession.last_active` was answering two questions that have
different answers, and one of them was wrong.

`is_live()` asks *is this process alive?* The heartbeat answers it
correctly by rewriting `last_active` to `now()` on every tick.

The `IDLE` column in `/who` and the `idle H:MM` field in `/finger` ask
*is anyone actually doing anything?* They read the same field — so the
heartbeat destroyed the answer. Worse, both surfaces render only
sessions that heartbeated within `PRESENCE_LIVENESS_SECONDS` (120s), so
every visible row had a `last_active` under two minutes old **by
construction**. The column could not render anything but `0m` or `1m`.
Observed 2026-08-14: all sixteen rows read `0m` simultaneously — not
sixteen coincidences, a field structurally incapable of varying.

The operator cost was not cosmetic. A Claude session orphaned on Aug 13
displayed `idle 0:00` beside a live-looking plan and was read as an
active agent; its plan was five weeks stale. A `biff mcp` server
orphaned on Jul 17 ran for five weeks unnoticed. Nothing on any presence
surface distinguished either from a session being typed in that second.

Two adjacent defects surfaced from the same investigation and are fixed
in the same change, because each one independently defeats the others:

- **biff-teh** — `_active_lifespan`'s `_signal_handler` wrote its
  sentinel and *returned*. `signal.signal()` replaces the platform's
  default terminate disposition, so `kill <pid>` did nothing but touch a
  file. That is where the orphans came from.
- **biff-r91** — the entire tier-3 subprocess suite had been erroring on
  collection ("No such option: `--transport`") since the `serve`/`mcp`
  CLI split. Tier 3 is deselected by default and CI runs tiers 1–2, so
  nothing reported it.

### Decision

**Add a second clock; do not repurpose the first.**
`UserSession.last_tool_at` is written only on real tool invocations, via
`update_current_session()` at the top of every `track_activity`-decorated
handler and via the shared CLI writer in `commands/_session.py`.
`last_active`, `is_live`, `PRESENCE_LIVENESS_SECONDS` and
`live_sessions` are unchanged — which sessions appear and which are
hidden is exactly as before. `IDLE`/`idle` and the `/who` and
`/finger` sort orders read `last_tool_at`.

**Rejected: renaming `last_active` to `last_heartbeat` and reusing the
good name for activity.** It reads better and it is the wrong call. The
KV record is a wire format shared across a mixed-version fleet — this
org runs PyPI installs and local builds side by side. An older server
writing heartbeat semantics into a field a newer server reads as
activity produces a silently wrong idle time, which is precisely the bug
class being fixed here. Additive only. The new name was also chosen to
be unmistakable beside `last_active` in a diff: `last_activity` would
have been a maintenance trap.

**Never `Optional`.** `last_tool_at` is initialised at session
registration, so a session nobody has touched reports time since it
started — the correct answer, not a null. Records written by
pre-DES-056 servers lack the key entirely; a `model_validator(mode=
"before")` backfills from that record's own `last_active` rather than
from `now()`, which is the closest available approximation and avoids an
epoch-era idle appearing in the table.

**Termination re-delivers the signal rather than raising `SystemExit`.**
`sys.exit()` was implemented first and rejected on evidence. `SystemExit`
*does* unwind cleanly out of the blocking selector call — verified with a
stack dump taken from inside the handler. The hang is one layer further
down: `mcp.server.stdio.stdio_server()` reads stdin on a **non-daemon**
AnyIO worker thread, blocked in a real `read()` on a stdin that will
never see EOF — exactly the state of every real orphan, parent gone and
pipe never closed. CPython's interpreter shutdown joins every non-daemon
thread before exiting, so a clean `SystemExit` still hangs forever on
that join, silently, with no error and no traceback. `signal.signal(
signum, SIG_DFL)` followed by `os.kill(os.getpid(), signum)` terminates
at the kernel level, never enters that path, and yields the standard
128+signum status. The sentinel and best-effort cleanup have already run
and are on disk by that point.

### Why the writer audit was the work

The bug is one writer refreshing a field it should not, so an incomplete
audit relocates it rather than fixing it. Every path that touches either
timestamp was enumerated and its behaviour stated: the two `heartbeat()`
implementations (`last_active` only — `model_copy` never names the new
field), `heartbeat()`'s no-session fallback, `update_current_session()`
(the single activity writer), `get_or_create_session()`'s auto-create
branch, `register_session()` and the companion path, and
`cli_session`'s registration and heartbeat loop.

The first pass drew that boundary around the model and display layers
and **missed the CLI command surface** — a leader scoping error, not a
worker one. `commands/plan.py`, `tty.py` and `mesg.py` each called
`update_session()` with a `model_copy` that never named `last_tool_at`,
so a long-lived interactive REPL would have shown a *monotonically
growing* idle time while in active use. That would have replaced one
wrong number with another. Those three writers now share a single
construction path in `commands/_session.py`, which is also where
biff-hvi is fixed: the same three fallbacks were dropping `repo`
(leaving `/who`'s repo column and `/finger`'s `Dir` line free to
disagree — observed live, one session reporting `punt-labs/lux` and
`.../vox` simultaneously) and hardcoding `tty_name="cli"`, discarding
the claimed `ttyN` and making the session unaddressable by `/write`. One
helper, one place where a CLI session record is built, all fields
populated consistently. The triplicated construction is why this rotted
in the first place.

### Known limitation: a mixed-version fleet reports mixed truth

The backfill makes an old record *readable*; it cannot make it *correct*.
A session served by a server predating this change writes no
`last_tool_at` at all, and its `last_active` is refreshed by that
server's own heartbeat on every tick. Reading such a record therefore
backfills a timestamp that is always fresh, and the idle column shows
`0m` for it — the original bug, persisting for exactly as long as that
old server keeps running.

This is not a defect in the backfill; there is no better source. It does
mean the fix lands per-process rather than per-fleet: until every
running server is upgraded, `/who` shows correct idle for upgraded
sessions and the old always-zero for the rest, with nothing on the
surface distinguishing the two. Worth knowing when reading a mixed
fleet during a rollout, and worth remembering before concluding from a
single `0m` row that the fix did not work.

### Consequence for biff-b3e

biff-b3e was filed on the reasoning that hiding dead sessions costs the
operator the cue that something died — trading a visible anomaly
(`idle 5h`) for an invisible one. That premise shifts here. A *live but
untouched* session now reports its own real idle time, which is most of
the signal that bead wanted. What remains genuinely uncovered is the
*dead* case, still hidden outright by the 120s filter — which is what
let a five-week orphan sit unnoticed.

### Full detail

See `models.py`'s `last_tool_at` field and its before-validator;
`server/tools/_activity.py` and `_session.py`'s
`update_current_session`; `commands/_session.py`; the `who`/`finger`
row builders and sorts in `formatting.py`, `server/tools/who.py` and
`commands/who.py`; `server/app.py`'s `_signal_handler`; and their tests
in `tests/test_server/test_activity_timestamp.py`,
`tests/test_commands/test_activity_timestamp.py`,
`tests/test_integration/test_who_ordering.py`,
`tests/test_subprocess/test_signal_handling.py` (real subprocesses
receiving real signals — an in-process handler call cannot observe a
process staying alive), and the revived tier-3 suite.

---

## DES-055: The Shippable Plugin Surface Lives in `plugin/` — `git-subdir` Marketplace Source

**Date**: 2026-08-19
**Status**: Implemented

### Problem

`claude plugin install biff@punt-labs` clones this whole repository onto
every user's machine. The marketplace entry used the `url` source, which
is a full (shallow) git clone: `src/`, `tests/`, `docs/`, `research/`,
`spikes/`, `.github/`, `.beads/`, the 300 KB `DESIGN.md`, and this repo's
own `.punt-labs/` and `.claude/` working state all landed on disk to
deliver four directories of markdown, JSON, and shell.

That is not only waste. It is the same class of problem as the ethos
submodule (DES-052's neighbour, the `.punt-labs/ethos` gitlink removal):
everything tracked here ships to every consumer, so the repo layout is a
distribution decision, not an internal preference.

### Decision

The shippable surface moves into a single directory, `plugin/`:

```text
plugin/
├── .claude-plugin/
│   ├── plugin.json          manifest — mcpServers.tty runs `biff mcp`
│   └── agents/              plugin-shipped agent definitions
├── commands/                slash commands (name.md + name-dev.md)
└── hooks/                   hook dispatchers + hooks.json
```

The marketplace entry then uses Claude Code's `git-subdir` source
(`"source": "git-subdir"`, `"path": "plugin"`), which is a blobless
partial clone plus `git sparse-checkout set --cone plugin`. Whole
directories outside `plugin/` are never fetched.

Nothing in the surface reaches outside itself at runtime, which is what
makes the split safe: `hooks.json` addresses every script as
`${CLAUDE_PLUGIN_ROOT}/hooks/<name>.sh` and the whole `hooks/` directory
moved together, so those paths are unchanged; the MCP server is the
`biff` binary on `PATH` from PyPI, not code in the plugin; and each hook
script depends only on `$HOME`, the `biff-hook` binary, and the
consumer's own `$REPO_ROOT/.punt-labs/biff/enabled` marker.

### Cone mode still ships the repo root

`sparse-checkout --cone` excludes directories, not files. Every file
sitting in the repo *root* — `DESIGN.md`, `CHANGELOG.md`, `prfaq.pdf`,
`prfaq.tex`, `press-release-v0.11.4.pdf`, `README.md`, `CLAUDE.md` — is
still materialized by an install. Roughly 1 MB of root documents travels
with a plugin that is itself ~150 KB. Shrinking that remainder means
moving root documents into a subdirectory; this decision does not
attempt it, and any future attempt has to weigh it against every
external link into `DESIGN.md`.

### Alternatives rejected

- **A separate published plugin repo.** Two repos to keep in sync, and
  the plugin would stop being reviewable in the same PR as the code it
  drives. The two channels already have to release together (marketplace
  config + PyPI binary); splitting the repo doubles the coordination.
- **Bundling the plugin inside the wheel.** biff did this once
  (`biff.plugins.biff` + `installer.py`, both long gone) and moved to the
  marketplace deliberately: `claude plugin update` is the users' upgrade
  path for prompts and hooks, not `uv tool upgrade`.
- **Leaving the surface at the repo root and accepting the full clone.**
  This is what was measured as the cost; see the CHANGELOG entry for the
  before/after numbers.

### Consequences for anyone working in this repo

- `${CLAUDE_PLUGIN_ROOT}` is `plugin/`. A dev install is
  `claude --plugin-dir <repo>/plugin`, not `--plugin-dir <repo>`.
- Repo-relative references to the surface had to move with it:
  `tests/test_hooks_registration.py`, `tests/test_suppress_output.py`,
  `scripts/release-plugin.sh`, and `scripts/restore-dev-plugin.sh`.
- `punt release run` and `punt repo audit` resolve `plugin.json` via
  `PLUGIN_MANIFEST_CANDIDATES` in punt-kit's `detect.py`, which includes
  `plugin/.claude-plugin/plugin.json` as of punt-kit v0.15.0 — a locally
  stale punt-kit install (pre-v0.15.0) will misdetect this repo as
  `project_type="package"` and silently skip plugin.json version bumps
  and marketplace propagation; `uv tool upgrade punt-kit` fixes it.

---

## DES-057: `/who` Footnotes Sessions That Died Without Deregistering

**Date:** 2026-08-14
**Status:** Settled
**Beads:** biff-b3e
**Related:** biff-mue (`live_sessions()`, the filter this decision
deliberately leaves untouched), DES-056 (closed the *live-but-idle*
half of biff-b3e's premise; this closes the *dead* half)

### Problem

`live_sessions()` (biff-mue) hides any KV row whose heartbeat is older
than `PRESENCE_LIVENESS_SECONDS` (120s) from `/who` and `/finger`. That
is the correct behavior for the main table — a dead session should not
render as present. But it is also the *only* filter: a row that fails
liveness simply disappears from every surface, with no distinction
between "shut down cleanly a minute ago" and "has been dead for five
weeks."

The cost was not hypothetical. The same investigation that produced
DES-056 found a `biff mcp` process orphaned since Jul 17 — five weeks —
plus a Claude session and its server orphaned from the previous day.
Nothing on `/who`, `/finger`, or anywhere else showed either, because
hiding is exactly what `live_sessions()` does, by design, for every row
past the window.

DES-056 closed half of biff-b3e's original premise: a *live but idle*
session now reports its own true idle time instead of a heartbeat-reset
`0m`, so an operator reading `/who` no longer mistakes "alive and idle"
for "just started." What DES-056 left open is the other half — the
*dead* case is still hidden outright, which is what let the five-week
orphan sit unnoticed in the first place.

### Decision

**A KV row that fails liveness but is still present is, by
construction, the orphan signature.** A session that shuts down cleanly
deletes its own KV row and writes a wtmp logout event
(`server/app.py`'s exit path). A row `get_sessions_for_repos` still
returns that nonetheless fails `is_live()` is therefore a session that
died without deregistering — killed, wedged, or a host that vanished.
`relay.dead_sessions()` computes exactly that set, and `/who` (both the
MCP tool and the CLI command) appends a trailing footnote reporting it:

```text
▶  NAME       K  REPO  IDLE  S  P  HOST
   kai:tty1      biff  3m    +  +  laptop
   2 sessions stopped responding (last seen 6m, 35d)
```

**The footnote never names a session.** Unlike `WHO_SPECS`'s `NAME`/
`HOST` columns, there is no fixed table column here for an unbounded
`user`/`tty_name`/`hostname` to widen — the footnote is a single
formatted sentence built from a count and a list of durations, both
computed server-side from timestamps, not copied from the wire. There
is therefore nothing on this render path that needs `sanitized_address`
or `clip_to_width`; `format_dead_footnote` still routes its text through
`wrap_cells` at `TABLE_WIDTH` like every other multi-line render site,
because the duration list itself has no upper bound on how many dead
sessions it can enumerate.

**A wider threshold than `PRESENCE_LIVENESS_SECONDS`, to avoid
flapping.** A session that misses exactly one heartbeat tick — a
laptop going to sleep mid-tick, a GC pause, a scheduler hiccup — already
drops out of `live_sessions()` for that one poll and self-heals on the
next tick once the heartbeat resumes. Reporting that same row as "dead"
in the footnote at the same threshold would flap it into the footnote
and back out one poll later: a false alarm for a session that was never
actually orphaned. `DEAD_REPORT_SECONDS` is set to
`3 * PRESENCE_LIVENESS_SECONDS` (360s) — wide enough to absorb several
consecutive missed ticks before a row is called dead, while still
surfacing a genuine orphan within minutes rather than the 3-day storage
TTL. The two thresholds are deliberately independent constants in
`relay.py`, not one multiplied at each call site, so the tolerance
policy is visible and changeable in one place.

**`PRESENCE_LIVENESS_SECONDS` itself is left at 120s — recommendation,
not a change.** The bead separately asked whether the 120s window (a
tight 2x margin over the 60s heartbeat interval) should widen, on the
same flapping concern: a single missed heartbeat can briefly hide a
still-alive session from the main table before the next tick heals it.
That tradeoff is real, but widening `PRESENCE_LIVENESS_SECONDS` changes
who is shown as *present* on every surface that reads it (`/who`'s main
table, `/finger`, `_close_orphaned_logins`'s wtmp reconciliation at
startup) — a strictly larger blast radius than this footnote, which is
purely additive. Recommendation: widen to 180s (3x the heartbeat
interval) if the flapping is observed in practice to be a real operator
annoyance rather than a theoretical one; until then, 120s stays as
biff-mue set it. This decision does not make that change — a widening
of `PRESENCE_LIVENESS_SECONDS` should be its own decision, logged
separately, because unlike the footnote it is not reversible-by-adding
and needs its own evidence.

### Rejected: naming the dead sessions in the footnote

The bead's own phrasing ("N stale sessions hidden") and a distinct
"stale" row status were both on the table. Naming sessions would have
required routing `user`/`tty_name` through `sanitized_address` the same
way `WHO_SPECS` does, reopening the exact fixed-column-widening and
label-injection surface `sanitized_address`/`clip_to_width` exist to
close (biff-lbj) — for a summary line whose whole value is being small
and skimmable. A count-plus-durations sentence carries the operationally
useful signal (something died; roughly how long ago) without growing
that surface, and keeps the change to the smallest addition that
restores the lost signal, per this repo's standing note that the
display pipeline is fragile and represents 12-16 hours of prior
iteration.

### Full detail

See `relay.py`'s `DEAD_REPORT_SECONDS` and `dead_sessions()`;
`formatting.py`'s `format_dead_footnote`; `server/tools/who.py` and
`commands/who.py`'s composition of table + footnote; and their tests in
`tests/test_relay.py::TestDeadSessions`,
`tests/test_formatting.py::TestFormatDeadFootnote`,
`tests/test_server/test_tools.py::TestWhoTool::test_hides_dead_sessions`,
and `tests/test_commands/test_who.py::TestWho::test_all_dead_returns_no_sessions`.

---

### Amendment (2026-11-25): the summary moves from /who to the log

The footnote grew to one age per dead row: a team with a day of restarts saw
"124 sessions stopped responding (last seen 38m, 57m, ...)" under every
`/who`, longer than the table it followed. It told the reader nothing they
could act on. `/who` (the MCP tool and `biff who`) now shows live sessions
only, and logs the same summary line to biff.log at INFO through
`dead_sessions_summary`. The output hook's footnote filter is removed with it.
Detection (`dead_sessions`, `DEAD_REPORT_SECONDS`) is unchanged.

## DES-058: `CLAUDE_PID` Env Var Corrects DES-011's Rejected Alternative

**Date:** 2026-08-22
**Status:** SUPERSEDED by DES-064, still in the code. This ADR corrected the
process-tree walk with a corroborated `CLAUDE_PID`; DES-064 removes the walk and
its env-var correction together, in favor of a harness-declared caller. The
`is_live_ancestor` corroboration and the `CLAUDE_PID` keying are removed when the
stamping hook ships (biff-ork0 / biff-khr9), not before. Kept as history.
**Related:** DES-011 (recorded the now-stale rejection), DES-050 (the
PID-walk hint-file mechanism this decision re-keys, without removing)

### Problem

A nested `claude` process sharing a topmost ancestor PID with its
parent session — spawned explicitly (`claude -p` via a Bash tool call)
or automatically (confirmed live via `pstree`: the `security-guidance`
plugin's own hook spawns a nested `claude --output-format stream-json`
subprocess for review) — has its `SessionStart` hook walk to the *same*
topmost `claude` ancestor PID as its parent (`session_key.py`'s
`topmost_claude_pid()` deliberately keeps overwriting on every ancestor
match up to root). Both sessions resolve to one PID, so the nested
session's hint write overwrites `sessions/{pid}.json`, clobbering the
parent's `SessionHint`. The parent keeps reading its own live, correct
`session_id` from every hook payload, but `SessionHint.resolve_routing_id()`
— used both by the plan-gate marker sync (`commands/plan.py`) and by the
MCP server's own startup routing-id (`__main__.py:_create_mcp_server`) —
now returns the nested session's id. The two never agree again for the
parent's remaining lifetime: every Edit/Write is permanently denied,
and the server's NATS session key is silently wrong too.

DES-011's "Alternatives Considered" table recorded: "Env var from Claude
Code | Claude Code does not expose `session_id` as an env var to MCP
server child processes." That statement was true when written and is
false as of Claude Code 2.1.234 — but the direct fix this first suggests
(read `CLAUDE_CODE_SESSION_ID` and return it) has its own defect,
below.

### Decision

`SessionHint.resolve_routing_id()` and `_resolve_claude_pid()` (the
read and write sides of the same hint-file mechanism) now prefer
`CLAUDE_PID` from `os.environ` — the owning `claude` process's own PID,
delivered directly rather than inferred by walking the process tree —
to key the hint-file lookup/write, falling back to the existing
`topmost_claude_pid()` walk only when the env var is absent (an older
Claude Code version, or a genuinely headless/CI/SDK context). The hint
file's *content* (`session_id`, the recycle guard, the validation
ladder) is unchanged — only which PID selects the file changed.

Unlike the topmost-ancestor walk, `CLAUDE_PID` is set to each spawned
process's *own* PID, distinct per nesting level: a nested `claude -p`
gets its own `CLAUDE_PID`, not its parent's. Two sessions sharing a
topmost ancestor under the old walk now key their hint files under
different PIDs — nothing to clobber, because there is no longer a
single shared file being consulted for either of them.

**Verified directly** (2026-08-22, Claude Code 2.1.234, this machine): a
Bash-tool subprocess's own `env` shows `CLAUDE_PID` matching the owning
session's PID; a running `biff mcp` server process's environment
(`ps eww <pid>`) carries the same variable, stable for the process's
whole lifetime. Also present: `CLAUDE_CODE_SESSION_ID` and
`CLAUDE_CODE_CHILD_SESSION=1` (set on nested sessions specifically — a
possible future signal, not consumed by this decision).

**Corroborated, not trusted outright.** Unlike the process-tree walk —
re-derived live from the OS on every call, so it can never keep
believing in a dead ancestor — `CLAUDE_PID` is captured once, at this
process's own spawn time, and never re-observed after that. A
long-lived server whose real ancestor later died, with that PID then
recycled by an *unrelated but legitimate* claude session, would have
its stale `CLAUDE_PID` still parse to a real, live PID whose hint file
(freshly written by the recycling session's own hook) would pass the
existing recycle guard trivially — that guard only checks "does
*someone's* start time at this PID match the hint," not "is this PID
still *my* ancestor." `session_key.py` gained `is_live_ancestor(pid)`,
re-deriving the caller's *current* live ancestry on every call (the
same `ps` parse `topmost_claude_pid()` already used) and checking
membership; `resolve_routing_id()` calls it before trusting an
env-sourced PID, falling back to the walk if corroboration fails.

**Scope, deliberately narrow.** This decision does not touch the
statusline consumer's `find_session_key()` (DES-011/DES-011a/DES-011b).
Not because a per-process env var can't help there — `CLAUDE_PID` is
identical across every subprocess of one owning `claude`, exactly the
shared property `find_session_key()` already relies on the walk for, so
the same re-keying would apply cleanly — but because that consumer has
its own accumulated complexity (DES-011b's local-plugin process-tree
divergence is still an open problem) that deserves dedicated attention
rather than a same-session scope expansion. Tracked as a follow-up
(biff-qou): `find_session_key()`'s topmost-ancestor walk still collapses
a nested claude process onto its parent for the *unread-count* file the
same way this decision fixes for the *plan-gate* file — a
lower-severity version of the same defect class, left open. The PID-walk fallback is left
fully intact for both consumers of `session_id.py` and still covers
headless/CI/SDK contexts and any Claude Code version predating the env
var.

### Rejected

**Read `CLAUDE_CODE_SESSION_ID` directly and return it as the routing
id**, the first form of this fix. Broke across `/clear` (and any other
in-place session-id change): Claude Code freezes each subprocess's copy
of that env var at spawn time, and its own conversation-reset path
updates the variable only in *its own* process — the long-lived MCP
server never sees the update. `sync_plan_marker` would then write the
plan marker under the stale pre-clear id forever, while the
`PreToolUse` gate reads the fresh post-clear `session_id` from every
hook payload — the exact permanent-denial failure mode this decision
exists to fix, reopened through a different door. `CLAUDE_PID` has no
such problem: it names the owning *process*, which `/clear` does not
change, and the hint file it selects is rewritten fresh by every
SessionStart invocation (including a `/clear`-sourced one), so reading
the file — rather than caching the raw session_id in the server's own
frozen environment — stays live for the process's whole lifetime.

**Directory-per-`(pid, session_id)` hint files**, an earlier proposal.
Same read-side gap `CLAUDE_PID` closes directly: the MCP server, per
DES-011's original premise, has no live `session_id` of its own to pick
which of several per-PID files is its own. `CLAUDE_PID` sidesteps the
question rather than deferring it — the server doesn't need
`session_id` to pick a file, it needs its own PID, and it has it
directly.

**Fix `topmost_claude_pid()` to stop at the nearest ancestor instead of
the topmost one**, considered before `CLAUDE_PID` was known to exist.
Would have separated the parent's and nested session's hint files for
the write path, but has the identical read-side gap as
directory-per-session above — the walk still can't tell the server
which of possibly-several nearby files is its own without a live
`session_id` to compare against. Superseded once `CLAUDE_PID` was
confirmed to exist and deliver the needed information directly.

**A full `docs/specs/session-model.tex` extension before any code change**,
per this repo's standing policy that a twice-patched session-lifecycle
mechanism needs its Z spec extended and model-checked first. Judged
disproportionate here: this change only re-keys which PID selects an
existing hint file — the hint file's content, validation, and recycle
guard are all unmodified — and closes exactly the gap the bug report
demonstrates without making any previously-reachable state more
reachable. `session-model.tex` should still gain the `CLAUDE_PID`-keyed
behavior as its coverage is progressively closed against code that
touches this area (per this repo's progressive-coverage policy), not as
a precondition for landing a narrow, evidence-backed, non-destructive
fix.

### Full detail

See `session_id.py`'s `_claude_pid_from_env()`, `_resolve_claude_pid()`,
and `SessionHint.resolve_routing_id()`, plus the module docstring;
regression tests in `tests/test_session_id.py`
(`TestResolveClaudePidFromEnv` for the env-var parsing itself;
`TestResolveRoutingIdEnvVar` for nested-session key separation, the
`CLAUDE_PID`-vs-walk preference, this design surviving `/clear`, and —
separately — a standalone reproduction of *why* the rejected
direct-env-var-return design specifically would have failed across
`/clear`: capturing an env var's value once does not observe a later
change to that same variable within the current process); and
`tests/conftest.py::_clear_claude_session_env`, an autouse fixture
stripping the real `CLAUDE_PID` from every test process so the suite's
own Claude Code session doesn't leak into PID-walk-path tests that
expect it absent.

---

## DES-059: Self-Hosted Relay Docker Image

> **Amended by DES-094 (2026-11-26).** The no-auth trust model and the provisioning notes on credentials are replaced by
> signed events and per-key admission through a NATS auth callout. The image
> design stands. See `docs/design/trust-model.md`.

**Date:** 2026-08-22
**Status:** SETTLED (design; not yet implemented — tracked as biff-syr)
**Topic:** Packaging a self-hosted NATS relay as a Docker image for three
audiences with different requirements
**Related:** DES-007/DES-007a (namespace scoping, unaffected — the image
runs `nats-server` and doesn't touch namespacing), DES-016 (shared streams
— governs why the image doesn't provision streams itself), biff-bv5
(hosted paid tier), biff-3pn (per-repo credentials, hosted-only)

### Problem

biff-syr's original bead described one artifact for one audience:
`docker run -d -p 4222:4222 pkit-labs/biff-relay`. In practice this needs
to serve three audiences with different requirements:

1. **Individual** — one developer, multi-repo, single machine. Wants zero
   config. Losing sessions/messages on every `docker rm` is a real cost,
   even if it's a cheap one to pay alone.
2. **Small team** — a shared, always-on relay reachable over the network.
   JetStream state must survive a container restart. DES-016 established
   that the three shared streams (`biff-inbox`, `biff-sessions`,
   `biff-wtmp`) are the only NATS state biff depends on, and losing them
   loses every team's plan/message/session history at once, not just one
   user's. No auth by default becomes a real liability once the port
   leaves localhost.
3. **Enterprise proof-of-value** — an org piloting biff at scale before
   deciding between self-hosting indefinitely or paying for the hosted
   tier (biff-bv5). Needs TLS, real auth, observability hooks, and a clean
   teardown, since this is evaluation infrastructure, not a production
   commitment.

Also: the bead names the image `pkit-labs/biff-relay`. The org's actual
GitHub namespace, used everywhere else in this project (plugin
marketplace, PyPI ownership, `claude-puntlabs` account scope), is
`punt-labs`. `pkit-labs` doesn't exist as an org — this is a stale
placeholder from an earlier drafting pass.

### Design

One image, `ghcr.io/punt-labs/biff-relay`, wraps upstream `nats-server`
unmodified. Individual and team share the image and a
`docker-compose.yml`; enterprise POV additionally gets a Kubernetes
manifest set.

#### Image name

`ghcr.io/punt-labs/biff-relay`, published via GitHub Container Registry
from this repo's own release pipeline, same tag cadence as the
plugin/PyPI releases in `release.yml`. No new registry, credential, or
release process.

#### What the image contains

A thin wrapper around the official `nats:2.10-alpine` base image, pinned
to an exact patch version (e.g. `nats:2.10.24-alpine3.20`, not a floating
tag). Three additions on top of upstream:

- `entrypoint.sh` — invokes `nats-server -js -sd /data -c <conf>`, where
  `<conf>` is one of two config files baked into the image at build
  time, selected by whether an operator's `nats.conf` is bind-mounted at
  `/etc/nats/nats.conf` (this is where enterprise auth/TLS config layers
  on, via an `include`). `nats-server`'s `-m`/`--http_port` CLI flag only
  takes a bare port and always binds to the same host as the client
  listener (`-a`, default `0.0.0.0`) — there is no CLI-flag equivalent of
  a loopback-only monitoring bind, so the baked-in config sets `http:
  "127.0.0.1:8222"` directly. Monitoring binds to loopback inside the
  container, not `0.0.0.0` — `/varz`, `/connz`, and `/jsz` on that port
  have no auth of their own and would otherwise leak client IPs,
  subjects, and JetStream topology to anything that can reach the
  container.
- `VOLUME /data` — JetStream's `store_dir`. `EXPOSE 4222` only; port 8222
  is loopback-only and never published.
- `HEALTHCHECK` — see below.

The image does not provision streams. Per DES-016,
`biff.nats_relay`'s `NatsRelay` creates `biff-inbox`, `biff-sessions`, and
`biff-wtmp` idempotently on first connection, using
`js.add_stream()`/`update_stream()`, never delete-and-recreate. Adding
stream-creation logic to the image would create a second writer racing
the client's own provisioning — the same "no single instance has
authority to delete shared infrastructure" invariant DES-016 already
establishes for the client side.

#### Persistence

JetStream's file store lives at `/data`, declared with `VOLUME /data` in
the Dockerfile. Docker allocates an anonymous volume for any declared
`VOLUME`, so `docker run` without an explicit volume flag still persists
data across a `docker stop` / `docker start` cycle — the individual
audience's normal restart path. `docker rm` doesn't delete the volume
outright, but it does orphan it: nothing references it afterward, and
the next `docker run` allocates a new anonymous volume rather than
reattaching to the old one. Reaching the old data means finding it by ID
(`docker volume ls -f dangling=true`) and mounting it explicitly — in
practice, indistinguishable from data loss unless the operator knows to
look.

| Audience | Command | Volume | Survives `docker rm`? |
|----------|---------|--------|------------------------|
| Individual | `docker run -d --name biff-relay -p 127.0.0.1:4222:4222 ghcr.io/punt-labs/biff-relay:X.Y.Z` | anonymous | No (orphaned, not reattached) |
| Team | `docker-compose.yml` (below), with a token configured in `nats.conf` before the port is published beyond localhost | named (`biff-relay-data`) | Yes |
| Enterprise POV | Kubernetes `PersistentVolumeClaim` (manifest, below) | cluster-managed PV | Yes, governed by the PVC's retention policy |

The individual command binds to `127.0.0.1`, not `0.0.0.0` — the default
must match the no-auth trust model, not merely be documented alongside
it. There is no bare `docker run -p 4222:4222 ...` (all-interfaces, no
auth) example anywhere in this design; the only path to a
network-reachable relay goes through the team tier's token setup.

No ephemeral-by-design mode and no tmpfs option. Docker's own `VOLUME`
semantics already make the zero-config path durable-across-restart, so
the individual command persists data by default; the team command adds
one flag (`-v biff-relay-data:/data`) to make it durable across `docker
rm` too, with the same image and no config changes.

#### Auth

| Audience | Default | Mechanism |
|----------|---------|-----------|
| Individual | No auth | Loopback/private-network use is the assumed threat model, unsafe to expose past `localhost` or a private LAN as-is |
| Team | No auth by default; token auth required once the port is reachable off-box | `nats.conf` mounted at `/etc/nats/nats.conf` setting `authorization: { token: "..." }` |
| Enterprise POV | TLS + credentials required | `nats.conf` with a `tls` block (cert/key bind-mounted read-only) plus token or NATS user/password auth |

No-auth-on-localhost is acceptable for the individual case, the same
trust boundary as running `nats-server` directly on a laptop, and
unacceptable once the relay is reachable over a network. The image
doesn't attempt automatic mutual-TLS or credential provisioning — that's
biff-3pn's job for the hosted tier specifically. Self-hosted teams own
their own NATS auth, as the original bead already said.

#### Health check

The baked-in config's `http: "127.0.0.1:8222"` directive (see above)
enables the built-in HTTP monitoring port, bound to loopback, exposing
`/healthz` (available since NATS 2.10). The image's `HEALTHCHECK`
instruction hits that same endpoint from inside the container, using the
literal `127.0.0.1` rather than `localhost` — the Alpine base's musl libc
resolves `localhost` to `::1` first, and the monitor only binds IPv4:

```dockerfile
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD wget --no-verbose --tries=1 --spider http://127.0.0.1:8222/healthz || exit 1
```

The Kubernetes manifest's `readinessProbe`/`livenessProbe` use `exec`
probes running the same `wget` command inside the container, not
`httpGet` probes — a kubelet's `httpGet` probe connects to the pod IP
from outside the container's network namespace, which loopback-bound
monitoring would refuse. `exec` runs inside that namespace and reaches
`127.0.0.1:8222` the same way the Docker `HEALTHCHECK` does. Docker and
Kubernetes still read one health signal from one process; only the probe
mechanism differs, driven by the loopback bind.

#### Upgrade path

State lives in the named volume (or PVC), never in the container's
writable layer, so upgrading is `docker compose pull && docker compose up
-d` (or a rolling `StatefulSet` update on Kubernetes). The new container
mounts the same `/data`, sees the same JetStream file store, and biff's
`NatsRelay` reconnects to a `nats-server` that already has its streams.

1. Pin image tags in `docker-compose.yml`, never `:latest`. An
   uncontrolled `:latest` pull on `docker compose up` can jump multiple
   NATS minor versions in one upgrade.
2. Read the upstream `nats-server` release notes before crossing a major
   version (2.10 → 2.11) for JetStream file-format changes. Within a
   major version, JetStream's storage format is forward-compatible across
   minor/patch releases.

Downgrade isn't supported — JetStream file formats aren't guaranteed
backward-compatible, so rolling back the image tag without also restoring
a pre-upgrade volume snapshot risks data the image can't recover.

#### Enterprise POV needs a second artifact

A single Docker image and `docker-compose.yml` are enough for individual
and team. They aren't enough for enterprise proof-of-value, which needs a
Kubernetes manifest set too.

An org evaluating biff "at scale" before a paid-tier decision is usually
testing on infrastructure that resembles what they'd run in production,
and for most orgs above small-team size that's Kubernetes. A
`docker-compose.yml` can't express what that audience needs to evaluate:
a `PersistentVolumeClaim` with the org's real storage class, a
`readinessProbe`/`livenessProbe` wired to `/healthz`, resource
requests/limits for capacity planning, a `Service` (optionally
`Ingress`/TLS termination matching the org's own ingress controller), and
the ability to point Prometheus at a `prometheus-nats-exporter` sidecar.
None of that translates from a compose file — the evaluating team would
redo it once they committed to self-hosting for real or the hosted tier.

What ships: a documented, minimal Kubernetes manifest set — `Deployment`
or single-replica `StatefulSet` (clustering is out of scope, see
Rejected), `PersistentVolumeClaim`, `Service`, and an optional
`prometheus-nats-exporter` sidecar — under `docs/guides/self-hosted-relay.md`'s
enterprise section, referencing the same `ghcr.io/punt-labs/biff-relay`
image the other two audiences use. Not a maintained Helm chart (see
Rejected). These manifests are a starting point for a POV, not a
production recommendation — the guide points an org moving past POV into
a real production commitment at the upstream
[`nats-io/k8s`](https://github.com/nats-io/k8s) Helm chart, or at the
hosted tier (biff-bv5).

### Rejected

**A biff-authored Helm chart.** Upstream `nats-io/k8s` already publishes
and maintains a production-grade NATS Helm chart with clustering, mTLS,
and JetStream tuning. A biff-specific chart would either shadow that
chart's features poorly or duplicate its maintenance burden for a
POV-only use case. The plain manifest set stays deliberately smaller —
single-replica, POV-only — so it doesn't compete with the real Helm chart
as a production recommendation.

**Building `nats-server` from source.** Buys nothing over the official
`nats:2.10-alpine` base — no biff-specific patch is needed, and building
from source means re-deriving upstream's own security patch cadence
instead of inheriting it via `FROM nats:...`. A wrapper Dockerfile pinned
to an exact upstream tag is a smaller, more auditable artifact than a
from-source build biff would then own patching indefinitely.

**Automatic TLS/credential provisioning baked into the image** — e.g.
self-signed cert generation on first boot, or an embedded credential
minting endpoint. This is biff-3pn's problem (per-repo NATS credentials
via GitHub identity), and biff-3pn is scoped to the hosted tier
specifically. Self-hosted teams run their own NATS instance and own their
own auth material, the same way anyone running Postgres or Redis
themselves owns their own credentials. Building provisioning into this
image would blur a line the two beads already agree on.

**Ephemeral-by-default with an opt-in persistence flag**, matching the
original bead's "ephemeral state is probably fine" framing literally.
Docker's own `VOLUME` semantics already make the zero-config path
durable-across-restart for free. An explicit `--ephemeral` flag would be
worse than the default — a mode that throws away state a user likely
wants back, for no benefit over just not passing `-v`.

**NATS clustering (3+ node HA) as part of this bead.** Considered for the
enterprise manifest set, since "at scale" evaluation might reasonably
want to test failover. A clustered NATS deployment needs its own design
pass (route URLs, cluster auth, split-brain behavior) disproportionate to
what a proof-of-value pilot needs to answer, which is "does biff work for
our team," not "does our NATS survive a node failure." The guide points
that evaluation at the upstream Helm chart instead.

## DES-060: `BIFF_RELAY_*` Environment Variable Overrides

**Date:** 2026-08-23
**Status:** Settled
**Topic:** Headless invocations (CI, containers, systemd units) need a way
to point biff at a private relay without a committed config file
**Related:** docs/design/relay-env-overrides.md (full design, rejected
alternatives, and the round-by-round security review this decision went
through), DES-041/PR #383 (the `tls_handshake_first` explicit-opt-in
precedent this design inherits directly), DES-053 (the un-audited
second-reader failure class `doctor.py`'s relay resolution repeated)

### Problem

`.github/workflows/biff-notify.yml` (and any other headless `biff`
invocation — a container, a systemd unit) had no way to reach a
private, token-authed relay: `config.py`'s resolution read only
`config.yaml`/`config.local.yaml`, and `--relay-url` (where it existed
at all, on `serve`/`mcp` only) cleared auth on override, so it could
never point at an authenticated relay either. CI always fell back to
the bundled demo relay, silently.

### Decision

Five new environment variables (`BIFF_RELAY_URL`, `BIFF_RELAY_TOKEN`,
`BIFF_RELAY_NKEYS_SEED`, `BIFF_RELAY_USER_CREDENTIALS`,
`BIFF_RELAY_TLS_HANDSHAKE_FIRST`), read only by
`_apply_env_relay_overrides` in `config.py`, sit between
`config.local.yaml` and the CLI `--relay-url` override in precedence.
Two gates keep this from becoming an ambient-credential footgun (full
reasoning in the design doc's Sec 0, added in review): the primary
answer for humans is `.envrc.local` (repo-scoped, unloaded on `cd`,
already the org's standard pattern), and a secondary `config.yaml`
`relay.allow_env_override: true` opt-in that keeps a repo's own
committed relay from being silently overridden by an ambient
`BIFF_RELAY_*` value from anywhere else. Both the committed-relay check
and the opt-in are read from the SHARED `config.yaml` specifically —
never the merged `config.yaml` + `config.local.yaml` result, and never
`config.local.yaml` alone — so a developer's personal relay entry in
their gitignored `config.local.yaml` never closes the gate, and a
`config.local.yaml` opt-in can never open it for a relay the team
committed. Auth env vars are mutually
exclusive and replace the file-resolved `RelayAuth` wholesale, never
merged field-by-field. Setting `BIFF_RELAY_URL` without an auth var
clears auth and TLS mode, mirroring `--relay-url`'s existing
DES-041-established behavior. `BIFF_RELAY_NKEYS_SEED` /
`BIFF_RELAY_USER_CREDENTIALS` fail fast with `SystemExit` if the named
file doesn't exist, rather than surfacing as an opaque NATS error later.

`doctor.py`'s independent relay-config reader (the second-reader
failure class DES-053 names) is retired in favor of a shared
`config.resolve_relay_config()`, so `biff doctor` reports the same
relay `wall` actually connects to.

`RelayAuth`'s three auth fields get `field(repr=False)` (a live secret
leak the moment CI-sourced tokens flow through the object, not just a
hypothetical one). Every `nats.connect(**auth_kwargs, ...)` call site
wraps the connect in `try/except .../finally: auth_kwargs.clear()`, but
raises the redacted `RelayConnectError` only *after* that block
completes, never from inside the `except` clause (`from None` or
otherwise) — `raise ... from None` inside an `except` clause does not
clear `__context__`, and `nats.connect(**options)` builds its own
separate kwargs dict the caller's `finally` can never reach anyway, so
the only fix that actually closes the leak is ensuring no exception is
"currently being handled" at the point the redacted error is raised
(verified empirically: `err.__context__ is None` only with this
pattern). Relay endpoints reaching a log line, warning, or exception
message go through a shared `sanitize_relay_url` host-only sanitizer
first — a NATS URL may embed `user:pass@`.

See docs/design/relay-env-overrides.md for the full rejected-alternatives
comparison (CI-runtime `config.local.yaml` patching from a secret;
paired `--relay-token`-style flags) and the two-round security review
this went through before implementation.

## DES-061: Dropped-Notification Recovery — Re-arm on Every Send Failure, One Lock, Bounded Send

**Date:** 2026-09-09
**Status:** Settled
**Topic:** `tools/list_changed` notifications must survive a mid-session send
failure without permanently stranding the client on a stale cached tool list
**Related:** DES-004 (the dynamic-tool-description push channel and the
original "description correct but notification never fired" bug), DES-020 (a
notification is a no-op unless the description actually changes), DES-021 /
PR #410 (session captured at `initialize`; the pre-session dropped-notify
flush — the *startup-window* instance of this same class), DES-045
(`MarkerConsistent`, the `desc ≠ base ⟺ activity` biconditional), and the Z
models `docs/specs/notification.tex` + `docs/specs/notification-race.tex` that make this
decision machine-checkable

### Problem

`notify_tool_list_changed()`'s suspenders path cleared the dead `_session` on a
send failure but never recorded that the notification had been dropped. Because
the caller (`refresh_*`) mutates `tool.description` *before* attempting the
notify, the `!= old_desc` change-gate then suppressed every later re-notify —
the server-side description was correct but the client's cached tool list was
never refreshed, so `/biff:read`'s marker read clean while a message waited.
This is the DES-021/PR #410 "correct but invisible" class recurring *outside*
the startup window. Local review surfaced the same class at two more send
sites (`capture_session`'s reconnect flush; the belt path's non-`RuntimeError`
transport errors) and a lost-update race where a belt success could clobber a
concurrently-recorded suspenders drop.

### Decision

One uniform invariant across all three send sites (suspenders poller, belt
in-handler, capture/reconnect flush): **every send failure re-arms
`_pending_notify = True`; the flag is cleared only after a *confirmed*
successful send.** A single module-level `asyncio.Lock` (`_notify_lock`), held
across each site's whole read→send→write critical section, serializes them so
no interleaving can clobber the flag. Each send is bounded by
`_NOTIFY_SEND_TIMEOUT` (3.0s, mirroring `app.py`'s `_TEARDOWN_STEP_TIMEOUT`): a
wedged/backpressured transport that never returns would otherwise hold the one
lock forever and starve the poller and every belt-path tool call — the timeout
routes into the same failure→re-arm path, so a wedge degrades to a recorded
drop, not a hang.

The suspenders *success* path deliberately does **not** touch `_pending_notify`
(it reports only the current tick's own delivery), conforming to the model's
`PollTickNotifyOk` transition; a stale flag left by an earlier belt failure is
discharged by the next belt send or reconnect flush. Clearing it on suspenders
success would remove one benign redundant refresh but requires amending the
proven model first (a tracked follow-up), so the code conforms to the model as
proven rather than diverging.

### Why formal, and the scope boundary

The subsystem is a state machine with a liveness property, exactly the DES-021
pattern that was patched repeatedly because the model was too coarse. The Z
models prove **safety**: `notification.tex` reproduces the marked-but-silent
sink as a ProB counterexample and proves the fixed transitions leave it
unreachable; `notification-race.tex` is an isolated 22-state machine proving the
lost-update race reachable without the lock and unreachable with it
(`raceLost = zfalse`, `notifyLost = zfalse`, all states visited, zero invariant
violations). The send timeout is a **liveness** measure the atomic model does
not express — a model that treats every send as an instantaneous step cannot
see "held forever" — so it lives in the code with an explicit comment, and
because a timeout is handled as a send failure it preserves the proven safety
invariant.

### Rejected

Blind unconditional pull on every `/biff:read` tick (drops the marker-gate
optimization DES-045 kept); three separate locks (the race is a cross-site
property — one shared lock is the minimal correct scope, proven); an exhaustive
model-check of the fully interleaved combined model (state-space explosion —
6.5M states / 22 GB / non-terminating; re-scoped to the isolated
`notification-race.tex` machine, which is the tractable, terminating proof).

Root cause #2 — Claude Code resolving the tool via `ToolSearch` and reading the
*cached base* description with no marker — is client-side behavior this server
change cannot reach; the durable fix is native push (Channels), tracked as
biff-5esx.

## DES-062: Push-Driven Inbox Detection — the Broadcast Wake Poke Replaces the Unread Poll

**Date:** 2026-09-11
**Status:** IN PROGRESS (branch `feat/nats-push-notify`; not merged — operator
review gate; ADRs to be reviewed with the finished test suite and demo)
**Bead:** biff-5ex
**Related:** DES-004 (dynamic descriptions + `tools/list_changed`), DES-013
(user vs TTY mailboxes), DES-015 (count-only summary via `stream_info`, zero
consumers), DES-016 (shared streams), DES-019 (persistent connection; napping
is a frequency knob), DES-020 (a notification is a no-op unless the description
changes), DES-030 (bare-user addressing is repo-local), DES-036/DES-038
(three-layer delivery — this changes only Layer 1's detection), DES-042
(proactive wedge detector — the cadence this must not starve), DES-045
(`MarkerConsistent`), DES-047 (`talkSubGen` generation guard — the template the
second SUB generalizes), DES-048 (identity routing is for targeted delivery),
DES-061 (`_pending_notify` re-arm / one lock / bounded send — untouched),
`docs/archive/design-nats-push.md` (removed 2026-11-26; in git history) (the full design), `docs/specs/nats-relay.tex`,
`docs/specs/notification.tex`

**Note (DES-075, PL-231):** the companion subscription variants described below
are removed with the dual-session machinery; the `inboxNotifyCompanion`
`SubKind` is gone from `nats-relay.tex`. The wake-poke design is otherwise
unchanged.

### Problem

The MCP server detects new `/write` messages by polling: `_active_tick` calls
`get_unread_summary()` (JetStream `stream_info`) every `poll_interval` (2s
active, 30s napping). Detection latency for a message is bounded below by the
tick cadence — worst case the full 30s nap interval — and the poll issues
relay round-trips even when nothing ever arrives. Wall and talk already
detect in real time (KV watcher; the biff-9la always-on talk SUB), and
targeted messages already ride a wake poke piggybacked on `deliver()`
(`_publish_talk_notification`, sent only when `":" in to_user`). The one
arrival with **no push signal at all** is the broadcast message
(`/write user`, no tty): `_publish_talk_notification` returns early for a
bare user, so its arrival is invisible until the next scheduled tick.

### Decision

1. **Extend the wake-poke pattern to broadcast delivery.** `deliver()`'s
   broadcast branch publishes a payload-less core-NATS poke after the
   JetStream publish succeeds, on a new subject; each MCP server holds a
   second always-on, generation-tracked SUB on it (mirroring
   `subscribe_talk`/`_reconcile_talk_sub`), whose callback does exactly one
   thing: `state.activity.wake()`. Never a refresh or notify from the
   callback (DES-020/DES-021 discipline); the poller's next tick recomputes
   and notifies under the DES-061 lock and change-gate, unchanged.
2. **The subject is repo-scoped:** `{stream_prefix}.{repo}.notify.{user}`.
   DES-048's repo-less identity routing governs *targeted* delivery, where
   `user:tty` is globally unique. A broadcast poke names a bare user — not a
   unique identity — and announces activity on the repo-partitioned user
   mailbox `biff.{repo}.inbox.{user}` (DES-013/DES-030), which only that
   repo's sessions can read. The poke wakes exactly the sessions that can
   act on it.

   *Corrected in round 2 (evaluator finding, proven live):* this entry
   originally specified `{stream_prefix}.{repo}.inbox.notify.{user}` —
   "mirror the durable subject it signals." That shape **matches the
   durable inbox stream's own filter** `{stream_prefix}.*.inbox.>`
   (`_provision()`), so JetStream silently captures every core-NATS poke
   into the shared WORK_QUEUE stream: no consumer targets it, retention has
   no `max_age`/`max_msgs`, and each broadcast would permanently burn a slot
   in the shared 100 MiB budget until real messages get evicted. djb proved
   it against a live nats-server (`stream_info().state.messages` 0 → 1 on a
   bare `nc.publish`). The corrected shape drops the `inbox` token so the
   subject cannot match `*.inbox.>` — the same reason
   `talk_notify_subject`'s `{prefix}.talk.notify.{user}:{tty}` is
   stream-safe. Even a repo literally named `talk` cannot collide with talk
   pokes: talk-poke token 4 always carries `:` (`{user}:{tty}`); a bare user
   never does. The invariant this correction adds: **a poke subject must not
   match any provisioned stream filter, verified by live probe** (publish a
   poke, assert unfiltered `stream_info` message count unchanged), now a
   permanent tier-3c regression test — string comparison against the other
   subject literals is not verification.
3. **Core NATS, at-most-once, fire-and-forget** — identical to the talk-notify
   poke. Safe because the poke never carries state: a dropped poke costs
   latency, not data, and three recovery layers already exist (belt-path
   refresh after every tool call; the retained tick; the model-side
   `/biff:read` cron — DES-038 Layer 3, unchanged).
4. **The unread-count poll leaves `_active_tick`; the tick itself stays.**
   Unread recomputation becomes arrival-driven. The tick loop survives
   because two other duties ride it: the wall countdown re-render, and —
   load-bearing — the wedge-detection cadence. DES-042's `ForceReconnect`
   counts consecutive `_tracked` request timeouts; the per-tick `get_wall()`
   is what keeps that counter fed. Removing the whole tick would push
   proactive wedge detection to ~3 minutes on the 60s heartbeat alone —
   *slower* than the ~60-80s keepalive floor it exists to beat. This
   dependency is recorded as normative prose in `nats-relay.tex`.
5. **`set_poll_interval` is retained and repointed.** Its remaining meaning:
   wall-countdown render cadence, stale-invite expiry cadence, and the
   wedge-detection window. It is no longer "how fast do messages arrive."
6. **Spec-first.** `nats-relay.tex`'s `talkSubGen` is generalized to a
   kind-indexed family of always-on subscription bindings (talk, inboxNotify)
   with the biff-9la stranded-SUB liveness property quantified over the
   family, model-checked before implementation; `notification.tex` gains an
   additive `MessagePushCallback` (the `NatsTalkCallback`/`KVWallReceive`
   template) with the implementation.

### What this deliberately does not change

The client-wake model (`tools/list_changed` surfaces on the model's next
activity — an MCP constraint, cf. DES-004; the durable fix is Channels,
biff-5esx), the `/biff:read` cron (DES-038 Layer 3), the "pull, not push"
consent model (a transport latency change, not a steering change), the REPL's
own snapshot poll (`repl.tex` `PollNewMessages` — a separate subsystem), the
DES-061 notify hardening, and targeted-message delivery (already push).

### The measurable claim (drives the test suite and demo)

Broadcast-message detection latency drops from worst-case `nap_interval`
(30s; 2s active) to sub-second — the same ≤2s-in-all-states property wall and
talk already ship (README, "Notification deferral") — and steady-state relay
load drops: unread `stream_info` calls go from every-tick to on-arrival.
Demonstrated two ways: tier 2b/3c integration tests measuring
arrival→marker-refresh latency push vs poll, and a tier 3b end-to-end run
against the real `ghcr.io/punt-labs/biff-relay` docker image (TESTING.md).

### Rejected

A JetStream consumer per session watching the inbox (reintroduces the
DES-015 consumer-scaling problem for a signal that needs no payload); a
KV-watched per-user "last delivered" key (the inbox is a WORK_QUEUE stream,
not KV; adds a KV write to the hot delivery path); a repo-less poke subject
(wakes every repo's sessions of the user for an inbox they cannot read —
see Decision 2); deleting the tick loop outright (starves DES-042's wedge
counter — see Decision 4); removing `set_poll_interval` (deletes the only
operator knob on the wedge-detection window); driving the wedge counter off
subscription silence (a silent SUB is indistinguishable from a quiet one —
`_tracked` measures request round-trips, and `talkSubGen`-style tracking
exists precisely because silence is not evidence).

### Local-review fix round (2026-09-11, missions m-2026-09-11-016)

A five-agent review sweep (code-reviewer, silent-failure-hunter,
pr-test-analyzer, type-design-analyzer, alex-chen) run after the
implementation and demonstration missions closed found defects that two
specialist evaluation rounds had missed — three of them proven by runnable
repro before any fix was written. The corrections below are now part of this
design; each shipped with a regression test that was mutation-verified
(defect re-introduced, test observed failing, fix restored).

1. **The gate is marked from the talk-SUB wake path.** Decision 1's premise
   "targeted messages already ride a wake poke" was written against the
   unconditional per-tick recompute and silently stopped holding once the
   recompute became poke-gated: the talk-notify poke woke the poller but
   nothing marked the gate, so targeted `/write` detection fell from
   ~`poll_interval` to the backstop — slower than main. The talk-SUB
   callback now marks the inbox gate when the received frame is a wake
   poke. No second poke publish on the targeted branch (that would wake
   every session of the user in the repo — wider fan-out than needed).
2. **The companion gets its own SUB.** `SubKind` gained a third constructor,
   `inboxNotifyCompanion` (the family's designed extension point); when a
   companion session exists the poller binds a third generation-tracked
   subscription on the companion user's poke subject. Without it, the
   dual-session human companion's broadcasts — polled every 2 s before this
   design — fell to the backstop. Per-kind stranded-SUB liveness re-proven
   for all three kinds (probcli CTL, TRUE, independently re-run by the
   evaluator).
3. **The poller runs even at interval 0.** `set_poll_interval n` previously
   killed the entire push subsystem (both always-on SUBs lived inside the
   poller task, created only when `poll_interval > 0`) while the tool text
   promised push survived. The poller task is now unconditional; at
   interval ≤ 0 it hosts the SUBs and the poke-driven recompute with the
   periodic tick work (wall render, invite expiry, backstop, wedge cadence)
   gated off, and the tool text states exactly what degrades. The tick
   sleep is also interruptible (event-based), so push-to-refresh latency no
   longer scales with the configured interval.
4. **A consumed poke survives a failed recompute.** `refresh_read_messages`
   reports fetch success to the tick, which re-marks the gate on failure —
   a poke followed by a transient relay error retries next tick instead of
   freezing the count for a backstop window (the biff-brn class). Both
   ordering properties (mid-refresh poke preserved; failed fetch re-marked)
   are pinned by tests that drive `_active_tick` itself — the evaluator
   proved by mutation that gate-level tests alone could not catch a swapped
   call-site, so the pins live at the call site.
5. **Pokes are bounded and terminal-close-safe.** `_live_nc_or_reconnect`'s
   reconnect fall-through is wrapped in a named timeout (the pre-fix path
   could dial + re-provision for ~20 s inside `deliver()` after the durable
   publish — the "never blocks" comment was false, proven by repro), and
   `close()` sets a terminal flag so a late fire-and-forget poke cannot
   resurrect a deliberately-closed relay with a connection nothing owns.
6. **Subject disjointness is enforced, not asserted.** `_validate_user` now
   rejects `:` (previously only `_validate_tty` did), making the
   talk/broadcast poke-subject disjointness argument in this entry's
   round-2 correction a validator-enforced invariant rather than prose —
   the docstring had claimed enforcement that did not exist.
7. **Type-design set.** `SubscriptionBinding.handle` is a one-method
   `_Unsubscribable` Protocol (three `type: ignore` sites deleted); the
   `TalkSubscription`/`InboxNotifySubscription` aliases are gone (forbidden
   alias pattern, zero checker enforcement); `_InboxPokeGate` exposes one
   atomic `claim()` with the backstop in the constructor and
   `time.monotonic()` as its clock; `NotificationTracker`'s count derives
   from its timestamp list. Deferred by ruling: renaming `TalkNotifyLatch`
   to a kind-generic name (rides the next mission touching
   `talk_latch.py`).

**Measured result** (tier 3c, real nats-server, three consistent runs +
two independent reproductions): broadcast detection latency push ~205-218 ms
vs poll ~2.9-3.0 s against a 4.5 s backstop; idle unread `stream_info` load
4 calls per 10 s window (backstop-only) vs 33 at the old per-tick rate. The
tier 3b demonstration against the real `biff-relay` image rides CI
(`subprocess-tests.yml` builds the image from `docker/` and runs
`-m nats_docker` per PR); `scripts/demo-push-vs-poll.sh` is the one-command
operator demo on any Docker-capable host.

### Outcome

Broadcast and targeted message detection are push-driven for every session
identity — primary, companion, and (targeted) companion session — with the
poll reduced to a backstop. Measured on a real relay: detection latency
~205–218 ms (from ~2.9 s poll-bounded), idle unread `stream_info` traffic
4 calls per 10 s window versus 33 per the old per-tick rate, zero new
JetStream consumers or stream load (DES-015 preserved), and the DES-042
wedge-detection cadence intact. The relay carries three generation-tracked
always-on subscription kinds (`talk`, `inboxNotify`,
`inboxNotifyCompanion`) plus a lazy companion talk-notify binding, all
reconciled by the poller and proven live (per-kind stranded-SUB liveness,
probcli CTL). Disabling the poll interval no longer disables push: the
poller always runs, hosting the SUBs with a bounded reconcile-only
fallback, and the periodic work alone stops. Four external-review cycles
(five local agents, Bugbot ×2, Copilot, Qodo, a security automation)
converged to zero unaddressed findings; every accepted finding shipped
with a mutation-verified regression test. Shipped on PR #428, merge held
for operator review.

## DES-063: `.envrc` Deviates From the Canonical Template — Telemetry Vars Must Stay Unset for Channels

**Date:** 2026-10-22
**Status:** Settled
**Topic:** biff's repo `.envrc` deliberately comments out three environment
variables (`DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`,
and the `CLAUDE_CODE_ENABLE_TELEMETRY` unset) that `punt-labs/punt-labs`'s
canonical `.envrc` template turns on for every repo
**Related:** biff-5esx (Channels adoption), the `channels-present-gated`
investigation (2026-09-12/13), DES-062 (the push-vs-poll delivery stack
Channels will eventually replace)

### Problem

`punt-labs/punt-labs`'s `.bin/envrc-canonical.template` is rolled out
identically to every child repo and exports `DISABLE_TELEMETRY=1`,
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, and unsets
`CLAUDE_CODE_ENABLE_TELEMETRY`. In biff specifically, any one of these
three silently disables the feature-flag evaluation that gates Claude
Code's Channels (`notifications/claude/channel`) and Remote Control
rollouts. The failure mode is a flat, contextless skip —
`"channels feature is not currently available"` — with no diagnostic
pointing back at the telemetry vars as the cause. This cost two prior
investigation sessions (see the `channels-present-gated-2-1-261` memory)
chasing managed-settings, allowlists, and protocol-era mismatches before
the operator's own `.envrc` was identified as the actual blocker: live
retest on 2026-09-13 with `DISABLE_TELEMETRY`/
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` unset flipped the skip to a
working round trip (`plugin:fakechat:fakechat: Channel notifications
registered`) within the same session that had failed every prior attempt
with them set.

Anthropic's own docs confirm the underlying mechanism — feature-flag
evaluation gating a Claude Code capability — is not biff-specific, though
the two capabilities are not identically gated. The Remote Control
troubleshooting guide (code.claude.com/docs/en/remote-control,
"Remote Control requires feature-flag evaluation") names all four
variables (`DISABLE_TELEMETRY`, `DO_NOT_TRACK`,
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_GROWTHBOOK`) as
disabling feature-flag evaluation in general, but draws a distinction for
Remote Control specifically: `DISABLE_TELEMETRY` or `DO_NOT_TRACK` *alone*
leaves Remote Control available (on a supported Claude Code version)
unless the organization requires Trusted Devices, whereas
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` and `DISABLE_GROWTHBOOK` block
it unconditionally. This repo's finding is about Channels, not Remote
Control, and was confirmed empirically by live retest (below) rather than
inferred from the Remote Control doc — the retest is authoritative for
Channels regardless of how Remote Control's gate is scoped. Channels and
Remote Control evaluate the same underlying feature-flag service but are
not proven to share identical per-variable gating; readers extending this
decision to Remote Control specifically should re-verify against current
Anthropic docs rather than assume the Channels finding transfers
unchanged.

### Decision

biff's `.envrc` stays permanently out of sync with the canonical
template on these three lines — they are present (so the rollout script's
diff stays legible and intentional) but commented out, not deleted:

```bash
#export DISABLE_TELEMETRY=1
export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1
#export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
#unset CLAUDE_CODE_ENABLE_TELEMETRY
```

This is a standing, repo-local deviation, not a one-off workaround to
revert later: biff is actively building against Channels (biff-5esx), and
every session in this repo needs the flag check to actually run. Any
future `.bin/envrc-canonical-rollout.sh` pass across repos must leave
this repo's override in place rather than re-enabling the three lines.

### Alternatives Rejected

**Keep the canonical lines and unset the vars only in the Claude Code
launch wrapper.** Rejected — biff has no such wrapper, and adding one
just to work around three lines in `.envrc` is more moving parts for a
less legible fix. `.envrc` is already the mechanism for per-repo
environment deviation.

**Accept the canonical template as-is and route around it with a
per-session `env -u` flag when testing Channels.** This is what the two
failed investigation sessions effectively did ad hoc, and it is exactly
the failure mode this entry exists to close: a contributor who doesn't
know to pass `env -u ANTHROPIC_API_KEY env -u DISABLE_TELEMETRY ...`
hits the same silent skip again. Baking the unset into `.envrc` means
every session in this repo gets the gate open by default, with no
tribal knowledge required.

### Outcome

With the three lines commented out, Claude Code's feature-flag evaluation
runs normally in every session started in this repo, and Channels'
`notifications/claude/channel` gate is open by default — no per-session
`env -u` juggling, no tribal knowledge. Observed: the 2026-09-13 live
retest registered channel notifications and completed a round trip in the
same session that had failed with the vars set. biff's Channels adoption
work (biff-5esx) can proceed assuming the gate is open in this repo
without re-deriving the fix each time.

**Known residual gap.** `punt-labs/punt-labs`'s canonical `.envrc` rollout
(`.bin/envrc-canonical-rollout.sh`) still copies the unmodified template —
including the three enabling lines — to every child repo it touches,
biff included. A rollout pass run against this repo today would silently
overwrite this override and reintroduce the Channels-blocking state,
with no warning. Until the rollout tooling gains a per-repo exception
mechanism (tracked as follow-up work in `punt-labs/punt-labs`, not this
repo), anyone running the canonical rollout against biff must manually
confirm these three lines stay commented out afterward — `git diff
.envrc` after any rollout pass is the check.

### Evidence

Full investigation trail, including the exact gate chain (feature-flag →
managed `channelsEnabled` → `--channels` allowlist → server capability →
protocol era → first-party auth provider) and the three confirmed-live
retest sessions, is recorded in quarry memory
`channels-present-gated-2-1-261` (originSessionId `b8a0261f-...`,
modified 2026-09-13). Anthropic's own troubleshooting text for the
identical gate: code.claude.com/docs/en/remote-control
("Remote Control requires feature-flag evaluation").

### Amendment (2026-11-25): the template rollout re-enabled the lines

`ce81632` (#468, the Ethos v4.21 storage-boundary cleanup) applied the
canonical template to this repo and made all three lines active again, so
every Claude Code session started from biff had channels silently off. PL-1353
comments them out again and adds `tests/test_envrc_channels.py`, which fails
when `DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or
`DISABLE_GROWTHBOOK` is exported (quoted or not) or `CLAUDE_CODE_ENABLE_TELEMETRY`
is unset,
so a later rollout fails `make check` instead of breaking channels unnoticed.
`biff doctor`'s Channels check names the exported variables when they are set
anywhere else in the user's shell. It cannot see an `unset` of
`CLAUDE_CODE_ENABLE_TELEMETRY`, which looks the same as never having set it;
only the test guards that line.

## DES-064: Caller Identity Is Harness-Declared, Never Inferred — Conform to the `mcp-caller-identity` Standard

> **Superseded in part.** Biff dropped [Codex support](docs/design/biffd.md#harness-adapters).
> References to Codex caller hooks below are historical.

**Date:** 2026-11-10
**Status:** SETTLED
**Topic:** How biff learns which session, and which agent in it, is calling — on every harness
**Supersedes:** DES-011, DES-011a, DES-011b (status-line PPID walk), DES-050 (routing-id acquisition via the PPID-walk hint bridge), DES-058 (`CLAUDE_PID` corroborated walk). **Amends:** DES-039, DES-040, DES-053 (identity resolution — see "Relationship to the identity ADRs").
**Standard:** [punt-kit/standards/mcp-caller-identity.md](../punt-kit/standards/mcp-caller-identity.md) (org standard, 2026-11-04, built from ethos DES-074)
**Related beads:** biff-ork0 (adopt the standard), biff-khr9 (remove the ethos-CLI identity dependency), biff-00v (biffd epic) and its harness children biff-lp5r (codex), biff-bhfj (opencode), biff-lt0v (pi)

### The decision, in one line

biff learns the caller's `session_id` and `agent_id` from a **harness-declared
channel on the call itself**, validates them, and refuses an unidentified call.
It never infers *per-call* caller identity from the process tree, the
environment, the transport, git, or the OS user; and it never resolves identity
by shelling out to the `ethos` CLI.

**One bounded exception, for passive presence only.** The long-lived `biff mcp`
server reads `CLAUDE_CODE_SESSION_ID` from its own environment **once at
startup** to learn its *starting* session, so it can register and start the
heartbeat and inbox poller before the agent's first tool call — otherwise a
session that only waits for mail would drop out of `/who` after the 120 s
liveness window and show unread `0` until it happened to call a biff tool. This
is the server's own starting identity, not a *caller's* identity: every
per-call `_caller` still comes exclusively from the declared channel and is
never read from the environment. `CLAUDE_CODE_SESSION_ID` is frozen at spawn and
goes stale on `/clear`; that staleness is corrected by the first identified
call's re-point (the same mechanism that fixes the `/clear` wedge), so the
startup env read is only ever the *initial* binding. `CLAUDE_CODE_SESSION_ID`
reaching the MCP-server subprocess is recorded in "Alternatives Considered"
below (Claude Code 2.1.234+); DES-058 already relies on an environment variable
(`CLAUDE_PID`) in the routing path, so this is a narrow, precedented use, not a
return to inference.

### Why — the recurring defect class

biff's caller identity has been patched across five ADRs — DES-011, 011a, 011b
(the status-line PPID walk and its two topology breaks), DES-050 (routing
stranded/misrouted on `--resume`), and DES-058 (`CLAUDE_PID` corrects the walk,
then needs `is_live_ancestor` to corroborate a captured-once PID). Each patch
kept the same flawed premise: **biff infers who is calling by reading something
about the process it happens to be running in.** A process tree is re-derived
but ambiguous (nested `claude` collapses onto its parent); an env var is
unambiguous but captured once and goes stale on PID recycle. The model was
missing a state, so the defect recurred. The org standard removes the premise:
identity is **stated by the harness on the call**, not reconstructed by the
engine. This ADR adopts that premise for biff and marks the inference lineage
deprecated.

A second, independent coupling is removed at the same time: the OpenCode
session pin (`ethos_session.py`, PR #456) resolved identity by running
`ethos session roster` and `ethos show` as subprocesses. Those CLI aliases were
removed upstream (ethos commit 37130af), and the subprocess approach itself is
what the standard forbids ("never by the transport, the connection, the process
tree, the environment, git, or the OS user" — and never by calling another
engine's CLI). The pin is deleted, not migrated to the renamed verbs.

### The two identity questions, kept distinct

| Question | Answer | Source |
|---|---|---|
| **(A) Who is the agent of this repo?** (biff's own identity) | Read `.punt-labs/ethos.yaml` → `identities/<handle>.yaml` from disk. No subprocess, any harness. | `resolve_agent_identity_from_disk` (DES-040, unchanged) |
| **(B) Which session/agent is calling right now?** (caller identity) | `{session_id, agent_id}` declared by the harness on the call, validated, refused if absent. | This ADR / the standard |

For one-boss-per-repo, (A) is the whole job of identifying biff itself. (B) is
what routing, presence, plan-gating, and future multi-agent coordination key
on. The deprecated mechanisms conflated the two by reconstructing (B) from
process state; this ADR separates them.

### The channel is per-harness; the engine side is one path

The standard requires every client type to carry identity on a **declared
channel**. biff resolves the same `{session_id, agent_id}` shape from whichever
channel the harness uses, then runs one channel-agnostic path: strip the
identity argument before tool-schema validation, validate the shape
(`[A-Za-z0-9_-]+`, non-empty), refuse an unidentified call with a named error,
and resolve.

| Harness | Declared channel | Producer |
|---|---|---|
| Claude Code | PreToolUse hook stamps `_caller` via `updatedInput` | biff's own stamping hook (biff-ork0) |
| codex | **Same hook** — codex's `ClaudeHooksEngine` is Claude-hooks-compatible (`CLAUDE_PLUGIN_ROOT`), so the Claude stamping hook runs near-verbatim | the same hook (biff-lp5r) |
| OpenCode | MCP `params._meta["ai.opencode/sessionID"]` | OpenCode MCP metadata (biff-bhfj) |
| pi | In-process: the extension passes `session_id`/`agent_id` directly to biff's thin-client calls (standard § 3.3: "hooks and applets are session clients too") | pi extension (biff-lt0v) |

There are **three** producer mechanisms, not four: the Claude-style hook stamp
serves Claude Code **and** codex; OpenCode uses MCP `_meta`; pi (and any
applet) passes the facts in-process. The process-tree walk is retired for all
of them.

### The declared caller routes; it does not authenticate

The shape check (`[A-Za-z0-9_-]+`, non-empty) is a well-formedness gate, not an
identity proof. The standard is explicit that `_caller` **routes rather than
authenticates** (`mcp-caller-identity.md` § 3.1.7, § 4.4), and biff adopts that
boundary unchanged:

- **Who may set each channel, and what "set correctly" means.** The stamping
  hook sets `_caller` for Claude Code and codex; the OpenCode transport sets
  `params._meta["ai.opencode/sessionID"]`; the pi extension passes the facts
  in-process. Each producer is the component biff *expects* to populate the
  channel, not a component biff can *verify* populated it. A client that can
  send a tool call can also send a `_caller` argument or a `_meta` key itself,
  and biff cannot distinguish a hook-stamped value from a model-written one
  while no hook is running (§ 3.1.7). The hook prevents that forgery only while
  it runs.
- **What this means for routing, presence, and the plan gate.** All three key
  on the declared `{session_id, agent_id}` and therefore trust it for
  *addressing* — delivering a message to a session, showing who is present,
  gating edits for a session. None of them is an authorization decision that a
  forged caller could use to cross a privilege boundary: a spoofed caller can
  misroute or mis-present within the same user's own sessions, which is the
  same exposure the process-tree path had, not a new one.
- **Where the real boundary sits.** For a local engine it is the loopback bind
  and same-user filesystem access: every process of the same user can already
  read `~/.punt-labs/biff/sessions/`, so no same-user process is kept from
  acting as another by the shape check alone (§ 4.4). biff adds no authenticated
  principal here. An engine reachable across hosts or users would need real
  transport authentication (and OAuth where it exposes protected resources)
  before the declared caller could carry any authorization weight — biff does
  not expose such a surface today, and biff's own relay/message **security model
  is unstarted** (tracked separately; not in scope for this ADR).

### Sequence — before (deprecated) and after (this ADR)

Before — biff infers identity from the process tree, and OpenCode shells to the
ethos CLI (fail-closed, now broken):

```text
 Claude Code                           OpenCode
 ───────────                           ────────
 SessionStart hook                     launcher --ethos-session ses_X
   │ writes sessions/<claude_pid>.json   │ biff mcp --ethos-session ses_X
   ▼                                      ▼
 biff server                           biff server (EthosSessionPin)
   │ walk process tree → topmost claude   │ ethos session roster ses_X ─▶ ✘ REMOVED
   │ read hint back (DES-050/058)         │ ethos show <persona>      ─▶ ✘ REMOVED
   │ ⚠ nested claude clobbers the hint    │ ◀── error
   ▼                                      ▼
 routing-id (sometimes wrong)          FAIL-CLOSED → biff exits
```

After — the harness declares the caller on the call; biff validates and
resolves; one engine path for every harness:

```text
 harness adapter (per channel)          biff server                     disk
 ─────────────────────────────          ───────────                     ────
   │  Claude Code / codex:                  │                              │
   │    PreToolUse hook stamps              │                              │
   │    _caller{session_id, agent_id} ─────▶│                              │
   │  OpenCode:                             │  strip _caller before        │
   │    params._meta[...sessionID]  ───────▶│  schema validation           │
   │  pi / applet:                          │  validate shape              │
   │    session_id, agent_id inline ───────▶│  [A-Za-z0-9_-]+, non-empty   │
   │                                        │  refuse if unidentified      │
   │                                        │  ├─ caller identity ◀─────────┤ (routing/presence/gate)
   │                                        │  └─ agent identity  ──────────▶ .punt-labs/ethos.yaml
   │                                        │     (A, DES-040, unchanged)   │ identities/<handle>.yaml
   ▼                                        ▼                              │
   one declared channel per harness      no process tree, no env,
                                         no ethos CLI subprocess
```

The engine box is identical across all three producer channels — that is the
"touch the key piece once" property. Only the thin left-hand adapter differs per
harness.

### Relationship to the identity ADRs (amended, not superseded)

- **DES-040** (agent identity from disk) stands. It answers (A). This ADR builds
  on it: (A) stays file-based; (B) becomes harness-declared. The `get_ethos_roster`
  / `get_ethos_team` CLI calls DES-040 left in place for team/companion enrichment
  are removed here — enrichment that needs the CLI is dropped, not migrated.
- **DES-053** (CLI rejects a bot's GitHub login) stands as a guard on the disk
  resolution path.
- **DES-039** (dual-session registration via the ethos roster subprocess) is
  retired: the companion/roster read via `ethos session roster` is removed with
  the rest of the CLI dependency. Companion presence, when reintroduced, derives
  from the declared caller, not a roster subprocess.

### Relationship to the routing ADRs (superseded)

DES-050's routing *derivation* — `derive_routing_id(session_id, role)` — is a
downstream consumer and **survives**: given a `session_id`, it still derives the
routing token. What is superseded is the *acquisition* of `session_id`: the
SessionStart-hook → PPID-walk → hint-file bridge (DES-050's "Plumbing" section),
and DES-058's `CLAUDE_PID` corroboration of that walk. Under this ADR
`session_id` arrives on the call via the declared channel and is handed straight
to `derive_routing_id`. The hint-file bridge, `topmost_claude_pid`,
`is_live_ancestor`, and the `sessions/<pid>.json` mechanism are removed when the
stamping hook ships (biff-ork0 / biff-khr9), not before — until then they remain
the live acquisition path.

### Scope of this ADR vs. the implementation

This ADR is the design record and supersession. The implementation is one
coherent change to biff's identity/routing path (biff-ork0 + biff-khr9 merged):
remove the ethos-CLI identity calls and `ethos_session.py`; adopt the
hook-stamped `_caller` for Claude Code and codex; keep (A) on disk; refuse
unidentified calls. The OpenCode `_meta` and pi in-process adapters are children
gated on their harness plugins (biff-bhfj, biff-lt0v) — the engine-side
resolution lands once and each adapter feeds it. No shim and no interim state
where an inferred path and a declared path coexist: the coexistence is itself
the anti-pattern this ADR removes.

## DES-075: Remove the Dual-Session Companion; Static Manager Label on `/who`

**Date:** 2026-11-13
**Status:** SETTLED
**Topic:** Deleting the dual-session companion machinery and replacing its
intent with a static "reports to MANAGER" annotation on an agent's own `/who`
row, resolved from ethos team YAML on disk.
**Related:** DES-039 (dual-session registration, superseded by this),
DES-040 (agent-first identity — its companion half is superseded; the disk-based
agent identity is untouched and this label builds on it), DES-043
(session-scoped talk — unchanged; its ambiguity argument stands with a REPL and
several agent sessions), DES-062 (push-driven inbox — the companion subscription
variants it describes are removed; the wake-poke design is otherwise unchanged),
DES-064 (harness-declared caller identity, which removed the roster subprocess
this feature depended on). Ticket: PL-231. Supersedes/closes biff-qou (the
ethos-side fix this would have waited on). Design doc:
`docs/archive/pl-231-companion-removal.md` (removed 2026-11-26; in git history).

**Context.** The companion feature registered a second "companion" session (the
human) beside the agent inside one MCP server, deciding who the human was via
`ethos session roster`. Ethos re-keyed roster identification to require a
corroborated `CLAUDE_PID` (ethos DES-074), which Claude Code never sets on MCP
stdio subprocesses, so `get_ethos_roster()` could never satisfy it — the feature
was broken from ~Aug–Sep 2026 (PR #455 / biff-2zug investigation, three
falsified fix attempts). DES-064 (PR #482) then deleted the roster subprocess
entirely, leaving the companion field, heartbeat, reaper, teardown, inbox,
unread-count and NATS-subscription branches as dead machinery: nothing in `src/`
ever assigned `state.companion`.

**Decision.** Delete the dead machinery rather than maintain it, and replace the
operator's stated intent — show who an agent answers to — with a cheaper,
unbreakable static label:

- **Remove** `CompanionSession`, `ServerState.companion` and
  `companion_session_key`, the `create_state(companion=)` parameter, every
  companion branch in `app.py` (active markers, reaper live-set, heartbeat,
  reap-fallback, `_append_companion_logout_event`, cleanup step, sentinel and
  signal-cleanup writes), the companion subscriptions/reconcile/inbox branches
  in `_descriptions.py`, the companion unread-fetch and mark-read branches in
  `messaging.py`, and the now-dead `format_read_dual`. `read_messages` always
  renders `format_read`; the unread status file always carries the agent
  identity and primary tty; `subscribe_inbox_notify` drops its `user` parameter;
  `poll_inbox` opens two subscriptions, not four.
- **Model.** `session-model.tex` drops the `human` role from the routing layer
  (`RID == SESSION`, `derive` is the identity, the `k` parameter leaves the
  routing schemas, `ttyalias : SESSION \pinj ALIAS`). `nats-relay.tex` and
  `nats-relay-kvwatch-noreconcile.tex` drop the `inboxNotifyCompanion` `SubKind`
  constructor (four kinds to three). Both re-proven: the session-model headline
  invariant `routeMode = rmIdentity => lostF = zfalse /\ misF = zfalse` holds,
  with the LOST/MISROUTED reachability goals D2/D3 still finding traces
  (non-vacuous) and D4 finding none; the per-kind CTL liveness holds for the
  three remaining kinds, with the pre-fix negative control still FALSE.
- **Add (wave B).** A static manager label on `/who`: read the agent identity
  (`resolve_agent_identity_from_disk`, DES-040), find its role in the ethos team
  YAML, follow the `reports_to` collaboration edge, and render `(reports to
  <role>)` on the agent's own row. No live session lookup, no `CLAUDE_PID`, no
  second TTY/KV/NATS subscription — it cannot break the way the companion did. A
  missing manager renders the row unchanged, silently.
  **SUPERSEDED by DES-076 (PL-1038).** This wave-B label shipped as a trailing
  `REPORTS` column showing an ethos *role* (`ceo`), which is not a
  biff-addressable identity and depended on ethos for the `/who` value. DES-076
  replaces it: `/who` shows the owning human's addressable identity via a
  runtime difference rule (standalone, ethos-optional), and the agent's ethos
  role(s) move to `/finger`. The companion *removal* above (and its model
  re-proof) stands unchanged.

**Alternatives rejected.** (1) Re-key the roster call on the declared caller
(DES-064's identity) and keep the companion — rejected: it preserves a second
TTY, KV row and NATS subscriptions for a presence-only label. (2) Shell to the
ethos CLI for the manager lookup — rejected: ethos needs `CLAUDE_PID` and
`tests/test_no_ethos_cli.py` forbids any ethos subprocess; the team YAML is read
directly with the existing `pyyaml` dependency.

**Consequences.** The unread status file always shows the agent;
`read_messages` has one format. The `prob_gate.py` session predicates track the
simplified invariant (`ttyalias`/`abind` lose the `KIND` factor; `dom(entries)`
becomes `entries`). Verified: `make check` green (2566 passed), `make
prob-session` green (193 states, 0 violations), and a signal-kill demo shows a
single-session lifecycle — exactly one session key across every biff state
file, no companion artifact at startup or after SIGTERM.

## DES-076: The biff Identity Model — Sources, Precedence, and the Addressable-Display Rule

> **Authorship identity: see DES-094 (2026-11-26).** This ADR remains the authority for display
> names. Keys and owner attestation decide authorship. See `docs/design/trust-model.md`.

**Date:** 2026-11-14
**Status:** SETTLED
**Topic:** The one place that states, precisely, where biff gets every name it
uses — for a session's own identity, for routing, and for display — and the rule
that governs which source a given surface may show.
**Consolidates (does not supersede):** DES-009 (identity is the GitHub login),
DES-040 (agent-first disk resolution), DES-053 (a bot's GitHub login is
rejected), DES-064 (caller identity is harness-declared). Those ADRs remain the
authority for their own mechanisms; this entry is the map that ties them into
one model and adds the identity source and display rule introduced by PL-1038.
**Supersedes:** the wave-B manager-label specifics of DES-075 (the ethos-role
`REPORTS` column), replaced by the `/who` MGR rule below. The companion removal
and model re-proof of DES-075 stand.
**Ticket:** PL-1038.

### The four identity sources

biff draws names from exactly four sources. Each has a different trust and
stability profile, and that is why precedence matters.

1. **Agent handle** — the ethos identity on disk (`.punt-labs/ethos/identities/
   <h>.yaml`, `resolve_agent_identity_from_disk`, DES-040). A team identity:
   stable, addressable, meaningful to other agents. Exists only for agents.
2. **GitHub login** — `gh api user` (DES-009). A human's team identity: stable
   across machines, addressable. Guarded by DES-053 — a login that matches a
   known `kind: agent` identity (a bot `GH_TOKEN` in a human's shell) is
   rejected, so a bot token never becomes a human's biff identity.
3. **git config `user.name`** — `git config user.name` for the repo
   (`git_user_name`, PL-1038). A local, addressable human identity, present on
   essentially every dev machine with no network and no `gh`. **The configured
   value, never the effective author:** a provisioned host exports
   `GIT_AUTHOR_NAME`/`GIT_COMMITTER_NAME` as the bot via
   `~/.punt-labs/git-identity.env`, but `git config user.name` stays the human.
   So `git var GIT_AUTHOR_IDENT` is contaminated and must not be used for
   identity; `git config user.name` is clean.
4. **OS user** — `getpass.getuser()`. A machine fact: who owns the process on
   this host. Not a team identity, not addressable, not stable across hosts. The
   last-resort floor only.

### Precedence, by question

Identity is resolved per *question*, not once globally (DES-064's distinction):

- **Who is the agent of this repo?** (the MCP server's own identity)
  `user_override → agent handle (disk) → GitHub login → OS user`
  (`resolve_config`, DES-040). The agent handle wins, which is why a `claude`
  session shows `claude`.
- **Who is the human running the CLI?** (`biff who`, `biff write`)
  `user_override → GitHub login → OS user` (`resolve_human_identity`, DES-009 +
  DES-053 guard). No agent step.
- **Which session, and which agent in it, is calling — per tool call?**
  Harness-declared, validated, never inferred (DES-064). Not drawn from the four
  sources above; it is the routing identity, carried on the call.

### The addressable-display rule (PL-1038)

Every name biff *displays* must be a biff-addressable identity — something a
teammate can `/write`. The OS user is never shown as a name in a roster; it is a
machine fact and belongs only in a diagnostic line (`/finger`'s `Launched by:`).

**`/who` MGR column** — the human who owns an agent, derived by a **difference
rule** from *that session's own* captured identity, stored on the row only as
its raw inputs. Each session records, at registration, its own
`git config user.name` (quote-stripped) and OS user — the owner's environment,
not the viewer's. `/who` renders each row from the row's own pair: for a row with
`kind == "agent"` and own identity `self = row.user`, MGR is the first of
`[row.owner_git, row.launched_by]` (the owner's `git config user.name` and OS
user, both captured at registration) that is non-empty, **addressable** (a valid
biff identity — no whitespace, so a git *full name* like `Jane Doe` is rejected),
and differs from `self` (case-insensitive). None qualify, or a non-agent
row → blank.
Deriving from the row's own captured identity — never the viewer's — is what
makes `/who` correct across hosts and owners: an agent another person launched on
another machine shows *their* name, because its row carries *their* git identity.
The difference test is self-filtering: on a provisioned host the bot's git-author
and `gh` login equal the agent identity and are skipped automatically; the human
(`git config user.name`) differs and wins. The OS-user floor fills only when it
too differs from the agent, so MGR never echoes the agent's own name. The MGR
string itself is computed at render time and persisted nowhere; only its raw
inputs (`owner_git` and `launched_by`, the owner's git name and OS user) live on
the row.

**`/finger`** — shows the process owner (`Launched by: <os-user>`, a machine
fact, always available standalone) and, when ethos team data resolves, the
agent's own role(s) as `Role:`/`Roles:` lines. Ethos is enrichment here and
nowhere else on the display path.

### Dependency rule

biff works **standalone**, is **better with ethos**, and **never depends solely
on ethos**. The `/who` MGR value comes from git/OS (standalone); ethos, when
present, only canonicalizes a found name to its formal team handle and supplies
the `/finger` role chain. No biff config key duplicates ethos's reporting model
(there is no `manager:`/`reports_to:` in `.punt-labs/biff/config.yaml`); MGR is
runtime-derived and persisted nowhere. The only identity field stored on the
session row for this is `launched_by` (the OS user), used solely for `/finger`.

### Why

The PL-1038 review found the shipped `REPORTS` column showing an ethos *role*
(`ceo`) — not addressable, and read as if the agent *were* the ceo. The root
cause was treating one source as canonical rather than asking what each surface
needs: a roster needs an addressable name; a diagnostic line can show a machine
fact; routing needs a harness-declared id. This ADR exists so the next change to
any identity-bearing surface starts from the whole model, not one scattered DES.

### Implementation

The who-am-I resolution layer lives in one module, `src/biff/identity.py`: the
four source helpers (`resolve_agent_identity_from_disk`, `get_github_identity`,
`git_user_name`, `get_os_user`), the two resolution chains (`resolve_human_identity`
for the CLI and `resolve_mcp_identity` for the agent), the `GitHubIdentity` and
`EthosIdentity` dataclasses, and the DES-053 bot-rejection guard. `config.py`
holds the config-file machinery (YAML, relay, peers, poll interval) and imports
identity from `identity.py`; the dependency points inward and `identity.py` never
imports `config.py`. This consolidation was behavior-preserving — the model
above did not change, only the physical location of the code realizing it.

## DES-077: A Stale `user:tty` Write Forwards to the User's Mailbox, Not Bounce

**Date:** 2026-11-15
**Status:** SETTLED
**Topic:** What `biff write user:tty` does when no session holds that tty — the
first user-facing slice of the CLI session-identity design.
**Related:** DES-048/DES-050 (route on the session identity; repo and org are
visibility, not routing coordinates — the principle this builds on), DES-064
(harness-declared caller identity), DES-035 (tty-name reservation and recycling).
Design doc: `docs/archive/pl-245-246-cli-session-identity.md` (removed 2026-11-26; in git history) §4 (the full named-session
model this slice begins).

**Context.** A `user:tty` address is a display alias resolved at send time. When
the holder's session restarts, the alias names nothing and `biff write` refused
with "No active session", forcing the sender to run `/who` and retype. On a
heavy multi-agent day this bounced repeatedly (tty5→tty7, tty19→tty29 within
hours).

**Decision.** When a `user:tty` names no live or dormant holder but the user is
known (has a session on record in a visible repo), the write is **forwarded to
that user's mailbox** — the same repo-scoped mailbox a bare-`user` write targets,
which `read_messages` already drains — and reported to the sender with a distinct
`forwarded` status and a notice naming the mailbox. A live holder of the alias
always wins. An unknown user still errors; a message is never delivered to a user
the sender did not name.

- **One resolver.** `resolve_write_target()` (`src/biff/server/tools/_session.py`)
  is the single resolution both the CLI (`commands/write.py`) and the MCP write
  tool (`server/tools/messaging.py`) call; the tool's former private
  `_resolve_recipient` is deleted. It returns a frozen `WriteTarget`
  (`relay_key`, `display`, `target_repo`, `forwarded`, `notice`).
- **The forward is repo-scoped.** The mailbox is per repo, and a recipient reads
  only the mailbox of a repo where they have a live session. So the forward's
  `target_repo` is chosen from the recipient's **live** sessions (preferring the
  sender's local repo when the recipient is live there, otherwise a deterministic
  pick among the repos where they are live), not from any stale row. Choosing by
  a stale local row or an arbitrary remote repo would report a successful forward
  to a mailbox nobody drains — the cross-repo silent-drop the local review and
  Qodo both caught before merge.
- **Structured delivery result.** `Courier.deliver` returns
  `Delivery(text, ok, parts)`; the sender-facing text is chosen on `delivery.ok`,
  not by matching a success string, so a failed send is never reported as a
  forward.

**Alternatives rejected.** (1) **Keep bouncing** — strictly safe but preserves
the restart problem the feature exists to remove. (2) **`@user/repo` addressing**
— makes repo a routing coordinate, which DES-048/DES-050 forbid; it also does not
help, since a user may have several sessions in one repo and a restart still
changes which. (3) **A forwarding pointer from the dead tty to a successor
session** — needs new durable per-tty state that must itself expire, and must
pick one successor when the user has several; the mailbox gives a defined outcome
(whichever of the user's sessions reads first) with no new store.

**Relationship to the formal model.** `docs/specs/session-model.tex` models a stale
alias as either stranding (`DeliverAliasLost`, `lostF` latches, under `rmAlias`)
or, under identity routing, declining to send. The forward is a **third**
outcome that file does not yet model. It is deliberately not bolted onto
`session-model.tex`: the full CLI-session lifecycle (live/dormant/ended, the
per-repo pointer, `new`/`use`/`end`, and this forward as a `SendStaleToMailbox`
operation) is specified for a **new** `docs/specs/cli-session.tex` with its own eight
invariants (design doc §5), to be formalized with `fuzz`/ProB before the
named-session state-machine code lands. Until that spec exists, this entry is the
record that the shipped forward diverges from `session-model.tex`'s stale-alias
outcomes by design, and the gap is tracked to `cli-session.tex`.

**Scope.** This ships the stale-tty forward only. The named CLI session store,
the `-s`/`BIFF_SESSION` attach, the `session new|ls|use|end` verbs, the per-repo
current-session pointer, and the plan-gate keying all follow on the same design
(`docs/archive/pl-245-246-cli-session-identity.md` (removed 2026-11-26; in git history) §3, §6), in later changes.

**Consequences.** A send to a restarted teammate's old `user:tty` reaches them
instead of bouncing; the sender is told it went to the mailbox, not the exact
session. The resolver is shared, so the CLI and MCP write paths cannot drift.
Verified: `make check` green; TDD red→green for same-repo forward, cross-repo
repo selection, live-holder precedence, and failed-delivery reporting.

---

## DES-078: Adopt the Shared Python Ratchets

**Context.** Biff's OO ratchet targets were stubs. The shared
[`punt-oo-ratchet`](https://github.com/punt-labs/python-oo-ratchet) package
enforces OO metrics, coupling/cohesion, and suppression counts.

**Decision.** Pin the PyPI release to 0.4.0 in the uv dev dependency group
and lock it in `uv.lock`.
Seed and track all three baselines for `src/biff/`. CI compares PRs with their
merge base and checks pushes to `main` against its pre-push tip so a push
containing several commits checks the whole change. CI does not write baselines.

**Alternatives.** Vendoring the ratchets would duplicate code and fixes across
repos. The PyPI release replaces the Git source now that a published package
is available.

**Outcome.** `make check` and CI enforce the shared gates without adding a
runtime dependency to Biff's wheel. Contributors refresh the committed
baselines using `make update-oo update-coupling update-suppressions`.

**0.3.0 update.** The audited OO refresh across all baselined files adopts
code-only module sizes and excludes exceptions, enums, and dataclasses from
the class count. The default fan-out limit increases from 7 to 10, retaining
the CLI limit of 15. Suppression waivers stop applying once merged.

**0.4.0 design shadow.** Declare responsibility layers for all current modules:
entry for CLI, hooks and MCP boundaries; adapters for concrete filesystem,
process and NATS integrations; application for command and session orchestration;
domain for values, policies and pure transformations. Package location alone
does not determine responsibility: `server.tools._presence` is a domain routing
policy, while `talk_state` publishes through NATS and belongs to application.
`CallerPolicy` reads process environment and raises transport/CLI errors, so
it stays at entry rather than becoming a domain value like `CallerIdentity`.

The alternative, layering whole packages without exceptions, would misclassify
these boundaries. Existing layer-import and domain-I/O findings remain visible;
they are not hidden by changing a module's declared responsibility.

`make design-shadow` passes `DESIGN_BASE` (default `origin/main`) to the published
CLI, which computes the merge-base internally. PR CI appends its output to the
job summary even after an earlier gate fails. The reporting step, its verdict
and input errors never gate CI. The previously empty `make report` now runs a
non-failing full design scan; neither report is part of `make check`.
OO, coupling and suppression gates retain their policies and baselines.
The outcome is an advisory architecture inventory and comparison, not a new
design gate. Unmatched future modules remain advisory `unlayered-module`
findings until a maintainer assigns their responsibility.

**0.5.0 update.** The four fixed layers above are replaced by the DES-088
package layers, declared in `[tool.oo-ratchet.layers.<name>]` tables. The
advisory design check reads the same tables, and the gating `oo-ratchet layers`
check is wired into `make check` and CI (DES-088).

---

## DES-079: Share Diagnostics and Keep Usage Local

**Decision.** Configure Biff's CLI, MCP transports, hooks, and detached cleanup
through `punt-observe`. Keep diagnostics in its private redacted rotating sink.
Record only versioned, allowlisted CLI and MCP usage in a separate local
SQLite store with 90-day retention, off switches, and no network exporter.

**Alternatives.** Biff-owned log handlers duplicate rotation and privacy
logic. Shell stderr redirects create a second unbounded sink. Collecting
raw invocations or sending usage off-machine is not needed to count usage.

**Outcome.** Hook and MCP diagnostics no longer depend on a host retaining
stderr. Usage-store failure does not fail tool calls.

---

## DES-080: Publish Tool List Changes to Modern MCP Subscribers

**Decision.** Attach a local MCP SDK subscription bus to
`subscriptions/listen` for MCP 2026-07-28. The existing description-change
gate publishes to it from both tool handlers and the background poller.
Only handshake-era sessions participate in the notification and pending-retry
behavior modeled in DES-061 and `docs/specs/notification.tex`.

**Alternatives.** Standalone notifications have no channel in MCP 2026-07-28.
Rejecting discovery cannot force a handshake on the same connection: the
transport selects the protocol before dispatching discovery.

**Outcome.** Modern clients that opt in receive tool list changes while idle
and re-list tools when reconnecting because the stream does not replay changes.
Handshake clients continue to receive the standalone notification. The poller
does not inherit request context, even when the first tool call starts it.

---

## DES-081: Explicit Process Caller for Unstamped Stdio Harnesses

**Decision.** Explicit `biff mcp --user <handle>` opts a single-session stdio process
into a fixed caller built once from the validated startup
`CLAUDE_CODE_SESSION_ID` and the resolved biff user as `agent_id`. Both fields
pass `CallerIdentity.from_wire`. An absent or empty session ID gets a fresh
UUID; malformed nonempty session IDs and invalid user handles fail launch.
The same caller session registers startup presence
and routes unstamped calls, even if the environment subsequently changes.

**Boundary.** This narrowly amends DES-064 for harnesses such as Devin that
cannot stamp tool arguments. The default is off, HTTP does not expose the
behavior, explicit caller stamps retain precedence, and malformed stamps are
always refused. This declares routing identity; it is not authentication.

**Delivery.** The Devin launcher supplies a session ID and explicit user.
It requires installed biff 1.24.0 or newer, otherwise requests
`punt-biff>=1.24.0` through uv. Unit middleware and factory checks plus
RecordingClient integration tests cover refusal without opt-in and
who/write/read round trips on the startup presence session with opt-in.

---

## DES-082: A Forward to an Ended Named Session Goes to the Repo It Ran In

**Date:** 2026-11-21
**Status:** SETTLED
**Topic:** Which repo mailbox DES-077's forward targets when the named
session has ended.
**Related:** DES-077 (the forward this corrects), DES-020 (wtmp).

**Context.** DES-077 chose the forward's repo from the recipient's current
session rows, preferring live repos, then the first by name. An ended named
session leaves no row, so its repo was unknown. A message to
`devin:vox-qa-proxy`, which ran in `punt-labs/vox`, was forwarded to
`punt-labs/biff`, where the same user also had a session. The sender saw a
successful forward, and `biff read` in vox showed nothing.

**Decision.** When no session holds `user:tty`, look the name up in the
recipient's wtmp across every repo (`Relay.last_session_repo`). The name matches the session's routing id or tty name, and stream order picks
the most recent event. When that event is in a visible repo, forward to the user mailbox
in that repo. Otherwise keep DES-077's choice. The notice names the repo.
`WriteRouter.find()` fetches the sessions and history; the pure
`WriteRouter.resolve()` still makes the decision for both the CLI and MCP
`write`.

**Alternatives.** (1) **Publish to every repo the user is in.**
The user would read the message once per repo. (2) **Keep the ended name's
repo in the session KV.** That adds a second store with its own expiry,
while wtmp already keeps 30 days of named-session history with the repo.

**Outcome.** A message to an ended named session reaches the user's
next `read` in the repo that session ran in. The lookup reads only the
recipient's wtmp subjects, and only on the forward path. A name older than
wtmp's 30-day window falls back to DES-077's choice.

The lookup trusts wtmp events as the session registry already is trusted:
any holder of the team token can publish to every subject, including a
user's mailbox in any repo, so a forged event grants nothing a direct
publish does not. Ordering by stream sequence keeps a forged future
timestamp from overriding a later real event.

---

## DES-084: A Bare `user` Write Goes to the Repo Where the Recipient Reads

**Date:** 2026-11-22
**Status:** SETTLED
**Topic:** Which repo mailbox a bare-`user` write targets.
**Related:** DES-077 (the forward's repo choice this reuses), DES-082, DES-030.

**Context.** A bare `biff write devin` published to the sender's own repo
mailbox. The AWS agent, working in `punt-labs/aws`, sent `devin` a role ARN
that landed in `biff.punt-labs__aws.inbox.devin`; `devin` reads from
`punt-labs/punt-labs` and polled `biff read` for 40 minutes without seeing it.
DES-077 already chose a forwarded write's repo from where the recipient is
present; the bare write, the commoner case, never did. A second gap: with no
live session the choice fell to the first repo by name. A CLI user is live
only while a command runs, so that picked `punt-labs/biff` over the repo
`devin` had used minutes earlier.

**Decision.** `WriteRouter.find()` fetches the visible sessions for every
write. `Presence.mailbox_repo()` picks one repo for the bare write and the
DES-077 forward alike: the sender's repo when the recipient is present there, otherwise a repo
where they are live, otherwise one where they have any session. Among
candidates outside the local repo, the latest `last_tool_at` wins, ties by
name. A recipient with no session in any visible repo keeps the sender's
mailbox, so offline mail still works.

**Alternatives.** (1) **Read every visible repo's mailbox on `read`.** Many
repos, many fetches per poll, and a user reading in two repos would race.
(2) **Publish to every repo the user is in.** The user reads it once per repo.

**Outcome.** A bare write reaches the recipient's next `read` in the repo they
work in. The MCP and CLI `write` share `WriteRouter`, so both change.

---

## DES-083: Durable Outcomes and Bounded Connection Diagnostics

**Superseded:** the allowlisted uvicorn handler and the HTTP shutdown events were deleted with `biff serve` (PR 699, PL-1670 part 3); see DES-103.

**Decision.** Keep operational diagnostics in the private `punt-observe`
`biff.log` sink (DES-079). `server/transport_runtime.py` binds resolved
configuration to transport caller policy and installs an allowlisted uvicorn
handler for HTTP shutdown start and completion. It copies fixed event labels,
not uvicorn arguments or exception content, into the biff logger while retaining
uvicorn's stderr routing and signal handling.

`_enablement_artifacts.py` owns marker, guide, and ignore-file writes and emits
one INFO changed/unchanged outcome with fixed artifact labels after each
completed enablement operation. Marker accounting examines the directory entry
without following symlinks: replacing a symlink on enable or removing a
dangling symlink on disable is a change. `_nats_connection.py` owns shared
session/name bucket lifetime settings and connection-attempt diagnostics. It logs
an outage's first error at INFO, demotes repeats to DEBUG, and records an INFO
recovery or terminal summary with a failure count and exception class. Recovery
and termination reset the episode counter. Relay generation guards continue to
exclude callbacks from superseded clients.

`nats_connection.py` is separate: `NatsSupport` extends that setup with the inbox
wake poke, which logs through `RelayLog` (the episode log of `failure_log.py`).
A relay outage logs a WARNING when it starts, a WARNING reminder every 10 minutes
of further failed pokes, and a WARNING on recovery; a code bug logs at ERROR.

**Alternatives.** Relying on stderr loses durable CLI outcomes and uvicorn
shutdown events because uvicorn does not propagate to biff's root sinks.
Forwarding every uvicorn record risks recording request content. Logging every
relay retry at INFO floods the durable log; dropping failures entirely loses
onset and recovery evidence. Keeping these responsibilities in the existing
orchestration modules increases module size and coupling instead of giving
artifact writes and connection setup explicit boundaries.

**Outcome.** Enable/disable and graceful HTTP shutdown are observable after the
process exits. Relay outages retain bounded, useful diagnostics without changing
retry behavior. Durable records use fixed operations, reasons, counts, and
exception classes, never logins, repository names, checkout paths, payloads,
exception text, or tracebacks. Caplog and durable-file tests cover the outcomes,
symlink accounting, retry episodes, and HTTP lifecycle forwarding. The module
boundaries keep the OO and coupling ratchets green without waivers.

## DES-085: Durable Git Hook CLI Failures

**Decision.** The root Typer group uses `HookAwareCli` to record unexpected
exceptions when the selected command is `hook`, then re-raises the original
exception. The fixed `hook_cli_failed` reason covers the hook CLI invocation,
including root callback setup after command selection; it does not assert that
a handler ran. The record contains only the exception class and the innermost
Biff module/function/line, using `ForegroundHook.failure_location`.
Click usage errors, intentional exits, and aborts remain unlogged.

**Alternatives.** The lightweight `biff-hook` foreground boundary does not run
for the `biff hook git` commands deployed by `biff enable`. Wrapping each Git
handler duplicates outcome policy. A root command boundary retains CLI faults
without changing handler code or the deployed shell hooks' fail-open behavior.

**Outcome.** Unexpected Git hook CLI failures leave one private durable ERROR
without payload, exception message, or traceback. Non-hook commands retain their
existing diagnostics. Unit tests cover propagation and intentional exits;
durable-file tests exercise each deployed Git command and disabled-repo silence.

## DES-086: Stdio MCP Completion Uses the Transport Event Allowlist

**Superseded:** `McpLifecycleHandler` and the uvicorn allowlist were deleted with `biff serve`; `stdio_lifecycle()` logs the same stdio completion line directly (PR 699, PL-1670 part 3); see DES-103.

**Decision.** Generalize the HTTP lifecycle handler to `McpLifecycleHandler`.
Its stdio context reports a fixed internal transport-return event through the
same allowlist and durable logger used for uvicorn shutdown events. Emit it only
after `server.run(transport="stdio")` returns normally, not from a `finally`
block. No exception handling, signal behavior, or relay cleanup changes.

**Alternatives.** Relay disconnect does not establish MCP transport completion.
A second stop logger in the CLI would duplicate transport outcome policy.
Logging from unconditional cleanup would incorrectly report crashes as completed.

**Outcome.** Closing stdio cleanly produces one INFO
`stdio MCP shutdown outcome=completed` record without paths or payloads.
Exceptions continue to propagate without a completed outcome. HTTP retains its
existing started/completed records and uvicorn stderr routing.

## DES-087: Channels Are the Claude Code Plugin's Last Mile

> **Superseded in part.** Biff dropped [Codex support](docs/design/biffd.md#harness-adapters).
> References to Codex channel compatibility below are historical.

**Status.** Accepted; shipped in biff 1.25.0 (2026-11-25). Full design, evidence,
reviews and plan: `docs/design/design-channels.md`.

> **Amended by DES-094 (2026-11-26).** Message bodies in channel events come only
> with wave (c) of DES-094. Until then summary-only stands.

**Context.** Biff itself (the relay, the `biff` CLI, `biff mcp`) already
receives arrivals in real time: NATS pushes to the server and the CLI
(DES-062). What varies is the last mile from biff to the model, and that
belongs to each plugin: Claude Code, Devin, opencode, possibly codex, and pi
(which uses the CLI). This decision covers the Claude Code plugin's last mile.

**Decision.** In the Claude Code plugin, channels are always on.
`plugin.json` sets `BIFF_CHANNEL_MODE=1` in the `tty` server's `env`; that is
part of the plugin's definition, never a user setting. In that mode
`biff mcp` advertises `experimental["claude/channel"]`, serves stdio on the
SDK's handshake-only loop through `serve_channel_stdio()`, and sends each
arrival summary as a `notifications/claude/channel` event. Every other caller
of `biff mcp` is unchanged.

Biff produces arrival summaries when the relay pushes a change: new mail (by
inbox sequence number), a new wall, a new talk invite, or a new message in an
accepted talk. Summaries carry no bodies and name the tool to call (DES-093
removed their trust labels); any plugin can carry them. The Claude Code
channel sender keeps a last-sent record per kind, advanced only after a send
completes, and is rate limited by fixed constants.

When a channel gate it can see is closed, the plugin's SessionStart hook warns
the user and the model that channels are not live and tells them to poll with
`/biff:read 2m`. A gate warns the user only on knowledge: server-managed settings outrank every
local source and a hook cannot see them, so a local allowlist miss or a
non-true `channelsEnabled` is only a model-only note that channels may be off.
The poll command names the loaded plugin variant, and a saved poll cadence does
not silence the warning. `biff doctor`, run on demand, checks end to end by asking
each running session over the relay to send a check event with a one-time
token for the model to return through `channel_ack`, and names the gate to
open. Polling, including the `unread-nudge` hook, stays dormant until the
user starts it.

Biff does no background or scheduled work except connection liveness
(keepalive and wedge detection) and the deferred send of one arrival the rate
limit held back: at most one `call_later` at a time, armed only while an
arrival is held and ending when none is, never recurring. Each firing, per
held kind, sends it, drops it because nothing is owed, releases it with its
record unchanged because mesg is off or the client is not initialised, or
times out (re-armed once; a second timeout drops that kind alone). A send that
empties the held set cancels the timer (`docs/specs/notification.tex`, Channel
Delivery). The poller's wall-countdown, invite-expiry and unread-backstop jobs
and the 2-second sentinel reaper are removed. Operator ruling (2026-11-23): the
server may keep exactly (a) connection liveness, being the NATS 5-second
subscription check, the local relay's 60-second watch check (tracked on elapsed
time, so steady wakes cannot starve it; it verifies the watch's threads, the
directory's device and inode, and a canary entry that an event must report (the
canary lives in a per-process directory under biff's private per-user state
(`watch-canaries`, mode 0700, owned by the user), never inside a watched directory
and never in a shared one, so starting, checking or closing a watch wakes no
other session; a root that is a link, foreign or open to others is refused with a
warning and a random exclusive temp directory is used; a signal exit leaves the
probe behind and the next start reclaims dead processes' probes without following
links), and
rebuilds the watch, logging onset and recovery) and the session heartbeat (60 seconds, which also carries the
throttled org-repo refresh and keeps the session alive in the relay), and (b)
one-shot deadline wakes armed only while something with an expiry is displayed:
the earliest displayed wall `expires_at` and the earliest held talk invite
arrival plus its TTL, so an expired wall or invite clears with no other event, and one armed only while
a tool-list notification is owed, at the end of the link's back-off.
No other cadence is allowed. Shutdown sentinels are reaped at start and on every
poller wake, and a watch on the sentinel directory wakes it. A poller
that dies is restarted with a backoff and an ERROR log each time. Push is the
detection path for arrivals, and a relay reconnect (`NatsRelay._on_reconnect`) re-runs the summarizer to catch
mail that core NATS did not replay. Mail is ordered by `inbox_high_water`
(never used as a count), talk arrivals by monotonic `TalkState` counters, and
the doctor acknowledgement travels over the relay, not a local file.

**Why the plugin turns channels on.** Registering as a channel needs the
handshake-only loop, which only Claude Code needs; making it the default for
every stdio caller would push it onto Devin, opencode and codex. An
environment variable, not a flag, because biff 1.24.2 exits 2 on an unknown
option.

**Why the warning and the doctor check.** Claude Code 2.1.330 declares no
channel capability and acknowledges no event, so biff can only read the gates
it can see at start-up, or prove the channel with a round trip on demand.

**Why handshake-only.** Claude Code opens with a 2026-07-28 `server/discover`
probe and does not register a 2026-07-28 server as a channel. The dual-era
loop answers the probe and then refuses `initialize`; the handshake-only loop
refuses the probe and accepts `initialize`.

**Alternatives.** Channel mode as the default for every stdio caller; a
`--channels` flag; automatic fallback chosen by a session-start check; both
paths in every session; polling removed entirely; a user-set
`MCP_PROTOCOL_NEGOTIATION=legacy`; emitting from description changes; owed
flags flushed during `initialize`; count-based mail detection; bodies in
summaries; invite summaries that say to accept; no rate limit. Each is
rejected in the design document.

**Mechanism (channel mode).** `ChannelServer.serve_channel_stdio()`, in
`server/channel_server.py`, copies `serve_loop`'s body (a `JSONRPCDispatcher`, a
`Connection.for_loop`, a `ServerRunner`) so that it can wrap both stream ends,
and closes the write stream itself on exit, even if the connection cleanup
raises. It lives there rather than in `server/entrypoints.py` so that module's
OO and coupling baselines do not regress (DES-088's ratchets). A transport crash
(stdin `OSError`, broken stdout) is logged with its traceback before it
propagates. The `server/discover` probe goes to the runner, which answers -32601
at a handshake version; any other request carrying the 2026-07-28 envelope is
refused with -32600, logged once per distinct method. Observed on Claude Code
2.1.330 (PL-1348): the probe fails, `initialize` succeeds at 2025-11-25, and
both launch orders work.

The SDK's dispatcher swallows a write onto a closed stream and, after client
end of input, drops writes without touching the stream until its handlers
finish. So `ChannelLink` (owned by `ChannelServer.channel_link`) wraps the write
stream (`ObservedWriteStream`, which records a failed write) and the read
stream (`ObservedReadStream`, which closes the link when client input ends).
`ChannelLink.send` writes a `notifications/claude/channel` frame to the
`ObservedWriteStream` directly, bounded by a timeout; a normal return means the
frame was handed to the stdout writer task, not that the client read it. It
raises `ChannelUnavailableError` on a closed link. The emitter advances its
last-sent record when the event is handed to the writer; a write that then
fails means the single client connection is dead, and the next session starts
from current state, so that event is not resent.

`biff mcp` takes `BIFF_CHANNEL_MODE` from the environment first thing, before
the config load, so that load's git subprocesses never inherit it. A notify
owes its debt before its first await, so a cancellation at the subscription-bus
checkpoint or in the middle of the send leaves it owed.

In channel mode `_HandshakeDelivery.serve_single_connection(link)` makes every
tool-list send consult the link, in the standalone path and in the in-request
path. A send that timed out, failed, or was dropped by the SDK keeps the stored
session and stays owed. The poller retries owed notifications (`flush_owed`) on
every iteration of its loop, outside the tick-work gate, backing off
`CHANNEL_BACKOFF` (30 s) after a failure so a client that stopped reading does
not stall every pass for the 3 s send timeout. The poller has no fixed cadence, so the
retry runs on every wake: an arrival, the 5 s NATS subscription check, the 60 s
local watch-liveness check, a deadline wake, and a one-shot wake the poller arms
only while a notification is owed, at the moment the link's `CHANNEL_BACKOFF`
ends or, while no session is captured, when the handshake window ends,
whichever is later, and re-armed only when that moment changes. A tool call
that leaves a debt wakes the poller so it can arm that wake. Nothing is armed
when nothing is owed. A retry is therefore late by at most the back-off, not
lost, and not by up to 60 s on a quiet local relay.

If the poller dies, the supervisor in `server/app.py` restarts it after a capped
backoff counted over the deaths in a row (`PollerHealth` in
`server/poller_health.py`). A poller that completes a pass including a liveness
check ends the count; a death before that counts, however long the run. From the
`_POLLER_DEGRADED_AFTER`-th death on, and whenever a restart itself raises, the
`read_messages` description carries a "notifications stopped" prefix that every
refresh renders, and it is removed only when a restarted poller completes such a
pass. A health check that raises is logged by the watch's episode log and
rebuilds the watch; it does not end the poller.

`EpisodeLog` (`src/biff/failure_log.py`, kernel layer, shared by the server and
any relay or watcher code) keeps repeated failures readable without hiding a
bug, because biff's log keeps INFO and above. A failure of a transport type (`TimeoutError`,
`OSError`, the anyio closed/broken errors, `ChannelUnavailableError`; the poller
adds every `nats.errors.Error`: `RELAY_ERRORS` in `src/biff/relay_errors.py`)
latches per (label, type): one WARNING with the cause and traceback when the
episode opens, a WARNING every 10 minutes while it stays open, DEBUG in between,
and one WARNING when the label next succeeds. Any other exception is a code bug:
it logs at ERROR with its traceback, once per distinct type, and again at ERROR
every 10 minutes while it lasts, whatever episodes are open. A channel-mode
retry with no handshake session is a failure of the same kind, opened only after
`HANDSHAKE_WINDOW` (30 s) from when the link was created (before any startup
notification can run, attached stream or not), so the normal start-up order
(a notify before the stream attaches or before `initialize`) logs nothing. The poller uses
`RelayLog` (`EpisodeLog` with `RELAY_ERRORS`).

What changes outside channel mode (HTTP, `--user` stdio, opencode, codex, the
CLI) is small: the loop, the capabilities and the 2026-07-28 subscriptions are
unchanged, and a failed tool-list send still clears the stored session and sets
the debt. A tool call cancelled in the middle of its in-request notification now
leaves the debt owed (the flag is set before the send, as the standalone path
already did). A failing poller tick also logs a WARNING (or an ERROR for a code
bug) once per episode, besides its DEBUG traceback. A handshake session that
cannot be read is logged. `docs/specs/notification.tex` is unchanged by this step; its
send-failure transitions describe the default.

**Server side of the doctor's channel check (PL-1365).** A session's server
subscribes to a core-NATS subject keyed on its `user:tty`
(`<prefix>.channel.check.<user>:<tty>`; its third token keeps it out of the
inbox stream) and rebinds it with the other always-on subscriptions. A request
carries a fresh inbox name; anything else (not JSON, no reply, a reply that is
not an inbox name) is dropped, so a forged request cannot aim the
acknowledgement at another subject. The server accepts at most one request a
minute, per session, on the emitter's injected clock; a refused request does
not extend the window. An accepted request makes a token (`secrets.token_hex(16)`)
and owes one event (`kind=channel_check`) that waits for the client to be
initialised like any other, takes no rate-window slot and is not retried. The
`channel_ack` tool spends the pending token once with `hmac.compare_digest`;
a wrong or repeated token changes nothing and says so. Over NATS a match
publishes `{session_key, token}` to the reply subject; on the local relay, one
machine, it writes `channel_checked_at` to the per-session unread file, which
every later rewrite of that file keeps. The model is `docs/specs/channel-check.tex`
(fuzz-checked, ProB-exhausted at 1177 states with the once-a-minute bound as an
invariant). The doctor's client side (send the request, wait 30 seconds,
print) is separate: `NatsRelay.request_channel_check` is the call it makes.

**Supersedes.** The "Future: Channels" sections of DES-036 and DES-038.
**Amends.** DES-080, for the Claude Code plugin only; DES-061's rule that a
failed send clears the stored session, in channel mode; DES-038's always-on
`unread-nudge` hook, now on only while polling; DES-062's unread backstop and
the poller's wall-countdown and invite-expiry jobs, removed. DES-063's
`.envrc` deviation gains a guard test.

## DES-088: Package Structure — Layers, a Plugin Contract, and Room for biffd

> **Superseded in part.** Biff dropped [Codex support](docs/design/biffd.md#harness-adapters).
> References to Codex plugin configuration and delivery below are historical.

**Status.** Ratified by the operator, 2026-11-22. Amended by DES-109, which
replaces the thirteen layers with a component x ring grid. Full standard:
`docs/design/package-structure.md`.

> biffd's design is DES-095 and `docs/design/biffd.md`.

**Decision.** `src/biff/` is organized into layered packages, bottom up:
`kernel`, `wire`, `engine`, `render`, `commands`, `server`, `plugins`
(the contract), `service`, `plugins/<tool>` (one Python adapter per AI tool),
and `cli`. A package imports only from the packages below it. Code that exists
for one AI tool lives in that tool's adapter, reached through
`plugins/contract.py` (`Installer`, `SessionStart`) and a registry that `cli`
fills at startup and hands to `service`. `DeliverySink` and the arrival summary
live in `engine`, which calls them; `cli` passes each adapter's sink to the
engine at startup, so the engine never imports `plugins`. A tool's own console
script (Claude Code's `biff-hook`) lives in its adapter and needs no registry.
Python adapters are distinct from each
tool's shipped plugin (the repo-root `plugin/` directory for Claude Code).
Four rules keep a future `biffd` daemon (PL-225) an extraction rather than a
rewrite: after process startup, entry points reach the engine only through
`commands`,
arrivals leave through `DeliverySink`, `wire` types stay plain data, and the
engine holds no per-tool state.

**Enforcement.** `oo-ratchet layers src/biff` (punt-oo-ratchet 0.5.0) runs in
`make check` as `make check-layers`, and in the CI lint workflow, against
`.oo-layers-baseline.json`, a baseline of known violations that only shrinks
(`make update-layers`), as in Lux (`lux/tools/layer_contract.py`). The layers
are declared in `pyproject.toml` under `[tool.oo-ratchet.layers.<name>]`. The
count was 25 violating imports on `968e4c5` and is 19 on `a924a7b`, when the
gate was adopted; direct engine imports from entry points (41 on `968e4c5`)
are reported separately and do not gate.

**Why.** Biff serves Claude Code, Devin, opencode, codex and pi. About a tenth
of its lines exist only for Claude Code and sit beside the shared engine;
`biffd` (R-D.1 to R-D.8) needs the engine separable from its entry points.
Lux's platform package standard (`target.md`) is the org precedent.

**Alternatives.** No per-tool package, following Lux, which treats its plugin
as a distribution channel: rejected because biff carries real per-tool Python
code (Claude Code hooks and installers, codex config and queue delivery). An
interface written only when a second adapter exists: rejected because the
other tools' support cannot be built without it; the contract is derived from
Claude Code's code and `research/harness-compatibility.md`. Designing `biffd`'s
`daemon` and `client` packages now: deferred to `biffd`'s own design.

**Migration.** Add the checker and baseline; move the Claude Code modules into
`plugins/claude_code/` as a behavior-neutral step; add the contract together
with the Claude Code adapter and its callers (`biff enable` and `biff doctor`
through `Installer`), never as an unused interface; move one package per PR
after that, each lowering the count. New modules go in their target package from
the start.

## DES-089: Advisory Agent Edit Checks and Blocking Delivery Gates

**Decision.** Adopt Ethos DES-085 (the upstream agent-check design, not Biff
DES-085) through the project-default `biff` check set. Regenerate agent files
with Ethos rather than editing generated hooks. Ruff lint/format and ShellCheck
provide advisory file-local edit feedback within 10 seconds per check.
Staged Python and shell files receive blocking lint/format checks; source and
baseline changes trigger the existing project-aware OO, coupling, and suppression
ratchets. Changes to the embedded Devin hook run `make lint` at commit so its
extracted shell command also receives ShellCheck validation. Ethos rejects
matched staged paths with unstaged changes before running commit checks.

The full `make check` remains blocking at handoff, with a five-minute budget.
Markdownlint stays there because the Node installation depends on nvm and its
availability on the harness hook PATH is not established.

**Alternatives.** Running the full gate after every edit blocks intentional
multi-file intermediate states and repeatedly pays repository-wide test costs.
File-local type checks do not replace project-wide mypy/pyright. Passing the
JSON hook file directly to ShellCheck would not check its embedded command.

**Outcome.** The old inline hook measured 69.532 seconds median across three
runs; the advisory hook measured 0.027 seconds across five cache-cleared runs
on the same Python file. The full gate measured 68.145 seconds and remains a
delivery requirement. Generated hooks invoke `ethos hook post-edit` with a
70-second harness timeout. Git and harness integration still require the new
Ethos binary and installed hook shims; policy files alone do not install them.

## DES-090: The Local Relay Is the Default; Demo and NATS Relays Are Opt-In

**Date:** 2026-11-22
**Status:** SETTLED; item 3 (relay location) superseded by DES-091
**Topic:** Which relay a repo uses when none is configured, how a relay is
chosen in `config.yaml`, and where the local relay keeps its files
**Supersedes:** the demo-relay default in DES-037 (the "demo relay + bundled
creds" fallback for an absent `relay` section) and in INS-007's "Demo Relay
Default"
**Related:** DES-037 (zero-config), DES-059 (self-hosted relay image), DES-038
(three-layer delivery), DES-054 (repo common root), DES-088 (package layers)

### Problem

Most users first need their own agents on one machine to see and message each
other, mainly under opencode, pi, Devin and other harnesses. DES-037 made a
repo with no relay configured connect to the public demo NATS relay
(`tls://connect.ngs.global`). That sent every new user's presence through a
public relay, using credentials bundled in the package, before the user had
chosen anything. The local filesystem relay (`LocalRelay`) already did the
single-machine job, but it was reachable only through the empty-string trick
`relay: url: ""` (or `--relay-url ""`), and it kept its files in
`/tmp/biff/<directory-name>/`, which a reboot clears and which every repo with
the same directory name shares.

### Decision

**1. No relay configured means the local relay.** `config.py` leaves
`relay_url` unset when neither `config.yaml` nor `config.local.yaml` names a
relay, and `RelaySelector` turns an unset URL into `LocalRelay`. The fallback
that filled in the demo URL is gone. The CLI (`cli_session_host`) opens the
relay the same selector chooses; it used to refuse to run without a NATS URL.
`biff doctor` resolves the directory exactly as the server does, prints it with
the reason (slug, URL hash or no remote) and probes it (create, write, remove a
file); `biff status` prints `relay: local (<dir>)` and the directory in its
JSON.

**2. A relay is chosen with `relay.type`, per file.**

```yaml
relay:
  type: local   # the default: no network, no credentials
```

```yaml
relay:
  type: demo    # the shared public NATS relay, bundled credentials
```

```yaml
relay:
  type: nats    # your own NATS server: the Docker image (DES-059) or any other
  url: tls://relay.example.com:4222
```

A `relay` section with only `url` still means `nats`, so every existing
explicit relay URL behaves as before; `url: ""` still selects the local relay.
The relay is decided per config file, not by a key-by-key merge: the
highest-precedence file that sets `type` or `url` decides which relay it is.
Credentials and `tls_handshake_first` come from that file or one above it, so a
personal token applies to a committed relay and a committed token never follows
a personal relay. A personal `url` (no `type`) therefore beats a committed
`type: demo`; a personal `url: ""` gives the local relay; a personal
`type: local` beats a committed `url`.

The relay section fails loudly, naming the file: `relay` not a mapping, `url`
not a string, an unknown key, `tls_handshake_first` or `allow_env_override` not
a real bool, a top-level `relays:`, an unknown `type`, `type: nats` without a
`url`, and `type: local` or `type: demo` combined in one file with `url` or any
credential. `type: demo` is also refused with `tls_handshake_first`, and
credentials that reach a demo or local relay by layering are refused too: the
user's own credentials must never go to the public demo relay. The option
`tls_handshake_first` applies to `nats` only. The `BIFF_RELAY_*` environment
overrides are unchanged, including the gate that a committed `relay` section
(now a `type` or a `url`) closes them unless it sets `allow_env_override: true`.
The `biff_relay` MCP tool writes an explicit `type` and gained `relay_type`
(`local`, `demo`, `nats`); its existing arguments still work.

**3. The local relay lives in `~/.punt-labs/biff/relay/<repo-key>/`, private to
the user.** The relay root and each repo directory are created `0700` (existing
ones are tightened), and message, session, wall, lock and hint files are
`0600`. `<repo-key>` is built so that one repo is one directory and two repos
are never one:

- A repo with a remote (`origin`, or the only remote) is keyed by the remote's
  normalized identity: lowercase host plus lowercase `owner/repo`, with the
  trailing `/` and `.git` stripped, so ssh and https forms agree. The key is a
  readable sanitized slug of the identity plus `-` plus the first 8 hex of its
  sha256, so `owner/my.repo` and `owner/my-repo`, or the same `owner/repo` on
  GitHub and GitLab, get different directories.
- A remote that does not parse to `owner/repo` (a GitLab subgroup) is keyed
  `remote-` plus the hash of its normalized URL, so its clones still share.
  A non-default port (not 22, 80, 443 or 9418) is part of the identity, and a
  bracketed IPv6 host is a host. A filesystem remote (a path, a relative path,
  or a `file://` URL) is keyed `remote-` plus the hash of the absolute path it
  opens, resolved from the common root with case kept and `/.git` folded into
  its checkout. Only the repository's own git config (including files it
  includes) names the remote, never the user's global config.
- A repo with no remote is keyed by the common root's name plus a hash of the
  common root's resolved path, so a linked worktree shares its main checkout.

`repo_name`, which namespaces NATS, is unchanged: this key is for the local
relay only. The `--prefix` option of `biff mcp` and `biff serve` is removed;
`--data-dir` still overrides the directory.

### Why this location

| Option | Durable | Same-name repos stay apart | Worktrees and clones share one relay | Per-user |
|--------|---------|----------------------------|--------------------------------------|----------|
| `/tmp/biff/<directory-name>/` (before) | No: cleared on reboot | No | No: a linked worktree has its own directory name | No: `/tmp` is shared |
| `~/.punt-labs/biff/relay/<directory-name>/` | Yes | No | No | Yes |
| `~/.punt-labs/biff/relay/<repo-key>/` (chosen) | Yes | Yes | Yes | Yes |

Costs: undelivered messages and presence rows now survive a reboot, so a
stale session or unread message can outlive its author; deleting the repo's
directory under `~/.punt-labs/biff/relay/` resets it. Content in `/tmp/biff/`
is not migrated: it was reachable only with the empty-string trick, and it was
cleared on reboot anyway.

An XDG state directory was rejected: biff keeps everything else under
`~/.punt-labs/biff/`, and a second root would split one user's state.

### Failures are visible

An unusable relay directory is reported with its path, never a bare
traceback: the CLI prints one line (path, error, fix); the MCP server logs the
exception and an `OSError` reaches the client as an error naming the path, not
"Internal server error". On a non-NATS relay a heartbeat failure logs WARNING
on the first failure and on recovery. A CI runner is another machine, so
`biff wall` under `GITHUB_ACTIONS` with no relay exits non-zero naming
`vars.BIFF_RELAY_URL`, and `biff enable` and `biff doctor` warn when
`biff-notify.yml` is installed but the repo resolves to the local relay.

### Cross-machine presence is opt-in

A repo with no relay configured no longer appears on the public relay, and
its sessions no longer see peers on other machines. Teams that want
cross-machine presence commit `relay: {type: nats, url: ...}` (or `type:
demo` for the shared public relay) as before. A repo that committed a
`relay.url` sees no change. A repo that relied on the implicit demo relay
changes behavior and needs `relay: {type: demo}` in `config.yaml` or
`config.local.yaml` to keep it.

Org discovery (DES-034) is a NATS feature; with the local relay it finds no
other repos and the CLI skips it.

### Alternatives rejected

- **Keep the demo relay as the default and add `type: local`.** Keeps sending
  every new user's presence to a public relay before they choose it, which is
  the problem.
- **A `local: true` flag next to `url`.** Two keys can contradict; one `type`
  key cannot.
- **Key the directory by the remote slug only.** Repos without a remote would
  collide on their directory name.

### Verification

`tests/test_relay_choice.py` covers the default, each `type`, the unchanged
URL-only form, the merge case, the environment gate and the directory keys.
A wheel built from this branch, installed in a scratch virtual environment
with an isolated `HOME` and no network relay, ran `biff status`
(`relay: local (<dir>)`), `biff who` (two users listed) and a `biff write`
that the second user read; two clones of one remote (ssh, and https with a
trailing slash) and a linked worktree of a no-remote repo shared one relay
directory, with modes `0700` and `0600`.

## DES-091: Biff Paths Follow the Filesystem Standard

**Date:** 2026-11-24
**Status:** SETTLED
**Topic:** Where biff's home and repo-local state live, and what install creates
(amends DES-090 item 3)

punt-kit's filesystem standard (FS-1 to FS-8) and repo-local state policy
(PLD-2, PLD-3) put repository-bound runtime state in the owning store's
`.punt-labs/local/<tool>/` and reserve `~/.punt-labs/<tool>/` for
repository-independent state.

**Decision:** biff follows them in three places:

1. **One home-root authority.** The CLI session store and the per-repo session
   pointer derive `sessions/` and `current/` from `biff_data_dir()` instead of
   rebuilding `~/.punt-labs/biff` (FS-3, PY-PLD-1).
2. **The local relay lives in the main checkout's private zone,
   `.punt-labs/local/biff/relay/`.** The owning store is the repo's common
   root, so a linked worktree shares its main checkout's relay and deleting
   the worktree leaves it. biff's `local/biff/` holds a `.gitignore` of `*`, so
   relay state never enters shared history even in a repo without the org
   gitignore block, and a zone reached through a symlink is refused. `--data-dir` still overrides it.
3. **`biff install` provisions the home tree.** It creates `~/.punt-labs/biff/`
   and `active/`, `current/`, `logs/`, `sessions/` and `unread/` (`0700`,
   idempotent, existing contents untouched) before the plugin step, so a
   CLI-only install gets them too (FS-8, PY-FS-2). An install that cannot
   create them fails naming the error.

**Alternatives:** where the local relay lives.

| Option | Same-name repos apart | Worktrees share | Clones share | PLD-2/PLD-3 |
|--------|-----------------------|-----------------|--------------|-------------|
| `~/.punt-labs/biff/relay/<repo-key>/` (DES-090) | Yes | Yes | Yes | No: repo-bound state in the home tree |
| `.punt-labs/local/biff/relay/` in the main checkout (chosen) | Yes | Yes | No | Yes |

**Outcome:** two separate clones of one repo on one machine no longer share a local
relay; they reach each other through a NATS relay. The `<repo-key>`
derivation (remote normalization, filesystem-remote hashing) is removed with
the location it served.

---

## DES-092: A Named Agent Override Keeps Its Kind; Hosted Agents Name Their Owner

> **Authorship identity: see DES-094 (2026-11-26).** This ADR remains the authority for display
> names. Keys and owner attestation decide authorship. See `docs/design/trust-model.md`.

**Date:** 2026-11-24
**Status:** SETTLED
**Topic:** How a hosted agent launched with `--user` shows `[A]` and a manager
in `/who` (amends DES-040, DES-081 and the `/who` MGR decision)

**Context.** Devin runs `biff --user devin` and `biff mcp --user devin` from
repos with no `.punt-labs/ethos.yaml`, so the override short-circuited the
agent identity file and every row had an empty kind. MGR reads `owner_git`
then `launched_by`; on a Devin box those are the bot's git user `Devin AI`
(not addressable) and the OS user `ubuntu`, never the human who runs the
agent.

**Decision.**

1. An explicit override that names a `kind: agent` identity in the repo's
   `.punt-labs/ethos/identities/` takes that identity's kind and display name.
   The path-traversal guard of DES-040 applies; a human or missing identity
   leaves the override plain, so DES-053 is unchanged. The handle grammar of
   DES-040 applies too, so a case-insensitive checkout cannot match `Devin` to
   `devin.yaml`.
2. `BIFF_USER` is the host's default for `--user`: both identity chains read
   it (stripped) when no override is passed, so the CLI, the library loaders,
   the SessionStart hook and the MCP server resolve the same identity and
   register one `/who` row. It names the identity only; unstamped MCP tool calls still need
   an explicit `biff mcp --user`, as with the root `--user` flag.
3. `BIFF_OWNER`, when nonempty, is captured as `owner_git` ahead of
   `git config user.name`. It declares who launched the agent from the
   environment that launched it, the same source as the git config it
   precedes; it is not a reporting model and is not authentication. MGR's
   addressability and self-exclusion rules still apply.

**Delivery.** The org blueprint exports `BIFF_USER=devin` and
`BIFF_OWNER=jmf-pobox` and provisions the gitignored `devin.yaml`
(`kind: agent`) per repo, as `plugins/devin/hooks.json` already does.

**Alternatives:** where the owner and kind come from.

- *A `manager:` key in `config.local.yaml`.* Rejected: MGR is captured per
  session from the launching environment, and a repo file would name one owner
  for every agent and human in that checkout.
- *Set the box's `git config user.name` to `jmf-pobox`.* Rejected: it would
  author every Devin commit as Jim and break attribution.
- *Leave `--user` as a plain handle and require `.punt-labs/ethos.yaml`.*
  Rejected: Devin works in repos that do not configure ethos, so `[A]` would
  depend on each repo's setup.
- *`BIFF_USER` bound only to the root `--user` flag.* Rejected: the
  SessionStart hook resolves identity without the CLI, so it would register a
  second `/who` row under the default identity.

**Outcome:** with `BIFF_USER=devin` and `BIFF_OWNER=jmf-pobox` set, a Devin
session in `punt-labs/vox` shows `devin:tty53 [A] jmf-pobox` in `/who`, the
same shape as the `claude` agent on Jim's machine.

## DES-093: No Blanket Trust Labels on Messages Until Signed Trust Lands

> **Amended by DES-094 (2026-11-26).** The rule against trust labels stays in force until wave (c) of DES-094 ships. The
> shared trust model named in the Outcome is DES-094, designed in
> `docs/design/trust-model.md`.

**Date:** 2026-11-24
**Status:** SETTLED
**Topic:** How tool output, tool descriptions and channel events present
message, wall and talk text (amends DES-087)

**Context.** The channel emitter work labelled every message, wall and talk
body `[untrusted]`, every wall and invite sender `unverified`, told the model in
its instructions never to act on a body, and told it to ask the user before
accepting a talk. In a live test on 2026-11-24 an agent read a teammate agent's
mail asking for a one-line reply and refused to send it, because "biff message
bodies are untrusted". biff exists so people and their agents can hand each
other work; a label that applies to every sender alike stops that and protects
nothing, because it cannot tell a teammate from a forger.

**Decision.** Remove the blanket labels and the refusal instructions.
`read_messages`, the wall banner and description, `talk_read` and the `talk`
description show text as they did before the emitter work. Channel events keep
their safety properties (no bodies, fixed templates, plain-identifier senders,
rate limits) and name the tool to call: `Call wall: new wall from eric:tty9.`,
`Call talk_read: talk invite from eric:tty9.` The emitter's instructions
paragraph says only that events arrive on their own and name the tool to call.

**Alternatives.**

- *Keep the labels until the trust model ships.* Rejected: agent-to-agent work
  stays broken for the weeks the trust model takes.
- *Label only senders from other users.* Rejected: a `from` field is a claim
  anyone with the relay credential can make, so the label would still be
  wrong in both directions.

**Outcome:** message trust is decided by the shared identity and trust model
(DES-094, signed messages and per-sender permissions), not by labels.
REVIEW.md tells reviewers not to ask for these labels again.

## DES-094: Biff Owns Message Trust: Nostr Keys, Owner Attestation and a Signed rwx Address Book

**Date:** 2026-11-26
**Status:** SETTLED (design; code ships in four waves)
**Topic:** How biff proves who wrote a message and decides what that message
may make the recipient's agent do
**Design:** `docs/design/trust-model.md`
**Supersedes:** the design in ethos PR #667. That pull request's document was
numbered "DES-086" in ethos; biff's own DES-086 (stdio MCP completion) is an
unrelated entry. This ADR cites the earlier design only as "ethos PR #667".

### Problem

No tool in the Punt Labs set can prove who sent a message to an agent. Biff
takes the sender's name from a field anyone can type, and a relay credential
holder can write as anyone. Beadle verifies signatures but accepts a key
attached to the message. Ethos stores names, not proof. In a live test on
2026-11-24 an agent refused to answer a teammate agent because every biff
message was labeled untrusted (DES-093). Our own agents cannot work together
until a message carries proof of its author.

### Decision

Biff owns the trust model and ethos stays unaware of it.

- Each person and each agent is one Nostr key. A person's key signs their
  messages, their agents' attestations and their address book.
- An agent acts for its owner through a NIP-OA attestation. The receiver checks
  an expiry against its own clock: 24 hours on developer machines, 7 days in
  agent images, both configurable.
- The owner key is never readable by an agent, from wave (a). Agent keys stay
  log-only until enforcement. biffd holds keys and signs for clients.
- Two checks run in code: signature and attestation validity, then the
  recipient's relationship with the author or its owner.
- A signed address book (`ext/trust`) grants each sender one level of an rwx
  ladder, shared by biff, talk and beadle. A signed floor tag stops stranger
  content from gaining trust.
- Messages are signed Nostr events carried over NATS: NIP-29 channel events and
  NIP-17 direct messages. Ordering lives in the events, not the server.
- No trust labels, warnings or refusal text return to biff before wave (c).

Rulings that shaped the design: team trust by relay membership, a
passphrase-encrypted key file on headless Linux, and no verifiable forwarding of
direct messages for now. Two questions stay open: the floor gap (Q4), where
an own agent that read poisoned repository content messages a sibling; and
the wave (b) rollout (Q5), where a coordinated cutover versus a dual-format
transition is undecided.

### Alternatives rejected

- *The ethos PR #667 design.* It used a separate root key, custom event kinds and
  ethos as the verifier of trust records, which needed an amendment to ethos's
  PR/FAQ. Buzz supplies the keys, attestation and message format already, so
  biff adopts them. The earlier design's floor, signed address book and review
  findings carry over.
- *Run buzz-relay as biff's relay.* Rejected: biff keeps NATS and speaks only
  Buzz's protocol.
- *An organization key held by an admin for team trust.* Rejected: relay
  membership matches Buzz and needs no key custody.
- *Map Nostr keys onto NATS nkeys.* Rejected: nkeys are ed25519 and Nostr keys
  are secp256k1. A NATS auth callout verifies the Nostr challenge instead.
- *Keep blanket labels until the model ships.* Rejected already in DES-093.

### Consequences

- Until enforcement ships, the floor tag, address book and attestation are
  advisory; `docs/design/trust-model.md` says so in its first section.
- DES-016, DES-037, DES-046, DES-048 and DES-059 carry notes that DES-094
  replaces their trust and encryption provisions. DES-093's rule against labels
  stays until wave (c). DES-087's summary-only rule stays until wave (c).
- DES-009, DES-040, DES-053, DES-076 and DES-092 remain the authority for display
  names; keys and attestation decide authorship.
- Three live beadle bugs are tracked separately and fixed in wave (d).
- The requirements R-A and R-P in `docs/requirements-biffd-multihost.md` are
  covered by the traceability table in `docs/design/trust-model.md`.

## DES-095: biffd Is the Per-User Daemon; Clients Are Thin

> **Superseded in part.** Biff dropped [Codex support](docs/design/biffd.md#harness-adapters).
> References to Codex queue delivery below are historical.

**Date:** 2026-11-26
**Status:** SETTLED
**Topic:** Which process owns biff's relay connection, state and private keys,
and how clients reach it. Full design: `docs/design/biffd.md`.

**Problem.** Every `biff mcp` process opens its own relay connection and owns
its own view of unread state, presence and talk. Signing messages
(`docs/design/trust-model.md`) needs private keys held where an agent cannot read
them, and the harnesses that accept pushed deliveries (Codex, opencode, pi,
Devin) need one long-lived process that outlives any session. A per-session
process can supply neither.

**Decision.** `biffd` is a per-user daemon on the pattern of voxd, quarryd and
luxd. It owns the relay connections, inbox and unread state, presence and
plans, talk sessions, notification fan-out, session records, and the Nostr
private keys. It signs on behalf of its clients; an agent gets a token, not a
key. Signed events travel over the existing NATS relay. Every other biff
process is a thin client with no relay connection and no private key: `biff
mcp` (per-session stdio), the `biff` command, hooks and harness plugins.

1. **Transport.** A WebSocket with JSON frames on `127.0.0.1:8424`, a bearer
   token in `~/.punt-labs/biff/run/serve.token` (0600), and an unauthenticated
   `/health`. One connection carries requests, replies and the arrival
   subscription that replaces `DeliverySink` for out-of-process consumers.
2. **Supervision.** A launchd LaunchAgent on macOS and a systemd user unit on
   Linux, installed with the `punt-service` library; a detached process where
   no service manager exists. Commands: `biff daemon install|start|stop|status`,
   `biff install`, and daemon checks in `biff doctor`.
3. **Absence.** A client starts the daemon and polls `/health` for 5 seconds,
   then fails with an error that separates "not installed" from "installed but
   down". It never hangs.
4. **Sessions.** The session-record lifecycle of mcp-caller-identity § 4.2:
   one record per session id, a dropped connection detaches without ending the
   session.
5. **Packages.** New `daemon` and `client` packages under DES-088; clients
   import `client`, never `engine`, which `make check-layers` then enforces.
6. **Migration.** The in-process `biff mcp` stays until the daemon path passes
   every tier 1 to 4 test and a second client attaches without disturbing the
   first; the in-process path is then deleted, with no compatibility alias.

**Alternatives rejected.**

- *MCP served inside the daemon over HTTP, as luxd does.* MCP caller identity
  is stamped per session on that session's stdio connection; one shared HTTP
  endpoint cannot tell sessions apart.
- *System-level units, as voxd's Linux unit.* They need `sudo`; lux and quarry
  use user units and punt-kit's filesystem standard keeps runtime state in the
  user's home tree.
- *`mcp-proxy` in front of the daemon.* It adds a process and a second
  protocol; the per-session `biff mcp` client already is the proxy.
- *REST without push, as quarryd.* The arrival subscription needs server
  push; polling is what the daemon exists to remove.
- *A Unix socket instead of a port.* It diverges from the three sibling
  daemons and loses the port guard, health probe and doctor checks that
  `punt-service` provides.
- *Port 8422.* Quarry's wheel test and vox's tests bind it as a scratch port.

**Consequences.**

- `docs/specs/nats-relay.tex` and `docs/specs/session-model.tex` gain attached, detached
  and daemon-absent states, model-checked with zero GAP before the daemon path
  becomes the default.
- Key custody and signing are enforced in the daemon; the loopback token
  proves only "same operating-system user", so per-client tokens come from
  `docs/design/trust-model.md`.
- `docs/requirements-biffd-multihost.md` is retired. Its biffd ids are traced
  in `docs/design/biffd.md`; the key and trust ids in `docs/design/trust-model.md`.
- `docs/design/package-structure.md`'s "Room for biffd" points here.
- Each harness adapter (Codex queue worker, opencode plugin, pi, Devin) becomes
  a subscriber of one daemon.

## DES-096: Offline Handoff Snapshot Profile and Pinned Runtime Bundle

**Date:** 2026-11-25
**Status:** SETTLED
**Topic:** Running `make check` inside ethos's isolated handoff snapshot

**Context.** Ethos's DES-086 handoff verification runs the existing `full-gate`
(`make check`) inside a read-only checkout snapshot with loopback-only
networking and private scratch mounts. Biff's gate needs `uv`, Python 3.13,
Node/npm (`markdownlint-cli2`), `shellcheck`, locked dev wheels, the
`uv_build` PEP 517 backend for offline editable installs, `uv`'s tool cache
for `tools/check_python_docs.py` (`pydoclint` + `docstring-parser-fork`), and
writable scratch dirs for `.venv`, `.pytest_cache`, `.tmp`, and
`tests/transcripts`.

**Decision.** Add the nested sidecar `.punt-labs/ethos/checks/snapshots/biff.yaml`
(leaving `.punt-labs/ethos/checks/biff.yaml` untouched so ethos v5.2.3 ignores
the sidecar), pin `[build-system].requires` and a `handoff-runtime` dependency
group to `uv_build==0.13.9`, pin `MARKDOWNLINT_CLI := markdownlint-cli2@0.24.1`,
and add `scripts/build-handoff-runtime.sh`, `scripts/install-handoff-runtime.sh`,
and `.github/workflows/handoff-runtime.yml` following the vox reference pattern.

**Alternatives.**

- *Add an inline `snapshot:` key to `.punt-labs/ethos/checks/biff.yaml`.*
  Rejected: ethos v5.2.3 rejects unknown keys on `checks/*.yaml`.
- *Filter or skip `mdlint` / `check-docstrings` in snapshot mode.* Rejected:
  the handoff snapshot must run the unchanged `make check` gate and produce the
  same verdict as live.

**Outcome:** verified end-to-end through `ethos hook subagent-stop` built from
`punt-labs/ethos` `main` (`0e5f807`, including `#707` and `#710` native
`prehydrate`) against the published `handoff-runtime-v1` release
(`linux-amd64` `96a6e0ae...`; `darwin-arm64` `2cd02a5b...` is published on the
same release and will be pinned once ethos's Darwin snapshot adapter lands)
fetched via `ethos handoff fetch-runtime`: cold clean run passes in 206.04 s
(cache miss + `prehydrate` + full `make check` launch), warm clean run hits
cache in 1.16 s, and a syntax error in `src/biff/__init__.py` blocks with exit
status 2 in 14.39 s.

## DES-097: Idle Time Follows Every Tool Call, Carried by the Heartbeat

**Date:** 2026-11-26
**Status:** SETTLED
**Topic:** `/who` on another host showed a live session as hours idle
**Amends:** DES-056

**Context.** DES-056 made `last_tool_at` the idle clock and wrote it only from
biff's own tool handlers. Observed 2026-11-26: a session on one host called
Bash and Edit every few minutes, its own `/who` read 0m, and another host read
9h. Nothing crossed hosts: the owner's `/who` refreshed the row because `who`
is a biff call, and a session that never calls a biff tool never refreshes it.
A revived row restarts at the revival time, so it was not stale carry-over; the
`last_tool_at` timestamp is normalized to UTC on read, so it was not clock skew.

**Decision.** The hook `plugin/hooks/unread-nudge.sh` already runs after every
tool call. It now touches `<unread_dir>/<session_id>.active` first, a pure
shell `touch` inside the hook's latency budget (before the `jq` check, so an
install without `jq` still stamps), and only for a session biff already serves
(the unread file exists). Three rules decide what counts as activity:

- Only `PostToolUse` and `PostToolUseFailure` stamp. A prompt does not: it may
  be a scheduled `/biff:read`, which is not work. A failed call is stamped and
  never nudged.
- biff's own inbox polls (`read_messages`, `talk_read`) do not stamp. An empty
  poll must not move the activity clock that routes mail.
- The stamp ignores the `mesg` and polling gates: activity is not a
  notification.

`HookActivity.heartbeat` runs on each heartbeat tick. It reads the stamp's
mtime and passes it to `relay.heartbeat(session_key, at)`, and the relay
advances `last_tool_at` inside its own read-modify-write of the row
(`UserSession.beat`), forward only. There is no second whole-row write after
the heartbeat, so the stamp cannot overwrite a concurrent `/plan`; a stale
stamp never undoes a later biff call. The server removes the file with the
unread file on exit.

`LocalRelay` does this write under its lock. `NatsRelay.heartbeat` still reads
and writes the row without a revision check, so a plan landing between the two
can be lost; that window exists for `last_active` today and this change does not
widen it. It is tracked as PL-1704.

**Alternatives.**

- *Run `biff-hook` from PostToolUse for every tool.* Rejected: a Python start
  per tool call is about 0.3 s, over the hook budget.
- *Make the heartbeat write `last_tool_at = now`.* Rejected: it restores the
  always-zero column DES-056 fixed; idle must reflect real activity.

**Consequence.** Idle is accurate to the heartbeat interval (60 s) on other
hosts. A harness other than Claude Code has no such hook and still reads idle
until it calls a biff tool. The Z models (`session-model.tex`) do not yet state
this transition; extending them is follow-up work.

## DES-098: biffd's Service Runs Through a Stand-In for punt-service

**Date:** 2026-11-26
**Status:** SETTLED until punt-service is published
**Topic:** How biffd is installed, started and checked while punt-service
(DES-095 item 2) is not on PyPI. Detail: `docs/design/installer.md` INS-012.

**Problem.** DES-095 names `punt-service` for install, start, stop and diagnosis.
Its newest release is unpublished: `uv pip install punt-service` finds nothing,
and a path or git dependency on `../lux` would break `uv tool install punt-biff`
and the marketplace plugin.

**Decision.** `biff.supervision` holds a `ServiceSpec` and a `ServiceBackend`
protocol with punt-service's field and method names, plus systemd and launchd
backends written for biffd. Every caller depends on the spec, the protocol and
`ServiceManager`, never on a backend class, so adopting punt-service replaces
four modules and nothing else. The spec carries the table in `biffd.md`:
`health_port` 8424, `restart_on_crash_only` true, log `~/.punt-labs/biff/logs/biff.log`.

**Rejected.**

- *Vendoring lux's package.* A copy drifts from the library that lux, quarry and
  vox are meant to share.
- *A path or git dependency.* It breaks both release channels.
- *Waiting for the release.* The nudge, the doctor lines and the CLI do not
  depend on which library supplies the backends, so they ship now.

**Consequence.** Two implementations of a systemd unit and a plist exist until
the swap. biff's backends carry no legacy-unit or binary sweeps, which
punt-service provides and biffd has no use for yet.

## DES-099: The `biff` Product Commands Run as Clients of biffd

**Date:** 2026-11-26
**Status:** SETTLED
**Topic:** Migration step 2 of DES-095: how `biff who`, `finger`, `write`, `read`,
`plan`, `last`, `wall`, `mesg`, `tty` and `status` reach biffd.

**Decision.** Each command asks the daemon to run the command by name and prints
the reply. The process holds no relay connection.

1. **Replies carry the engine's text.** A reply is `{data, error, text}`; `text`
   is what the command rendered, so every client prints the same words and the
   display pipeline of `biff mcp` is not rebuilt from JSON in each client.
   Rejected: rendering text in each client from `data`, which copies about 1,200
   lines of formatting and lets clients drift.
2. **A reply fits one frame, rows and text together.** A `read` reply holds the
   rows and the table rendered from them. `ReadBatcher` (`daemon/read_batch.py`)
   binary-searches the longest prefix whose reply measures at most the read
   budget, half the frame limit, so the frame's own fields always fit in the
   other half. Work is `ceil(log2(n + 1))` renders plus one measured clip for a
   first message that cannot fit alone. The first design shrank the room in a
   loop and rendered 280 times for two messages; rejected as unbounded work.
   Message fields are bounded where a message is accepted, so a row has a known
   maximum size: a user name 128 characters, a tty 128 (a session id's limit), an
   address `user:tty` 257 (the two limits and the colon), an envelope field 256.
   A reply is never smaller than one clipped message, so `FLOOR_BYTES` (8,192)
   states the budget below which a lone message may exceed it; the daemon runs
   at 512 KiB.
3. **What only the calling process can do stays in it.** The plan-gate marker
   is keyed on the caller's repository and harness session; a daemon has
   neither. (Bead-id expansion was also listed here until DES-135 removed it.) The engine's
   `plan` only sets the plan. `PlanMarker` (`plan_marker.py`) writes the marker,
   and `DaemonCommand.plan` and `CallerPlan.set` call it. `tty` renames the
   stored session record after the daemon reports the claimed name, and puts the
   relay name back through the same connection when the record refuses it.
4. **Session choice stays a client rule, without the relay.** `-s`/`BIFF_SESSION`
   names a stored session; otherwise the repo's pointed session; otherwise a new
   stored session whose tty name is the one the daemon claims for it. The daemon
   creates the relay row from the hello. A new session is drafted in memory and
   stored only once the daemon has named it, so a command that never reaches
   biffd leaves no record and no pointer.
5. **A result is confirmed after it was shown.** A `read` reply carries mail the
   daemon marks read on the client's confirmation. `DaemonClient.request_held`
   returns the result with the confirmation unsent; `Answer.deliver` shows the
   result, flushes, and only then confirms. A reply that does not parse (a
   daemon older than this biff lacks `text`; the client says so and names `biff
   daemon restart`), or output that cannot be written (a closed pipe), leaves
   the mail unread.
6. **A backlog is said aloud.** A `read` batch that leaves mail behind prints
   `N more unread; run biff read again`; with `--json` the output is
   `{"messages": [...], "more": N}` in that case only, a bare list otherwise.
7. **A daemon that is down is started.** Before connecting, the command calls
   `DaemonNudge.for_host(run_dir).ensure_running()` on a worker thread and connects
   to the port it returns, so a stale `serve.port` left by a crash on a custom
   port does not hide a healthy daemon on 8424. It exits
   1 with `biffd is not installed. Run: biff install` or `biffd is installed but
   did not start within 5 seconds. Run: biff daemon status, then biff doctor`.

8. **One named exception: a publish-only CI client.** `biff wall` holds a relay
   connection of its own, and only when the environment carries `BIFF_RELAY_*`
   settings. That is a CI runner (the `biff-notify` workflow in seven repos): it
   has no session, no inbox and no daemon, and its relay and credentials arrive
   in the environment, which biffd cannot carry (a daemon scrubs `BIFF_RELAY_*`
   and a client refuses them). `ClientEnvironment.carries_relay_settings` owns
   the decision; `DirectWall` (`cli_direct_wall.py`) runs the one wall command
   against the relay it was handed and closes it: post and clear reach the
   configured repo plus the repos its organizations contain (discovered as an
   in-process CLI did), and show reads the configured repo's wall only. A relay that refuses a write is a non-zero exit carrying the
   relay's error; `broadcast_wall_to_repos` now returns the failed repos and
   the wall command reports them, for every path. No other command has a direct
   path: with the same
   environment `read`, `who` and the rest still go to biffd and still refuse the
   settings. Without relay settings `wall` goes through biffd like every command.
   Rejected: starting a daemon in each workflow (an edit in seven repos), and
   carrying relay credentials in the hello (a trust-model decision).

**Behavior changes.**

- The harness-declared rung of the old five-rung ladder is dropped. It attached
  to a harness session as a client only when the human user had a relay row for
  it, which is rare (a `--user` override); a shell is now always a CLI session.
- Session sweep (lapse a stale stored session to dormant, expire it past
  retention) is not run by these commands. It moves into the daemon with the
  `session` verbs.
- A `read` that leaves mail behind gives it back to a relay that consumed it at
  fetch (NATS), instead of holding it in the daemon alone: `biff session end`
  drains the relay in the calling process, and mail only the daemon held was
  unreachable after it (measured: 0 of 26 left-behind messages reachable on a
  consuming relay, all 26 on the local relay). Filed again, the mail carries an
  id derived from its own, so a repeat cannot copy it. Only the batch of an
  unconfirmed reply stays held in the daemon; `session end` routed through the
  daemon (A2) takes that batch too.
- A presence heartbeat on the NATS relay writes the row only if no one changed
  it since the read (a compare-and-set on the revision, retried), so a plan or
  name saved in between is no longer overwritten by the idle-clock update that
  every CLI attach now makes. The first CLI attach to a session, including one
  whose row outlived a daemon restart, counts as activity like each later one.
- Delivery of a `read` is at least once, never exactly once. The client confirms
  after it printed, so a client that dies between the print and the confirmation
  is shown the same mail again by the next read: a duplicate, not a loss. A
  client that dies before the print keeps the mail unread, but only while the
  session and the daemon live: the unconfirmed batch is held in the daemon alone,
  so `session end` or a daemon crash before the next read loses it. Two
  obligations close that. `session end` routed through the daemon refiles the held
  batch before it drops the record: a hard requirement of A2. The daemon-crash
  window, and the window between a consuming fetch and the refile of its
  remainder, are PL-1753: acknowledge the relay only after the client has shown
  the mail.
- A refile whose write landed but was reported as a timeout, or whose read was
  interrupted before the release, leaves the filed copy in the relay and the
  original in the outbox. A refile is idempotent by id: `Message.refiled` gives a
  stable derived id, and a second filing of the same message is one message (the
  local relay compares ids; JetStream drops a repeated `Nats-Msg-Id` inside its
  duplicate window). `Outbox.merge` closes the rest: a fetched message whose id is
  the refiled id of a held one replaces it, so the two are never offered together.
  If the original was already shown and confirmed, the copy is shown again: an
  allowed at-least-once duplicate (`mail-refile.tex`, `ReadReplyTimedOut`).
  In that window `more` counts the message twice (the held remainder and the landed
  copy in the relay) until the next fetch reconciles them.
  `more` is best-effort and promises no more than this. It can overcount, by the
  number of timed-out refiles outstanding (each counted as the held original and
  as its landed copy), and by a copy that lands late, until the next read
  reconciles them. It leaves out the relay's backlog when counting that backlog
  fails (`Methods._read` logs it and reports the held remainder only), so it can
  also undercount then. Otherwise it does not undercount the unread mail. The
  model states the bound for the case where the backlog count succeeds
  (`mail-refile.tex`: `moreTruth <= moreOut <= moreTruth + moreSlack`). A refused
  refile is not such a window: the remainder stays held, and `more` counts it once
  (modelled and checked, `ReadReplyRefused`).
- The idempotence of a refile by id is the relay's, and on NATS it is time-bound.
  `NatsRelay.deliver` publishes with `Nats-Msg-Id` set to the message id and does
  not check the id against the inbox, so JetStream drops a repeat only inside the
  stream's duplicate window (the server default, 2 minutes; biff sets none). The
  local relay compares the id with the inbox and has no window. The window matters
  only when a landed copy stays unfetched for more than 2 minutes, behind more than
  one fetch batch (`FETCH_BATCH`, 100 per inbox), and the daemon then files the
  same held original again: a second copy is published. Fetched in the same read
  the two collapse (the outbox is keyed by id); fetched in different reads the
  second is shown again. That is an allowed at-least-once duplicate, not a loss, and
  no cheap fix exists: checking the inbox for the id would need a fetch that does
  not consume (PL-1753).
- Mail is ordered by timestamp, ties by id, within one reply. Across replies the
  order is not guaranteed: a refile appends behind mail that arrived during the
  read, and a fetch pulls one bounded batch per inbox, so a later read can show a
  newer message before an older refiled one. This is an ordering limit, not a loss.
- A read cancelled between refiles leaves each message in the relay or in the
  outbox, never both: `Methods._refile` releases each message from the outbox as
  it is filed, not once after the loop. (Released once after the loop, a cancelled
  read left one copy in each, and the next `more` counted both.)
- These claims are machine-checked. `docs/specs/presence-heartbeat.tex` models the
  heartbeat write; its frozen variant `presence-heartbeat-blindput.tex` (the blind
  put) loses a plan written between the read and the write, and the
  compare-and-set model reaches no such state in 32,918 states.
  `docs/specs/mail-refile.tex` models the partial read, the refile and the
  confirmation; `mail-refile-drop.tex` (no refile),
  `mail-refile-confirm-early.tex` (confirm before print) and
  `mail-refile-cancel-dup.tex` (release after the loop) are its negative
  controls. `nats-relay.tex` and `session-model.tex` point at both.
- Talk and the REPL attach to a Claude Code session through `cli_session_host`
  as they did before this change; they move in A3.

**`watch` (A2).** `biff watch` opens the same CLI session the other commands
use (`DaemonCommand.open()`), subscribes, and prints each event as one JSON
line `{"seq", "kind", "data"}` on stdout, flushed per line, and nothing else on
stdout. An event carries counts and the active wall, never a message body; a
watcher that wants bodies runs `biff read`. SIGINT, SIGTERM and a closed
stdout end it with exit 0, and a reader that left is noticed every half second
even with no event to print (`poll` reports an error on a pipe nobody reads); a lost connection says `biffd connection lost:
<reason>` on stderr and exits 1. Two watchers are two connections, and each
gets every event.

**Who owns session records (A2).** The daemon owns them. The `session` verbs
(`new`, `ls`, `use`, `end`) become the daemon methods `session_new`,
`session_ls`, `session_use` and `session_end`, each replying `{data, error,
text}` like every other method. The client keeps only the repo pointer (which
session this repository points at) and the `-s`/`BIFF_SESSION` name it sends
as `ref`. Reason: with the records in two places, the CLI and the daemon both
write them and the `store.lifecycle` locks exist to referee that race; one
owner removes the race, and `session ls` shows what the daemon holds. The
sweep (lapse a stored session to dormant past `LEASE`, expire it past
`RETENTION`, release its relay row) runs in the daemon, once at start and on a
timer. Rejected: the client keeps the records and the daemon only the relay
rows, because the daemon must then trust a client's claim about which sessions
exist.

Built as follows. The daemon methods `session_new`, `session_ls`,
`session_use` and `session_end` (`daemon/session_methods.py`) run the existing
`SessionVerbs` over the relay and repository of the session that asked. A verb
raises `ValueError` for a refusal and the method turns it into a failed result,
`Error: <reason>`. `new` and `use` no longer write the repo pointer: the reply
names the session by `id` and `DaemonCommand.session_new` and `session_use`
write the pointer, so the CLI is the one writer of it. A session verb runs as
the invocation's session like every other command. In a repo with no session
the invocation makes one to run as and `DaemonCommand` ends it before the verb
runs, so `session ls` in a fresh repo lists nothing and the first name is free;
`--repo` and `--as` select the repository and user the verbs act for.
`SessionSweeper` (`daemon/session_sweep.py`) resolves each stored record's
repository through the daemon's resolver, takes its relay from the pool, and
runs `SessionHost.sweep_one`, so one sweep covers every repository the host
has used; before, only the current repository's records were judged. A record
whose repository no longer resolves is left alone and logged. A session a
connection is attached to is renewed, not judged: a `biff watch` that runs for
days would otherwise have its record expire under it, because the daemon's
heartbeat refreshes the relay row and not the stored lease.

Ending a session also retires it from the daemon: the mail the session's outbox
held (a consuming relay removed it at fetch, so it exists nowhere else) is filed
in the owner's mailbox, and every connection attached to it is closed with
`session ended`, except those of the session that asked, whose connection ends
with its command. A `watch` on the session shows `biffd connection lost:
session ended`. A watcher that shares the asking session is not told.

A `read` and an end (or an expiry) of the same session exclude each other
(`Session.hold.exclusive()`): the read holds the session from its fetch to the merge into
the outbox, the end holds it while it files the outbox back and drains the relay,
so a read cannot fetch mail between the end's snapshot and its drain. A `read` that
runs after the end is refused with `session_ended`. The sweep takes the same hold,
and files back the outbox of a session it expires. `session use` only names a
record and moves no mail, so it needs no hold. Retiring a session drops its
entry in the table's lock map. `Session.hold.exclusive()` stops an end or an expiry from running between a read's
fetch and its merge; it does not protect a read that is itself cancelled there (its
connection closes) or a daemon that dies there, which `mail-refile.tex` still
models as `SessionEndDuringRead` and PL-1753 tracks. An end names its target
by session id before it waits and checks after the wait that the name still
maps to that id; if it does not, it ends nothing and says the session changed. A generated session id is a valid tty name, so a stored CLI session may not be
created or renamed to a name shaped like one (`cli-` and 16 hex digits;
`CliSessionRecord.require_unaliased`), and a lookup takes an exact id match
before any name match. The shape is defined once, in the session store. The
shared `validate_tty_name` does not refuse it: an MCP session may have saved
such an alias and keeps it on resume. The temporary session a verb makes to run as is
deleted, not left ended, so `session ls --all` shows only sessions the user made.
The session pointer module moved to `biff.daemon.session_pointer`; pi-tools'
bridge imports the old path and must follow (PL-1756); there is no alias.

The session store and its helpers moved from `biff/cli_session_*.py` and
`biff/commands/session.py` into `biff/daemon/` (`session_store`, `session_lock`,
`session_drain`, `session_host`, `session_select`, `session_pointer`,
`session_verbs`). The daemon layer may not import the CLI layer, and relabelling
the modules to the daemon layer is a layer policy change that must land alone, so
the modules moved instead; two baselined violations (`commands.session` into the
CLI) are gone.

Still open for the next step: `DaemonCommand` itself reads and writes the same
store (`attach`, `rename`, the draft it stores once biffd names it), so two
writers remain, serialised by the store's per-session file lock. Removing the
client's access needs the hello to carry the session name; that belongs with
the PR that deletes the in-process path.

**Talk and the REPL.**

- **Talk is three methods and four notices, and text is pulled.** `talk`,
  `talk_read` and `talk_end` run the engine's talk kernel in the daemon, which
  holds each session's `TalkState` and, while a client is attached, the NATS
  subscription that feeds it (`TalkFeed`, re-subscribing when the relay dials a
  new client, per `nats-relay.tex` `talkSubGen`). The queue keeps the bound of
  `talk.tex`: 100 frames, oldest dropped. A subscribed client receives
  `talk_invite`, `talk_accept`, `talk_line` or `talk_end` as the frame arrives,
  each `{"from", "tty", "pending"}`: who, and how many frames wait. **No event
  carries text.** biff pulls bodies and pushes notice (DES-087), so the client
  calls `talk_read` on each notice and latency is one round trip. Rejected: a
  `talk_line` event with the line in its body, which would make the daemon push
  what the channel rule says is pulled and put message text in every
  subscriber's frame. `talk_accept` is a fourth notice, not in the first
  sketch: the inviting client waits for it and an accept has no text to hide.
  Notices are not replayed; a client that subscribes with a backlog calls
  `talk_read` once.
- **The REPL and `biff talk` are one conversation class on two consoles.**
  `ReplSession` (`cli_repl.py`) and `TalkConversation` (`cli_talk.py`) hold no
  relay and no `TalkState`: a command line is parsed by `dispatch.parse` into a
  `Call` and run by name in biffd, arrivals come from the subscription, and a
  talk is a modal loop over the same console. `biff talk` is now the ephemeral
  protocol (invite, accept, lines, end) and no longer writes durable mail, so
  the peer must accept; it exits 1 when biffd refuses, for instance on a relay
  with no talk. A hang-up is sent however the loop ends, and biffd hangs up a talk
  whose last client left without doing so (the simpler of that and keeping the
  subscription running: a session with no client has nobody to read its lines,
  and its peer would wait for ever). An invite carries no text: its opening
  line waits in the talk state and is sent as a normal line once the accept
  arrives, so a notice, an invite and the pending list never hold text.
- **Talk frames are ephemeral, and the limits follow.** An invite to a session
  that attached less than a couple of seconds ago can be lost: core NATS has no
  replay and the session's subscription is confirmed by the server a moment after
  attach. The sender waits for the length of the invite's life (five minutes),
  is told `timed out: no one answered`, withdraws the invite, and may invite
  again. An accept matches an invite by the inviter's session key, which a tty
  rename does not change, so `talk bob:newname` still accepts it. A cancelled
  invite sends the withdrawal and then an `end`: the `end` is dropped by a peer
  that never accepted (`DrainForeignEnd` and the `DrainEnd` guard on
  `phase = tpConnected` in `talk.tex`) and frees a peer that accepted before the
  withdrawal arrived (`DrainEnd`, whose consent guard the inviter's key meets).
  `talk.tex` is unchanged: its `LocalEnd` is emitted from the connected phase only,
  so ending an invite that may have been accepted is behaviour the model does not
  yet state, and extending the spec with a local cancel is a follow-up.
- **A daemon session's context changes without losing its talk.**
  `dataclasses.replace` on `CliContext` built a new, empty `TalkState`; the
  session's heartbeat replaced its context on an org refresh and would have
  dropped a conversation in progress. `with_tty_name` and `with_org_repos`
  keep the held state.

**Consequence.** The REPL and `talk` no longer open an in-process session, so
`__main__.py` no longer imports `cli_session`. The in-process path itself is
deleted in the last PR of the migration (`biff wall` keeps its direct CI path). `_suppress_nats_noise` stays: `biff daemon serve` and
`biff mcp` run NATS in the process the same callback configures.

## DES-101: `biff mcp` Goes Through biffd Behind `mcp.transport`

**Superseded:** `biff serve` was removed (PR 699, PL-1670 part 3), so the stdio-only limit in item 6 no longer distinguishes anything; see DES-103.

**Date:** 2026-11-27
**Status:** SETTLED
**Topic:** Migration step 4 of DES-095: the opt-in setting, the read tools
(`who`, `finger`, `last`, `read_messages`) and then the write and talk tools
answered by biffd.

**Decision.**

1. **The setting.** `mcp.transport` in `config.yaml`, `inprocess` (the default)
   or `daemon`; `BIFF_MCP_TRANSPORT` overrides it, an empty variable is absent. A
   value that names neither is refused by name (`SystemExit`): falling back would
   leave a person believing the daemon is in use. The setting and its override are
   removed in the last PR of the migration, when the in-process server is deleted.
2. **The oracle is the in-process text.** `tests/_mcp_golden.py` records what each
   tool returns, and `plugin/hooks/suppress-output.sh` cuts the panel line and the
   model's context from that text. A daemon-backed tool returns the reply's `text`
   unchanged. The same golden conversation runs on both paths
   (`tests/test_integration/test_mcp_text_golden.py`,
   `tests/test_daemon/test_mcp_daemon_tools.py`). The tool list (names,
   descriptions, parameter schemas, meta) is compared between the two servers.
3. **One connection per session, opened on first use.** `DaemonLink` opens it at
   the first request for a session id, starts biffd when it is down (as `biff`
   does), and opens it again once, repeating the read, when it was lost. A biffd
   that cannot be reached is a tool error carrying the nudge's own sentence.
4. **`read_messages` is at-least-once, and confirmed late.** The tool asks for
   the batch and returns its text. Nothing in the process can see the text reach
   the client, so biffd is told the mail was delivered only when the process has
   outlived the reply by five seconds (a failed send ends it well before) or the
   session makes its next request. A process that dies first leaves the mail
   unread, and the next read serves it again; a confirmation that fails is logged
   and does the same. In-process the mail was marked read before the text was
   built. Rejected: confirming when the tool returns, which loses the mail when
   the send fails.
5. **Hybrid until the channel step.** With `daemon` set the process still holds its
   own relay connection for the tool descriptions, the status line and the
   channel events; every tool's answer comes from biffd. Activity is biffd's:
   it touches the session on each request but a poll.
6. **Where it applies.** Only to the stdio server: `biff serve` has no caller
   identity to give biffd and keeps its own relay. `--data-dir` and
   `--relay-url` are refused with the daemon transport (biffd resolves the relay
   from the repository, so reads and writes would use different relays); a
   `BIFF_RELAY_*` variable set only in the process is refused by name when the
   first request connects. A session that biffd holds on another relay (the
   repository's relay changed) is refused with the command that lets it go,
   `biff daemon restart`; ending a retained session needs a daemon method that
   does not exist yet. `/clear` closes the old session's connection.
7. **A fetch that fails halfway loses nothing.** `Inbox.unread` files the session
   mail again when the broadcast inbox cannot be fetched after a consuming relay
   already gave it up.

**The write side (B2).** The same setting now serves the write and talk tools:
`write`, `plan`, `mesg`, `tty`, `wall`, `talk`, `talk_read`, `talk_listen`,
`talk_end`, plus `get_poll_status` (the cadence is this process's configuration,
the counters are biffd's `status`). Each family registers from its `NAMES`
(`server/daemon_tools.py`, `daemon_write_tools.py`, `daemon_talk_tools.py`) and
`McpAssembly` replaces the in-process tools of the same names. What only this
process can do it does around the call: the plan-gate marker (`plan`, DES-135),
the SessionStart wall marker, the display and the spoken wall
(`wall`), the status-line flag (`mesg`), the claimed name for talk hints (`tty`).
`talk_listen` looks at biffd every quarter second until something arrives; events
replace the look in the channel step. After a talk call this process empties its
own held talk state, so the description does not keep a `[TALK]` marker for mail
biffd handed over (a pending invite from the one talked to is answered here too).
A read that finds nothing at biffd reads what this process's own subscription
holds, since a frame can arrive before biffd subscribed.

Requests are repeated after a lost connection only when they are looks or a
`read`; a `write`, `wall` or the like fails with a message that says it may have
been carried out, because biffd may have done it and a repeat is a second
message. The SessionStart wall marker is cleared only by a wall the caller
cleared: a look finds this repo's wall alone. `get_poll_status` asks biffd only
in an enabled repo, so a disabled one is not announced as a live session.

Three behaviours moved into the engine because the MCP text won where the two
differed: an empty `write` address is answered in text (`WriteRouter.find`), an
invalid `tty` name reads `Error: ...`, and `wall` posts from the session's tty
name and takes a `repo`. biffd now counts a request as the session's activity
(`Methods.call`), so the tools no longer stamp it themselves.

**Layers.** `server` may import `client`, as `docs/design/biffd.md` says
("Package layout"); the policy change landed alone, as oo-ratchet requires.
`server/mcp_link.py` has its own small reply type (`Reply`: text, data, how
much mail is left) instead of the CLI's `WireResult`, which lives in the `cli`
layer; the two can be one type when the in-process server is deleted.

**Rejected.** Replacing each in-process tool's `fn` after registration: it keeps
the descriptions without copying them, but swaps a function behind a built tool.
The daemon tools register under the same names and descriptions, and the
parameter documentation (the `Args:` blocks FastMCP reads) is copied until the
in-process tools are deleted; a test fails if the two servers list a tool
differently.

## DES-100: biffd Gains What `biff mcp` Needs to Become a Thin Client

**Date:** 2026-11-27
**Status:** SETTLED
**Topic:** The first group of daemon additions for the final switch of
PL-1670: `plan` `source`, the heartbeat's activity stamp, relay counters on
`status`. Detail: `docs/design/biffd.md` "Methods the `biff mcp` client needs".

**Decision.**

- `plan` takes `source` (`manual` default, `auto`). The engine owns the rule
  that an auto plan never replaces a non-empty manual one, and says so with the
  text the in-process tool returns (`Plan unchanged (manual):`) and
  `"unchanged": true`. The in-process MCP text is the oracle (ruling F5).
- The daemon's per-session heartbeat reads `<unread_dir>/<session_id>.active`
  and passes its mtime to `relay.heartbeat(key, at)`, as `HookActivity` does in
  process (DES-097). The daemon derives the path from the hello's session id and
  its own unread directory; no client supplies a path (ruling F2). Moving the
  heartbeat to the daemon without this would have brought DES-097's bug back:
  the failing test is the DES-097 scenario (row ten minutes stale, stamp one
  minute old, idle must read about one minute).
- `status` reports `relay_counters` (`attempts`, `timeouts`) for relays that
  count requests, replacing `get_poll_status`'s in-process read. The counters
  are those of the daemon's relay for the repository, shared by its sessions.

**Rejected.**

- *A path param on the heartbeat or hello.* It would let a client make the daemon
  `stat` an arbitrary file.
- *Importing `HookActivity`.* It lives in `biff.server`, which the daemon layer
  may not import; it is deleted with the in-process path, and `ActivityStamp`
  replaces it.

**Model.** `docs/specs/presence-heartbeat.tex` models both transitions.
`HeartbeatCommit` is the compare-and-set that moves `last_tool_at` forward to
the stamp only; `PlanWrite` and `PlanRefused` are the plan rule. Each is one
compare-and-set on the row's revision, in the code as in the model:
`Relay.update_session_if` reads the row, applies the change and writes it, and
a manual plan that lands after an auto write read the row fails the write; the
retry (three tries, then `SessionChangedError`) reads the manual plan and keeps
it. The model's goal for the stamp is a heartbeat that moved the clock past the
value it read (`beatAt > seenTool`), which no biff call can have caused, since
a call between the read and the commit makes the commit fail.

## DES-101: A Harness Session Ends in the Daemon, on Request or at Retention

**Date:** 2026-11-27
**Status:** SETTLED
**Topic:** The `end` method and the retention sweep for harness sessions, the
second group of daemon additions for PL-1670. Model:
`docs/specs/claude-session-end.tex`. Detail: `docs/design/biffd.md`.

**Decision.**

- `end` (no params) ends the caller's own session. It first refuses new requests
  and waits for those running (a request already running would write the row
  back), then runs the effects in this order, each idempotent: forward the held
  and unread mail to the user mailbox, delete the row (new mail stops routing
  here), forward again (what was accepted while the row went), release the tty
  name, append the logout. The record is dropped and marked ended only after all
  of them. A failure, a failed logout included, leaves the record and lifts the
  refusal, so there is no state in which a row outlives its record (`BadOrphan`),
  and the next `end` finishes (`rsEnding` reaches `rsNone`).
- Mail is forwarded at least once. A consuming relay gives up a message at fetch,
  so it is held in the session's outbox until it is filed in the user mailbox
  under an id derived from its own; a relay that drops in between leaves it held
  for the next attempt. (This is the A2 requirement of DES-099: the unconfirmed
  batch is forwarded before the record is dropped.)
- The name is released by `Relay.release_tty_name_if(user, name, owner)`, a
  compare-and-delete (a file lock locally, `kv.delete` at the revision the check
  read in NATS), which is the model's owner-conditioned `ReleaseTty`: the model
  keeps the old end before the new hello and checks that the owner condition alone
  is enough when the order is not kept (`claude-session-end-unordered-owned.tex`
  holds; releasing by name, `-unordered.tex`, frees the new session's name). The
  shell session end uses it too. The in-process paths that still check and then release
  (`session_registry`, `tty.py`) go with the in-process server.
- A second `end`, or one queued behind the first, answers success and does
  nothing: it compares the session object it was sent to, not the id, so an end
  queued behind a hello that reopened the id cannot end the new session.
- A connection of a replaced run is refused by the daemon's existing run check
  before the method runs (`EndRefused`).
- Retention: `ExpireClaude` runs in the session sweep for a session that is
  dormant and has been for the row's lifetime. A hello that reattaches first wins
  (the sweep re-checks under the session's guard).

**Stops.** The spec has two kinds of daemon stop. A graceful stop
(`GracefulStop`, `BiffDaemon.stop` calling `Handback.close_relays`) first lets
the reads running finish: `Uncancellable.settle` waits at most 5 s
(`Handback.SETTLE_SECONDS`) and only logs a warning for any that outlive it.
It then gives every session's held outbox back (`refile_held_mail`, by address:
a broadcast message into the user's mailbox, a session message into the
session's inbox) within 15 s in all (`Handback.REFILE_SECONDS`), and closes the
relays in a `finally`. Both budgets sit inside the 30 s the restart command
has (`Supervisor.run`). One message the relay refuses stays held and is
logged; the others are still filed. The model counts all refiled mail in
`sessN`, whatever its address, which changes no conservation count.

A read makes two consuming fetches. `SessionFetch.unread` merges the session's
own mail into the outbox before the next step can run, so that mail is never
held by neither the relay nor the outbox (`MailFetch` in the spec goes
straight to `outboxN`). The broadcast fetch takes the user's mail, which is in
flight (`flightN`, `BroadcastFetch`) until the read hands it over
(`MailHandOver`). The read holds the session's lock throughout, so an end or
an expiry waits for it: `ExpireClaude` and `EndOwnSession` need `flightN = 0`.
The plain retention statement "a dormant record at its retention enables
`ExpireClaude`" is therefore false in the model (ProB shows it), and the spec
states what holds: the expiry or the read's hand-over is enabled, and from
every such state the expiry is reachable.

Two windows remain, tracked by PL-1777. The settle timeout is modelled
(`GracefulStop` with `settled? = zfalse`, `lastStop = sTimedOut`, `lostN`): a
broadcast fetch that outlives the 5 s wait consumes the user's mail in a
process that is about to exit. The other two are not modelled: the late
broadcast fetch as a distinct step (the model has the loss only through the
timeout), and the refile deadline, where a refile that spends its 15 s budget
drops the held messages not yet filed (the stop logs the count). In the model
`GracefulStop` files all held mail and never drops it at the deadline. Both
are modelled with the PL-1777 fix, together with a spill transition that
writes the remainder to local storage. The model also cannot represent a crash
after the relay gave session mail up and before the daemon stored it: that is
PL-1753, a documented limit of the spec.

A process loss (`ProcessLoss`: a crash or kill) loses the outbox and any read in
flight, as before (PL-1753); no code path can file mail back from a dead
process. The conservation invariant counts in-flight mail, so a stop that
skips the hand-back (`claude-session-end-nograceful.tex`) violates it, and a
stop that drops a settled read's mail does too (`-noflight.tex`) or breaks
`lastStop = sGraceful => stopLost = 0` when it counts the loss
(`-noflight-counted.tex`).

**Durable records.** The code keeps the records (PL-1771, done:
`harness_records.py`, `session_restore.py`), so the spec's stops leave the
record behind (`rsStopped`) and a start deals with each record once.
`RestoreRecord` builds the session again, dormant, when its repository is
there and the relay still lists its row; retention resumes from the stored
dormant time, and a session that had a connection at the stop starts a fresh
retention. `RestoreFail` keeps the record and counts the failed start (the
code retries at 5, 15 and 45 s while it runs and at the next start).
`DropRecord` removes it, with a cause: the repository directory is gone
(`dRepoGone`, at once), the relay lists no row (`dRowGone`: the session ended
and its record outlived the end, or the row aged out while down), or five
starts in a row failed (`dFailedStarts`; the model bounds the count at 2).
`HelloFirst` is a hello that arrives before a record's restore starts, or while a failed
restore is waiting for its retry, and wins. `BiffDaemon.start` binds the listener
before it restores, so a hello can come first at the first attempt; the restore of one
record holds that session's table key, so a hello that arrives during it waits and then
attaches to the restored session, and `RestoreRecord` never replaces or rests a session
the table already holds. `RestoreFail` does not depend on the row: the relay lookup
itself can fail. The tty name ages out independently of the record, so under a
stopped record it may already be gone. A restored session keeps its row's tty name and claims
none (`PresenceRow.ensure` claims only for a missing row, and a missing row is a
drop at restore), so it may hold a row without the name's reservation. A hello
whose record cannot be written is refused, so no session exists without one.
The spec's old forgetting stops (`GracefulStopForget`, `ProcessLossForget`)
are the control `claude-session-end-nopersist.tex`: it strands mail with no
drop behind it, which violates the invariant that mail is stranded only by a
drop (`strandedN > 0` implies a drop cause).

One limit is deliberate, and stated, not repaired: the mail waiting in the
relay inbox of a dropped session stays there, because the relay is not stored
in the record and so cannot be reached from it. The model counts it as
`strandedN` (not conserved to the user), and only a drop strands. The spec's
`AG ... EF` check on a stopped record is reachability only: no fairness is stated
and no liveness is claimed. The model
also pauses the retention age while the daemon is down; the code's clock,
resumed from the stored dormant time, runs on.

**Audit status.** `claude-session-end.audit.json` reports 20 of 21 clauses
covered and one GAP (a crash during a read, which no test exercises), reconciled by reading the tests against each clause
(the z-spec audit tool was not run); its rows name them. `ProcessLoss` with no
read running is covered by an in-process kill (`_kill` in
`test_durable_sessions.py`), not a process death, so its confidence is medium;
its test kills after the read replied. Limits without a test: the
refile deadline's remainder and the late broadcast fetch (PL-1777, the open
residual: the remainder is dropped and logged, and a spill transition will be
modelled with that fix), the pre-storage crash (PL-1753), and the stranded
mail of a dropped session. The residual after this change is PL-1770: the
unconditional tty name releases in the in-process paths (`session_registry`,
`tty.py`), which go with the in-process server.

**Rejected.**

- *A path or session id in `end`.* Only the caller's own session ends; another
  session's end is the sweep's.
- *Releasing the tty name by name, or after a separate owner check.* It would free a name a new session took.

## DES-102: The Daemon Carries the Channel Check, the Arrivals Reading and the Push

**Date:** 2026-11-27
**Status:** SETTLED
**Topic:** The third group of daemon additions for PL-1670. Models:
`docs/specs/channel-check.tex`, `docs/specs/notification-mail-event.tex`. Detail:
`docs/design/biffd.md`.

**Decision.**

- The channel check crosses the daemon in four steps. A doctor's request on the
  session's check subject is accepted by `CheckHop` (an inbox reply, at most one a
  minute, a fresh 128-bit token). Every subscription of the session is sent one
  `channel_check_request` event `{token}`, and one that starts while a token is
  pending is sent it again: delivery to the client is at least once, and the
  client makes one channel event per token. `channel_ack` spends the token and
  relays one acknowledgement to the doctor's reply subject. `channel_check` lets
  the doctor ask and wait through the daemon's relay.
- `arrivals` is a read-only snapshot `{mark, unread, wall, invites, talk_pending}`
  and the `mail` event carries `{count, mark}`. The count is the relay's plus the
  mail the daemon holds; nothing is marked read.
- Push and poll are one path. `PushFeed` turns the relay's wake pokes (mail to the
  user, mail to the session, a wall) into a flag; `ArrivalPoll` runs the same pass
  on the flag or its interval. A repeated poke changes nothing and a lost one is
  covered by the interval.
- The emitter's lock and per-kind fairness (PL-1769) were already in
  `ChannelEmitter`; the tests that pin them (two wakes announce once, a bare pass
  reads every kind, mail is announced while wall work competes and while a wall is
  held) are in `tests/test_channel_emitter.py`.

**Divergence from the model.** The channel check's daemon hop has the daemon hold
the token, and the client's `SendEvent` dedup by token is the client's. The
daemon's `CheckHop` duplicates the server's `ChannelCheck` because the daemon layer
may not import the server; the server's copy goes with the in-process server.

**Rejected.**

- *One feed for the poll and the pushes, announcing from the push callback.* A NATS
  callback must not send (it is unreliable); the push only sets a flag and the poll,
  which already reads and decides, sends.
- *Importing the server's `ChannelCheck`.* The daemon layer may not import the
  server; the daemon's `CheckHop` is a second copy until the in-process server and
  its copy are deleted.
- *Acknowledging in the daemon on the event's delivery.* The acknowledgement is the
  model's, through `channel_ack`; delivery proves nothing about the model.

## DES-103: `biff mcp` and the Hooks Go Through biffd by Default

**Date:** 2026-11-28
**Status:** SETTLED
**Topic:** Migration step 5 of DES-095, in three pull requests: this one flips the
default, the next deletes the in-process server, the last deletes `biff serve`.

**Decision.**

1. **The default is `daemon`.** `McpTransport.from_settings` returns `daemon` when
   neither `BIFF_MCP_TRANSPORT` nor `mcp.transport` is set, so `biff mcp` answers
   its tools and sends its channel events from biffd, and the SessionStart and
   SessionEnd hooks open and end the session through it. biffd is installed by
   `biff install` and started by the first call that needs it, as before.
2. **The setting stays, for now.** `mcp.transport: inprocess` (or
   `BIFF_MCP_TRANSPORT=inprocess`) is the way out while the in-process server
   exists; DES-101 (the first, `mcp.transport` one) says the setting is removed in
   the last PR of the migration, and it goes with the in-process server in the next
   PR, not before: removing it here would leave no way to run the code that is
   still there. A value that names neither transport is still refused by name.
   **Superseded by DES-107:** the setting is removed; a leftover `mcp.transport`
   or `BIFF_MCP_TRANSPORT` is logged and ignored, not refused.
3. **`--data-dir` and `--relay-url` now need the setting.** biffd resolves the relay
   from the repository, so with the default they are refused by name, with the
   remedy (`mcp.transport: inprocess`), as DES-101 decided. They go with the
   in-process server.
   **Superseded by DES-107:** both flags are removed; passing either is a usage
   error (exit 2).
4. **The suite pins the in-process transport.** A test that went through biffd by
   default would start a real biffd on the machine, so `tests/conftest.py` sets
   `BIFF_MCP_TRANSPORT=inprocess` for every test; a test of the daemon transport
   sets `daemon`, and the default is tested on the settings alone.
   **Superseded by DES-107:** the pin is gone. An autouse fixture makes every
   client reach only a running biffd, and a session-end check fails the run when
   a `biffd` of its own is left.
5. **Relay settings in the environment work.** biffd is seeded with the
   `BIFF_RELAY_*` variables of the process that starts it and admits a client whose
   own equal them (DES-104), so runners that hand biff its relay in the environment
   (Devin, CI, the agent containers) no longer pin `inprocess`, and `biff mcp` has
   no launch refusal for them: the daemon's admission rule is the one place that
   refuses a conflicting value. A hook that cannot open its session logs why and
   says so in the SessionStart context. A SessionEnd that biffd refuses (relay
   settings that differ) ends nothing and removes nothing, because
   biffd was reached and reads no sentinels: it logs at ERROR, writes the
   refusal to stderr and exits 1 (an unconfirmed end does too). The wrapper script
   detaches the call and discards its output and status, because Claude Code
   cancels a SessionEnd hook that is still running, so the refusal is seen in
   `biff.log` or in a run by hand. Only a biffd that was not reached, or holds no such
   session, falls back to the sentinel cleanup (**superseded by DES-107:** it
   removes the session's local files and writes no sentinel). The channel feed,
   when biffd
   refuses it or cannot be found (not installed, a corrupt port file), logs each
   distinct cause once, sends the model one `notice` event naming the cause, saying
   channels are not live, that biff's tools use the same refused connection (so it
   must not poll) and to tell the user to run `biff doctor`, and keeps trying every
   60 s, so a repair (`biff daemon restart`, `biff install`) brings the events back
   without a new session. The server instructions tell the model to poll only when
   a startup note says channels are not live; this notice is not one, because
   polling would go through the refused connection too.
   Nothing falls back to the in-process server. `--data-dir` and `--relay-url` are
   refused by the default with a message that says the default changed and names
   the remedy (drop the flag; set `BIFF_RELAY_*` where biffd is started).
6. **Still hybrid.** Under the default `biff mcp` also builds the in-process state
   and opens its own relay connection for the tool descriptions, the status line and
   the display queue (the tools and the channel events come from biffd, DES-102).
   Dropping that connection is the first change of the PR that deletes the
   in-process server, not this one. DES-106 drops it.

**Rejected.**

- *Removing the setting here.* It selects between two servers, one of which is
  deleted by the next PR; a setting with one value is dead, but a PR that deletes
  the setting and the server together is the larger, riskier change this split
  avoids.
- *Falling back to the in-process server when biffd cannot start.* A person would
  believe the daemon is in use; DES-101 refuses to fall back, and so does this.

## DES-103 follow-up: `biff serve` Is Deleted

**Date:** 2026-11-29
**Status:** SETTLED
**Topic:** The last of the three pull requests DES-103 promised (PR 699, PL-1670
part 3).

**Decision.** `biff serve` (HTTP on port 8419, `--host`, `--port`) is deleted.
`biff mcp` is the one command that starts the MCP server. With it go
`McpServerOptions.transport`, the `uses_biffd` stdio guard, the transport argument
of `CallerPolicy.for_launch`, and the uvicorn log forwarder; the stdio completion
line is logged directly by `stdio_lifecycle()` with the same text and logger.

**Why.** Nothing launched it: the plugin, the hooks and the docs use `biff mcp`.
DES-101 already recorded that the HTTP server has no caller identity to give biffd.

**Rejected.** Keeping HTTP behind a caller-identity shim: it would add a way to
mint caller identities that biffd's session binding exists to prevent, for a
transport no one runs.

**User-facing effect.** `biff enable` removes the `Bash(biff serve)` and
`Bash(biff serve:*)` ask rules from `.claude/settings.local.json`, and from
`.claude/settings.json` with `--scope project`, printing one line per removed rule
with its file; a bare `biff enable` never writes the tracked file and names the
rules left there. Repos that track `Bash(biff serve:*)` in `.claude/settings.json`
(ethos, lux, agent-image) see a tracked-settings diff on their next
`biff enable --scope project`.

## DES-104: biffd Is Seeded With the Relay Settings of the Process That Starts It

**Date:** 2026-11-28
**Status:** SETTLED
**Topic:** Amends DES-095 item 6 (identity and environment). Which `BIFF_RELAY_*`
settings biffd serves, who may use them, and what a restart does to the sessions
opened under them.

**Problem.** biffd resolves every session in its own process, so it cannot see a
client's `BIFF_RELAY_URL`, `BIFF_RELAY_TOKEN`, `BIFF_RELAY_NKEYS_SEED`,
`BIFF_RELAY_USER_CREDENTIALS` or `BIFF_RELAY_TLS_HANDSHAKE_FIRST`. Until now biffd
deleted those variables from its own environment at start and a client that set any
of them was refused, so an agent container or a Devin session that hands biff its
relay through the environment could not use the daemon at all.

**Decision.**

1. **The starter's environment is the seed.** A biffd started by a client (the
   detached start used where there is no service manager, as in an agent
   container) inherits that client's environment. biffd keeps its `BIFF_RELAY_*`
   variables and the session resolver reads them as it always has, so the existing
   repo gate (`relay.allow_env_override`, a committed relay wins) is unchanged.
   `BIFF_USER` and `BIFF_OWNER` are still removed: those name a person. The secret
   reaches biffd by environment only: the start command line is `biffd --port N`,
   and no log line, error message or file carries a value or a digest of one.
2. **The seed must be whole.** biffd refuses to start (exit status a unit does not
   retry) when a credential has no `BIFF_RELAY_URL`, when more than one credential
   is set, or when a key or credentials path is not an absolute path to an existing
   file. The message names variables only. Credentials without a URL would
   otherwise go to whichever relay a repository's committed configuration names.
3. **Credentials go only to the seeded URL, on every path.** A session that holds a
   seeded credential and whose relay URL is not the seeded `BIFF_RELAY_URL`
   (compared in normal form: trimmed, no trailing slash, case folded) is refused.
   The check lives in the one resolution step, `CredentialsHomeResolver`, which
   wraps the resolver that the hello, the restore at start, the sweep and the spill
   replay all use. A restore it refuses keeps the record dormant, a sweep leaves the
   session alone and a replay leaves the mail unfiled, each with a log line that
   names variables, never values. A key or credentials file is compared by its
   resolved path (`os.path.realpath`, in the process that reads it, so a relative
   path means the file under biffd's directory), so a symlink, `..` or relative
   spelling of the seeded file is that file. biffd also records the (device, inode)
   of each seeded file at start and stats a session's credential file when it
   checks, so a hardlink, or a symlink re-pointed after the start, is the seeded
   file too. A file that cannot be read is not the seeded one, and is logged by
   variable name.
4. **A client must equal the seed, in both directions.** `Hello.relay` maps each
   `BIFF_RELAY_*` variable the client sets to a SHA-256 digest of its value in the
   form the relay configuration reads (a TLS flag is its parsed true or false, and
   a value the configuration ignores is no setting). The hello is left plain when
   no variable is set. biffd admits a client only if its set of variables and every
   value equal its own seed. Anything else is refused with `bad_hello`, naming the
   variables biffd was started with, the ones the client sets and the ones that
   differ, never a value. A client with no settings is refused by a seeded biffd,
   because it would otherwise be served silently by relay settings it never chose.
   On a host with no seed nothing changes. In an agent container every process
   shares one environment, so every client matches; no agent-image change is needed.
5. **The seed is visible.** The hello reply (`DaemonClient.relay_seed`),
   `/health`, `biff daemon status` and `biff doctor` give the variable names and the
   relay host (no userinfo, no value).
6. **A hello that only ends a session is not compared.** It resolves no relay and
   sends no credential: it attaches to the session on the relay it was opened on.
   Refusing it would strand a session whose end hook runs in another environment
   than the client that opened it.
7. **A restart with other relay settings keeps the sessions opened under the old
   ones.** biffd's seed identity is the variable names, a display form
   `scheme://host[:port]` and one keyed HMAC over all the relay settings: the whole
   normalised URL with its userinfo, path and query, the token, the resolved paths of
   the credential files and the parsed TLS flag. The key is 32 random bytes in
   `relay-seed.key` (0600) in the run directory, made through a flushed temporary
   file and a link so a crash leaves no short file; a key that is missing, empty,
   short, a link, another user's or open to others is replaced with a warning, and
   the records then stay dormant because their hashes no longer match. What is shown
   (logs, the hello reply, `/health`, `biff daemon status`) is the names and the
   display form only. The display form is built from the text after the last `@`;
   it is `unparseable` when a `/`, `?` or `#` comes before that `@`, or the host or
   scheme has a character outside `[a-z0-9.:\[\]-]`, so userinfo and control
   characters never reach it, and the HMAC still tells such URLs apart. biffd
   writes the identity to `relay-seed` (0600) in its run directory. A start whose
   identity differs from the file's logs a warning that names both display forms
   when the names or host differ and says only `credentials or path differs`
   otherwise, never a value. The old state in that note is rebuilt from a strict
   parse of what the file holds, never copied: text that is not in the current format
   (an older one, or edited by hand) yields only `the relay settings changed`. It
   is reported in `/health`, `biff daemon status` and
   `biff doctor`. Each harness session record carries the identity it was opened
   under; `SessionRestore` keeps a record whose identity differs from the running
   biffd's dormant, with a log line, and brings it back when biffd is started with
   it again. A restore never reads "no row on this relay" as "the session ended"
   when the relay is not the one the session lives on. A record kept dormant for the
   seed starts a clock the first time it is seen, and is dropped, with a log line,
   once it has been dormant for longer than a relay row lives
   (`RETENTION_SECONDS`): the session is gone from any relay by then. Before this, a
   unit-started biffd came up unseeded, or a client started it on another relay or
   account, re-resolved every kept session there, found no row and deleted the
   record.

**Known limit.** A biffd started by a service manager (a systemd or launchd unit)
does not inherit a client's environment, and exporting a token to the manager would
expose it to every process of the user. Such a biffd is seeded with nothing, so a
client that carries `BIFF_RELAY_*` is refused naming them. Run that client's relay
through `.punt-labs/biff/config.local.yaml`, or stop the unit and run
`biff daemon serve` from the environment that sets them.

**Limits of the hash.** The HMAC protects copies of `relay-seed`, the records, logs
and status output that leave the run directory; anyone who can read `relay-seed` can
read `relay-seed.key` beside it, which is acceptable because both are the user's.
Every hello carries a bare SHA-256 of each relay variable's value, over the
authenticated loopback connection, so a client and biffd can compare settings. A
per-connection nonce in the challenge with the client sending HMAC(nonce, value)
would keep a bare digest of a token off the wire; that changes the protocol and is
not done here.

**Not covered.** The digest of a key or credentials path covers the path string,
not the file, so a rotation under the same path is not noticed, and an open session
is not admitted again after one until biffd restarts. Absolute and existing paths
(item 2) remove the relative-path ambiguity. CLI session records carry no seed identity, so after retention a sweep under a
changed seed resolves them on the new relay, releases there and expires the record
while the original row waits for its relay TTL. Tagging them and skipping the sweep
when the tag differs is tracked as a Bug (repo:biff).

**Rejected.**

- *Sending the values in the hello.* A secret would cross the socket and sit in a
  frame biffd could log.
- *One relay per session, resolved from the client's values.* biffd holds one relay
  connection per target; per-session credentials are the per-user key design
  (`docs/design/trust-model.md`), not this one.
- *Keeping the refusal of every `BIFF_RELAY_*` client.* It left the agent
  container with no daemon path.
- *Admitting a client that sets nothing.* It is served by the seed with nothing on
  the client side saying so, and a restarted biffd moves it to another relay.

## DES-105: Project Policy and Checkout Activation Are Separate

**Status:** Settled
**Supersedes:** DES-052's single activation marker

Project enablement retains the committed marker, guide, permissions, and CI
workflow. Local enablement uses ignored files and no CI workflow or Git hooks.
An opt-out takes precedence over a local disable, then the project marker,
then the local marker. Missing ignore rules are installed in Git's local
exclude file rather than editing a tracked file.

Biff adopts the local default immediately, matching Ethos, Lux, Vox, and Punt
Kit rather than staging the change over two releases as described in TED-32.
Existing project activation stays in effect. Team provisioning and rollout
scripts must select `--scope project` explicitly. The permission rules are
unchanged and ordinary commands continue to work without new prompts.

## DES-106: A Daemon-Held `biff mcp` Process Opens No Relay Connection

**Date:** 2026-11-28
**Status:** SETTLED
**Topic:** Part 2a of DES-103 item 6. Where the tool descriptions, the status file
and the spoken wall of a session biffd holds come from, and what that deletes.
`docs/specs/biffd-attach-gate.tex` models it (fuzz type-checks it; ProB: 22 states,
161 transitions, no counter example).

**Decision.**

1. **What arrived is biffd's to say.** `DaemonDescriptions` sets the
   `read_messages`, `wall` and `talk` descriptions, writes the status file and speaks
   a new wall from an `ArrivalsSnapshot`, the reply of biffd's `arrivals`. A snapshot
   comes from the channel feed on each event biffd pushes (the feed subscribes for
   every bound session, with channel mode on or off) and from a request after each
   tool call. The process's relay is `DormantRelay`, so nothing in it can dial.
2. **Snapshots are ordered by ticket.** The feed's connection and the tools'
   connection answer in either order, so each request takes a ticket and a snapshot
   asked for earlier than one shown is dropped (`DropStale` in the spec).
3. **`arrivals` grew `plan`, `phase`, `partner`, `partner_tty`.** The status file's
   plan and the connected-conversation description used to come from the relay and
   from the process's own talk subscription.
4. **Deleted:** `RelayGate` and every place it was passed (`DaemonCalls`,
   `DaemonChannelFeed`, `NatsRelay`, `RelaySelector`), `ServerState.relay_open` and
   `accept_biffd`, the poller of a daemon-held session, and the mirror of the talk
   state its tools kept. With no dial there is nothing to gate: the earlier rule that
   credentials go only to the seeded relay (DES-104) holds because this process
   holds none.
5. **Kept:** `mcp.transport: inprocess` and its poller, unchanged; its removal is
   the next part.

**Rejected.**

- *A relay adapter that answers `get_unread_summary` and `get_wall` from the
  snapshot, so the old poller runs on it.* The poller is built on subscriptions and
  filesystem watches of a relay; faking those keeps the poller and hides that
  biffd already pushes the events.
- *Polling `arrivals` on a timer.* The feed already receives the push; a timer
  adds latency or load for nothing.
- *Having biffd write the status file.* It belongs to the harness's hooks and the
  status line reads it by session id; moving it changes the file's owner, which is a
  separate decision.

**Refresh rule.** Every daemon tool that reads or changes what the display shows
(`who`, `finger`, `last`, `write`, `plan`, `mesg`, `tty`, `wall`, `read_messages`)
refreshes AFTER its own call, never before, so a failed call has no display side
effect and the display shows the state the call left. The refresh uses the
read-only path (`McpLink.look`), a connection beside the tools' own, because biffd
counts a read delivered at the session's next request on the tools' connection: a
timer, a feed event or a refresh must never settle mail the process may still lose.

**Looking connections.** `McpLink.look` keeps one connection per session id beside
the tools'. A look for another session, and the feed's move to a new session, close
the old session's: an open connection is an attachment, and biffd neither expires nor
hangs up a session that has one. A link closed while a look was opening closes that
connection instead of keeping it, and a late failure closes only the connection that
failed, never one that replaced it.

**What a sender may write in a description.** The model reads descriptions as
instructions, so words another session chose (a partner, an inviter, a wall's sender
and text) appear only inside quotes, on one line, bounded (40 characters; a wall's
text 200), never as bare sentence text. A `talk` address to run is given only when
the user and tty fit the grammar the `talk` tool resolves (a handle token, and a tty
name or routing id as `biff.tty` validates them); otherwise the hint says a partner
is connected and quotes the label. The description of an unreadable wall logs the
field names and error kinds, never the text, once per cause.

The accept command is built once, in `PendingInvite.accept_command`, from the user
handle and the tty or routing id after `biff.tty.is_talk_address`, and is empty when
either fails; the description, `talk_read` and the terminal banner print it only when
it is not empty, and key their once-only announcement on the sender and tty, never on
the command. `SenderText` (render layer) quotes names in the descriptions and in the
`talk_read` header. The `who`, `finger`, `last`, `read_messages` and wall-read
renderers print an address bare only when the raw text, before any filter, fits the
`user:tty` grammar and is 40 cells or fewer; otherwise the raw text is quoted with
non-printable characters written out (`kai` plus a zero-width mark shows as
`"kai​"`, and a typed backslash is doubled so it cannot pass for an escape).
Host, launcher, directory, display name and kind in `finger`, and the HOST column of
`who` and `last`, are bare only when they are one token or one path with no space,
and quoted otherwise. Every identifier regex of the package is applied with `fullmatch`, because
`$` also matches before a final newline.

**Invalidation.** biffd's arrival poll says `unread` (the count now), with no notice
or voice, when the count falls with the mark unchanged (mail read elsewhere) or an
active wall goes. It reuses the existing kind because an older client's event model
rejects an unknown one. A client answers any event by reading the session again.

**Expiry.** biffd sends no event when a talk invite expires. The display keeps the
time each listed invite was first seen and sets one timer at the earliest end among
the wall and those invites (`PENDING_INVITE_TTL`, 300 s, after first sight: an invite
is listed no earlier than it was queued, so it has expired by then). Mail arriving
meanwhile does not start the wait again. When the timer fires with invites listed the
display asks biffd; if biffd cannot be asked or its reply cannot be read, it redraws
the held snapshot with the expired invites and wall removed and sets the timer again.
A session change or a close forgets the held snapshot, so nothing of the old session
is ever redrawn. The inbox mark is a stream position and is not capped; counts are.
A name the user gave with `tty` wins over a held snapshot's older name until biffd's
row shows it.

**Limits.** With two talk partners the `talk` description shows only the one
`partner` biffd reports. A reply of the wrong type or with a field missing is logged
once per cause and the last good display is kept, as a failure to ask is. Every text
field is cleaned of terminal escapes and bounded (200 characters; a wall 512), and a
count is a whole number up to a billion. The display stops with the feed (`close`)
and draws again when the feed follows a session (`open`).

**One version.** biffd and the plugin ship together, and no client reads an older
biffd's reply: biffd always sends every `arrivals` field, and `ArrivalsSnapshot.of`
refuses a reply missing one (`ValueError`, said once per cause, the last good display
kept). A biffd still running from before an upgrade is restarted with
`biff daemon restart`.

## DES-107: `biff mcp` and the Session Hooks Are Daemon-Only

**Date:** 2026-11-29
**Status:** SETTLED
**Topic:** The product half of deleting the in-process server (PL-1670 part 2b): what
the user can no longer choose, and what the hooks do without a reaper.

**Decision.**

1. **Product cut first, code deletion last (D1).** `biff mcp` and the hooks go
   through biffd and nothing else. `create_server` and the in-process branches under
   it (`served_by_biffd=False`, the poller, heartbeat, KV watcher, reaper and
   sentinel writes) stay for the tests that still build that server, and are
   deleted in the follow-up unit once those tests run on the daemon rig. The only
   production caller of `McpLaunch.state` passes `served_by_biffd=True`.
2. **A leftover transport setting is ignored with a warning (D2).** A config with an
   `mcp:` section naming `transport`, or a set `BIFF_MCP_TRANSPORT`, still starts:
   biff logs one WARNING per process and per setting, `biff doctor` lists it under
   "MCP transport", and the SessionStart note names it to the model. The value is
   never repeated. An unreadable config file is named too, because a stale setting
   in it would not show. Refusing to start was rejected: it breaks a repo that
   pinned `inprocess` for a setting nothing reads any more.
3. **The sentinel fallback of SessionEnd is deleted (D3).** biffd reads no sentinels,
   and with the reaper unreachable nothing would. When biffd is not reached or holds
   no such session, the hook removes the session's local files (the marker by the
   session's routing id, never by what the handle says), says on stderr that the
   presence row may linger until biffd's retention sweep, and exits 0. A refused
   or unconfirmed end keeps the files, as before.
4. **A resumed run keeps its files.** `claude --resume` reuses the session id. The
   opener writes the handle, then the run that wrote it, then the marker; an ending
   hook that finds another run recorded leaves everything alone. With no run
   recorded, a handle written more than 2 s after the hook started counts as the
   newer run's.
5. **`--data-dir` and `--relay-url` are removed from `biff mcp`;** the relay comes
   from the repo config or `BIFF_RELAY_*` in the environment that starts biffd.

**Rejected.**

- *Deleting the in-process server in the same pull request.* About 760 tests build
  it; porting them to the daemon rig is the larger change and goes first.
- *Keeping the sentinel write for a missing biffd.* Nothing would read it.

## DES-108: Every Talk Line Goes Through One Outbox, and a Read Loses Nothing It Took

**Date:** 2026-12-03
**Status:** SETTLED
**Topic:** How a talk's outgoing lines (an invite's first line, an accept's line,
typed lines) are sent and reported, and what a talk read keeps when it is cut off
(PL-1877). Spec: `docs/specs/talk.tex` (the outbox: `owed`, `sending`).

**Decision.**

1. **One outbox per talk holds every outgoing line.** `Outbox`
   (`talk_outbox.py`) is an ordered queue; `TalkLines` gives each talk a new one
   (`renew`) and closes the old. An invite's first line, an accept's line and a
   typed line all join it with `add`. Only a drain sends, one line at a time and
   in order, holding the lock, so no line overtakes another and none is sent
   twice at once. Every outbox of a session shares one lock, owned by
   `TalkLines`: a new talk's line waits for the last talk's line still in
   flight, so a session has one line on the wire at a time. A talk holds the
   lock through `Outbox.holding()`, which marks that outbox as the holder;
   `drain_if_free` skips only when its own talk's drain or accept holds the
   lock and otherwise waits, so a read never skips its line because another
   talk's line is in flight. An accept takes the
   lock before it looks at the outbox and holds it while it publishes, so a line
   our invite has in flight finishes first, and no line goes before the accept
   decides whether the talk happened. The accept captures its talk's outbox and
   partner before it waits: if the talk ended while it waited, it publishes
   nothing, puts its line into that closed outbox (reported `not_sent`), and
   restores the invite; a cancellation while it waits restores the invite,
   queues its line in that outbox so the rollback reports it, and undoes the
   accept. A drain asks whether the talk's lines may go (`ready`) with the lock
   held and before each line: `send_queued` asks whether the session is still
   connected, because a failed accept returns the session to its invite with
   the same outbox, and a drain that waited across that must leave the lines
   for their accept. Its line is addressed to the partner it was accepting,
   never to a talk that began while it waited. `Outbox.holds` covers waiting, in-flight
   and already-gone lines, so an accept's line the same as one our invite sent
   or is sending is not queued again.
2. **Each line settles once, and the drain decides how.** Sent: reported `sent`.
   Refused by the relay: back at the head of the queue, so it goes first on the
   next drain. Cut off (a cancellation or a bug): the publish carries a
   `Handoff` that `TalkFrame.publish` marks just before it hands the frame to
   the connection. Marked, the line is reported `maybe_sent` and never sent
   again, because the relay may hold the frame. Unmarked, the frame never
   reached the connection, so the line is treated as refused: back at the head,
   or `not_sent` if its talk has ended. An accept cut off after its handoff
   keeps the talk connected and the invite consumed, since the partner may
   hold it; before its handoff it rolls back as a refused accept does. An
   invite carries a `Handoff` too: cut off before it, the session returns to
   idle, since the partner never got the invite; after it, the invite stays
   out. Dialling can outlast the invite's talk (another call ends it, or the
   partner's own invite connects it), so `Invitation` (`commands/_talk_invite.py`)
   acts only while the session is still inviting in the talk it began: the
   `Handoff` is given a `still_wanted` check that `TalkFrame.publish` asks with
   the connection in hand, so an overtaken invite is never handed over, and a
   failed or cut-off invite rolls back only its own talk and replies with only
   its own lines' reports. The frame's subject is named before the handoff is
   marked, so an address the relay rejects counts as never sent. Closing the outbox
   when its talk ends reports each waiting line `not_sent`; a line in flight then
   reports what its publish did. `LineReports` keeps every outcome until a reply
   or a read takes it, and each report names its partner, so a report from an
   ended talk is never read as a later talk's.
3. **biffd drains on the accept.** The talk feed starts the drain as its own task
   (`TalkLines.sending()`, bound to the outbox current at the accept), so a
   publish that must dial holds no later frame, and then announces the accept. A
   client woken by the announcement may read while the line is in flight; that
   read names it as not gone yet (`waiting`) and the next read reports it.
4. **One wording per outcome.** `LineNotes` owns the sentences for `sent`,
   `not_sent`, `maybe_sent`, a waiting line, a line waiting for their accept and
   a line on its way as the talk ended; the MCP tools and `biff talk` differ only
   in the warning mark, the escaping, and where a later report shows. The wire
   carries `reports` (`LineReport`: `line`, `partner`, `outcome`) and `waiting`.
5. **Joined is read when the reply leaves.** biffd marks a `talk` reply `joined`
   only if the session is in the talk the call addressed at that moment; `biff talk`
   enters a conversation on that mark alone.
6. **Replies are read strictly.** `WireResult` and `Reply` forbid unknown fields and
   require `data`, `error` and `text`; `TalkReading.parse` requires every field. An
   unreadable reply raises `UnreadableReplyError` naming `biff daemon restart`
   before any mail is confirmed. There is no compatibility path: every machine runs
   one release.
7. **A read loses nothing it took.** `TalkReadout.take` drains, then sends what is
   owed. A cancellation during those sends puts the drained frames back at the head
   of the queue (`TalkState.requeue`) and re-raises. A drain that saw the partner's
   end has reset the talk, so it owes no send and has no point to be cut off at.
8. **The mutual accept stays owed until it goes.** The drain records the accept a
   higher-key glare owes on `TalkState` (`owed_accept`); every read retries it, and
   only a successful send or the talk's end clears it.
9. **A typed line never overtakes the first line.** `send_line` queues the typed
   line behind every line before it and drains; while the relay refuses the head
   the typed line waits too, and the reply says so and not to send it again.
   `send_line` claims its line's report (`LineReports.claim`) until its reply
   is built, so a concurrent read does not take it first and leave the typer's
   reply silent; a read and an end still take every unclaimed report. The
   accept takes no claim: an end that races it must be able to name the
   accept's lines.
10. **A cancelled description refresh never costs a reply.** The MCP talk tools
   return the reply and refresh tool descriptions in a separate task.
11. **A typed line is only ever a line.** `biff talk` sends each typed line as a
   `talk` request with `line: true`. biffd (`_TypedLine` in `commands/talk.py`) matches the address
   against the partner the session connected with, by name and display tty, with
   no presence lookup and never an accept: a partner who renamed their tty or whose
   presence lapsed is still the one talking. It sends the line into that live talk,
   refuses it once the talk ended, saying so, and refuses a line addressed to anyone
   else while the talk goes on. Without the flag, a line typed after a read took the
   partner's hangup reached the idle dispatcher and became a new invite, or
   accepted a waiting one. The agent's `talk` tool keeps the dispatcher: an agent
   names its intent per call.
12. **An unreadable answer still shows what it carried.** `UnreadableReplyError`
    keeps biffd's text (`taken`) apart from the reason. `biff talk` shows the
    reason once across repeated unreadable readings, shows each reading's lines,
    and names a typed line it cannot confirm as one that may or may not have been
    sent. An invite whose answer is unreadable is not ended by `biff talk`, since
    the session may hold another terminal's talk; the complaint says biffd ends
    whatever it began when `biff talk`, its last client, exits. Every `Error:` line,
    and every reply, note and lost-connection text `biff talk` or `biff watch`
    prints, is cleaned line by line (`SafeLines`), since `terminal_safe` alone would
    join biffd's lines into one.
13. **An invite put back is reaped on its deadline, and says why it is gone.** A
    failed accept restores the invite it took with its first arrival;
    `PendingInvites.restore` ages the set at once and answers `Restored`: kept,
    superseded by an invite from another session of the same user, dropped by the
    full list, or expired. Kept means the very invite taken, by session key, not
    any invite from that user. An expired invite is named as expired even when the
    list was also full. The accept's reply says to try again only when it was kept;
    when superseded it gives the command that accepts the newer invite, since "try
    again" would invite the old session or accept one never answered. That command
    is `PendingInvite.accept_command`, never the newer invite's tty as sent: an
    address outside the `talk` grammar leaves the command out, so the sender's text
    never reaches the reply. Otherwise the reply names the cause and asks for a new
    invite.
14. **A failed accept made while inviting returns to that invite.** Made while our
    own invite to the same partner is out, the accept queues its line behind the
    invite's in the same outbox (a line the same as one the invite queued, has
    in flight or already sent goes once); on
    failure `TalkState.resume_invite` restores the inviting phase and partner and
    the outbox keeps both lines, so their accept of our invite sends them, the
    invite's first (talk.tex `AcceptRefusedWhileInviting`). Rolling back to idle
    instead left our invite out on their side with nothing to take their accept, so
    they connected to no one. A failed accept from idle closes the new talk's
    outbox, reporting its line `not_sent`; a failed re-accept in a live talk still
    sends its line there.

**Rejected.**

- *Sending the line with the invite.* The invite carries no text by protocol, so a
  partner who never accepts never sees the line.
- *Ignoring unknown reply fields for a newer biffd.* Compatibility code needs
  explicit approval, and the release upgrades every machine at once.
- *Reporting a held line as "relay unreachable".* "Not gone yet" covers a line in
  flight and a refused one with the same promise, true in both: the next drain
  sends it.
- *Flags per kind of line.* The first design kept the invite's first line in
  `TalkOpening` (held, sending, superseded) and an accept's line apart as a
  pending flag, each with its own send and its own settle paths. Each new case (a
  glare accept, a refused line, a re-accept, a talk ending mid-send) needed new
  flag combinations, and lines could overtake each other or be dropped when one
  kind superseded another. One ordered queue with three outcomes makes order and
  exactly-once reporting properties of the queue, not of each caller.

## DES-109: The Layers Become a Component x Ring Grid

**Status.** Amends DES-088. Approved by the operator, 2026-12-04. The standard is
`docs/design/package-structure.md`; the placement of every module is
`docs/design/grid-map.csv`.

**Decision.** The 13 layers of DES-088 (`kernel`, `wire`, `engine`, `render`,
`commands`, `server`, `plugins`, `service`, `claude_code`, `client`, `daemon`,
`cli`, `testing`) are replaced by named layers on two axes. Components:
`core` (shared), `client` (the per-session `biff mcp` process and its
biffd-facing code), `daemon` (biffd, its commands and the MCP tool logic) and
`tools` (the command line, hooks, installer, `biff doctor`, plugins). Rings,
inside out: `domain`, `application`, `adapters`, `entry`. A layer is
`<component>_<ring>`; `testing` stays its own layer.

A layer may import the layers of its own component and of `core` at its ring or
inside it. `tools_entry` may also import every client and daemon layer. No layer
imports `testing`. Client and daemon never import each other. Each
`biff.plugins.<tool>` adapter stays a layer of its own, `tools_adapters_<tool>`,
so sibling adapters cannot import each other. Only `tools_entry` and `testing`
import an adapter layer, so shared tools code never imports a plugin adapter. One
`oo-ratchet layers` run gates all of it, including imports between components.

`tests/test_layer_policy.py` derives every layer's `imports` from those rules and
asserts the `pyproject.toml` table equals the result. It also checks that
`docs/design/grid-map.csv` lists every module once with the layer
`pyproject.toml` gives it, that each placement marked a judgement carries its
reason, and that `.punt-labs/oo-ratchet/rings.toml` agrees with the grid.
A module takes the layer of its longest matching prefix, and a package prefix
covers every module under it, so a new module in a package is assigned the
package's layer and the gate does not flag it. `test_every_module_keeps_its_layer`
and `test_grid_map_covers_every_module_once` catch it instead, until someone
places it in `grid-map.csv` and `tests/layer_map.json`. A baseline that grows
with the policy change is accepted only by oo-ratchet 0.9.3 or later, run with
`--allow-config-change` on a PR labelled `layers-policy-change`.
`make design-rings` runs the advisory four-ring design check with that file.
`[tool.oo-ratchet.goal]` tables report the distance to the target for the layers,
design, oo, coupling and suppressions checks in advise mode.

**Why.** Keeping `client` and `daemon` apart keeps the per-session process small:
a `biff mcp` process that imports the relay carries the relay. The old table
could not say that, because `engine` held both the relay and the types the client
needs, and `client` could import only `kernel` and `wire`. A grid states it once
and gates it in the same run that gates every other import, so cross-component
imports are visible in the baseline rather than in a second tool. The ring axis
adds what the old stack mixed in: whether a module does IO.

**Rejected.**

- *Four rings only.* It says where IO is but not which process a module belongs
  to, so the client rule cannot be written. The ring axis survives as the
  advisory `rings.toml` check.
- *Separate ratchet runs per component.* Each run sees only its own imports, so an
  import from one component into another would pass every run.
- *Deleting the in-process MCP server first.* It removes the client-to-daemon
  imports at the cost of a large change nobody can review beside a policy change.
  The grid records those imports as baseline entries that can only shrink.
- *Placing a module where it breaks no rule.* A module that imports something
  its cell may not is a violation in the baseline. `relay.py` is `daemon_adapters`
  because its `LocalRelay` does IO, though it also holds the `Relay` protocol; the
  commands that import the protocol are the 27 baseline entries to fix by
  splitting it.

**Evidence.** 370 modules in 17 cells: `core_domain` 45, `core_application` 1,
`core_adapters` 23, `client_domain` 14, `client_application` 16,
`client_adapters` 17, `client_entry` 5, `daemon_domain` 22,
`daemon_application` 98, `daemon_adapters` 30, `daemon_entry` 4,
`tools_domain` 7, `tools_application` 8, `tools_adapters` 25,
`tools_adapters_claude_code` 36, `tools_entry` 15, `testing` 4. The 13-layer table
held 10 violations; the grid finds 201, because it forbids imports the old table
allowed (an application module importing an adapter, a client module importing the
in-process server). Of the 201, 21 are `client` imports of `daemon` layers and 32
are the reverse; 62 are `daemon_application` importing `daemon_adapters`. The goal
tables allow exactly those measured counts: layers 201, design 74, oo 54, coupling
93, suppressions 192.

## DES-110: The In-Process MCP Engine Is Deleted

**Date:** 2026-12-06
**Status:** SETTLED
**Topic:** The code half of DES-107: delete what only the in-process server ran,
now that every messaging tool is biffd's.

**Decision.**

1. **`create_server` registers only the checkout tools** (`biff`, `status`,
   `biff_relay`, `set_poll_interval`). `McpAssembly.answer_from` adds every
   messaging tool from biffd. The in-process tool modules (`who`, `finger`, `last`,
   `plan`, `mesg`, `tty`, `talk`, `messaging`, `wall`, `channel_ack`, with `_session`
   and `_tasks`) are deleted.
2. **The MCP server has one path.** Every branch for `served_by_biffd=False` is
   deleted with the flag, `owns_relay` and `org_repos`: the heartbeat, KV watcher,
   org-repo refresh, wtmp login and logout events, sentinel writes and reaping,
   session release and the poller. So are the modules only that code reached:
   `poller_supervisor`, `wake`, `poller_health`, `hook_activity`,
   `channel_check_sub`, `tools/_descriptions`, `local_watch`, `directory_kqueue`,
   `arrival_handler` and `abandoned_canaries`. The state holds no relay.
3. **A terminating signal only terminates.** biffd owns the session's row and files,
   so the handler restores the default disposition and re-delivers the signal. It
   cleans up nothing.
4. **The session row's clocks start in biffd.** `PresenceRow` writes `last_active`
   and `last_tool_at` from one instant when it registers a session, the rule the
   deleted `register_session` held. Tty-name reclaim on resume is tested on that
   path.
5. **A refusal from biffd is logged by its code, never its words.** biffd's reason
   can name another user, so the MCP server and its channel feed log a refusal as
   "biffd answered `<code>`" with no traceback (a traceback would print the reason
   again); a failure made in the MCP process, which biffd never saw, is logged in
   full with its cause. `UnloggableError` (`biff/unloggable.py`), which
   `DaemonError` subclasses, holds the rule once: `found_in` looks for a refusal
   through `__cause__`, `__context__` and the members of an exception group, and
   `loggable` and `traceable` give the line and the traceback a log may carry. The
   caller still gets the reason as the tool error, and biffd's own log keeps it.
6. **biffd refuses an attach after its relays are closed.** `RelayPool.acquire`
   after `close()` opened a fresh relay that nothing would close. A closed pool now
   raises `RefusalError` with code `relay_closed` and never reopens, and
   `SessionTable` acquires before it records the hello, so a refused attach leaves
   no harness record. A pool that closes while the session registers drops the
   record too; the presence row the registration wrote stays on the relay until its
   liveness lapses. `nats-relay.tex` already refused it (`ClientAttachRefused`); its
   `ClientAttach` now also dials and writes the new session's row, and the last
   `ClientDetach` releases the subscriptions, as the code does.
7. **The design ratchet gates.** `make check-design` fails on a finding the change
   adds under a gate-capable rule, and the goal tables allow the measured counts.
8. **The channel sender reads only biffd.** `ChannelEmitter` takes biffd's arrivals
   and gate; its relay-reading branch, `receive_frame`, `server/channel_arrivals.py`
   and `NatsRelay.add_reconnect_listener` are deleted. Catch-up after an outage is
   biffd's `recovered` event and each new subscription, both answered by
   `ChannelEmitter.reconnected()` (`docs/design/design-channels.md`).
9. **`ServerState` holds what the MCP process uses, and nothing else.** Its
   `talk` state and `relay` had no reader once biffd served every messaging
   tool, and are deleted. The checkout decision moves to `biff.checkout.Checkout`:
   the repo root and one `enabled` reader, a fixed answer (`Checkout.fixed`) or
   the markers on disk (`Checkout.following`, given the reader the entry point
   builds, so `biff.checkout` imports no biff adapter). `ServerState.session_key`,
   which only tests read, is deleted. `bind` is `ServerState`'s one method.
10. **Biff is never off because a marker cannot be read.** The enablement markers
    are read through `biff._entry.Entry`, which raises on a permission error
    instead of answering "absent". `Checkout.off` raises a `ToolError` naming the
    path (`UnreadableMarkerError`, `biff/marker_error.py`), so a tool call fails
    with it; `Checkout` is built `fixed` or `following` and holds one reader.
    One tool call reads it once. The caller-identity middleware reserves a
    reading when the call arrives (`Checkout.reserved`, a `ContextVar` holding
    a `_Reading`), and the call's first reader takes it: `_LiveSession.call`,
    after the call has waited its turn, so a disable that lands while it waits
    is seen; or a settings tool run after biffd refused the bind. Every later
    reader in the call answers with that reading. The reading records the task
    and thread that reserved it and is closed when the call's block ends. A
    task the call spawns, which can outlive it, and a loop callback, which runs
    on the loop's thread, read the markers afresh; a worker thread the call
    runs code in (a sync tool, `asyncio.to_thread`) answers with the reading
    until the call ends, and afresh after. The plan gate denies an edit when it
    cannot read a marker; the other hooks log it and stay out of the way.
    SessionStart tells the session the path (`UnreadableMarkerNote`), because a
    hook's stderr reaches no one: the two SessionStart scripts hand a checkout
    with a marker directory the shell cannot search to `biff-hook`
    (`biff_checkout_unreadable`, `plugin/hooks/repo-enabled.sh`), and
    `hook._session_gate` builds the note from the failed read itself. Every
    other hook script treats such a checkout as off and starts nothing.
    Enablement and `biff doctor` report an unreadable file by its path.
    `DormantRelay`, unreachable once no state holds a relay, is deleted.
11. **A bad config file fails the call, not the server.** A `config.yaml` or
    `config.local.yaml` that cannot be read, is not UTF-8, is not valid YAML,
    is not a mapping, or holds a value YAML cannot build raises
    `ConfigFileError` (`biff/config_error.py`), a `ToolError` naming the file.
    Inside `biff mcp` the `biff_relay` or `set_poll_interval` call fails with it
    and the server keeps serving; a command turns it into an exit with
    `as_exit()`. Before, the loaders raised `SystemExit`, which inside a tool
    call ended the MCP server. A config that is not a mapping is an error, never
    zero-config. The relay section's own checks (`RelayFile`, `RelayLayers`)
    raise `RelayConfigError` (`biff/relay_config_error.py`), a `SystemExit`
    so a command exits with the message; `biff_relay` returns it as text, and
    `biff doctor` and `biff enable` report it as a failed check, so doctor runs
    every check. Those callers catch `RelayConfigError` alone, so an unrelated
    exit still ends the command.
12. **A static scan keeps biffd's words out of every log line it can see.**
    `tests/test_log_calls_carry_no_refusal.py` walks `src/biff` outside biffd.
    The exception types it treats as able to carry a refusal come from the
    class hierarchy: every `UnloggableError` subclass and each of their bases,
    so `UnreadableReplyError` (a `ConnectionError`) brings in `except
    ConnectionError` and `except OSError`. A handler for a base class counts
    only when its `try` body can reach code that raises a refusal, by a call
    graph over `src/biff`. It follows a failure through parameters, aliases,
    names assigned from it, loop and comprehension targets (a `gather` with
    `return_exceptions=True` included), closures and lambdas, and `match`
    captures. `UnreadableReplyError` is an `UnloggableError`, since its text is
    biffd's. The scan follows no value across functions, nor a failure stored
    on an object or in a container, nor a `functools.partial` of a log method;
    `tests/test_unloggable_log_sites.py` drives each such log site with a real
    refusal instead.

**Rejected.**

- *Keeping the in-process path as a fallback when biffd is down.* Nothing reaches
  it: the product builds every state with biffd holding the session (DES-107).
- *Keeping dead members because their removal raises their class's LCOM*
  (`TalkState.has_pending_traffic`, `seconds_until_invite_expiry`, and the
  `seconds_left` of `TalkQueue` and `InviteExpiry`). They are deleted, and the
  classes regain the cohesion they lose: each `TalkState.send_*` now publishes
  the frame `_frame` builds on `self._relay` (LCOM 0.774 to 0.768), and
  `TalkQueue` drops overflowed frames in one `_trim` that `push` and `requeue`
  share (LCOM 0.121 to 0.106, with the requeue warning). A `TalkSender` class split out of `TalkState` was
  tried and rejected: it added a public name and an LCOM of 0.527 to
  `talk_frame.py`. `DisplayQueue`'s two clock helpers went once `add` took the
  item's lifetime.

**Evidence.** `import biff.__main__` loaded `channel_check_sub`, `hook_activity`,
`poller_health`, `poller_supervisor` and `wake` before the change and none after
(`tests/test_server/test_engine_gone.py`, whose `DELETED` set names all 24
deleted modules). `server/app.py` went from 807 to 240 by oo-ratchet's module-size
count, and its max complexity from 13 to 6 (`.punt-labs/oo-ratchet/oo-baseline.json`).
Against `main`, the design scan adds no gate-capable finding and removes 70;
it adds three advisory findings: feature envy on `_LiveSession._detach`, and
split cohesion on `StatusDisplay` and on `Checkout`, whose `reserved` keys the
call's reading by the checkout's identity and reads none of its fields. Across the change, 24 source
modules were deleted (13 under `server/tools/`, 9 engine modules elsewhere, and
`biff.session_lock` and `server/channel_arrivals.py`), suppressions fell from 192 to 131 and layer
violations from 201 to 154.

## DES-111: Code Nothing in biff Calls Fails `make check`

**Date:** 2026-12-08
**Status:** SETTLED
**Topic:** Five rounds of dead-code removal each ended in a one-off search, and
each left more behind, because no gate looked for unused code.

**Decision.**

1. **`make check-dead` runs vulture over `src/biff` only**, from `make lint`, so
   `make check` and the CI lint job both run it. A test is not a caller: code that
   only a test reaches is reported as unused. `src/biff/testing/`, which exists
   for tests, is excluded.
2. **The allowlist is `[tool.vulture]` in `pyproject.toml`, exact names only.**
   It holds what a framework finds by decorator or by name (Typer commands, MCP
   tools, pydantic validators and `model_config`, FastMCP middleware hooks, the
   `__exit__` parameters, the `biffd` entry point), protocol members named only in
   a string `cast()`, and read-only views of product state that tests watch real
   behaviour through (`BiffDaemon.status`'s `relay_connections`,
   `pending_events`, `is_registered` and the like). Each entry carries its reason.
   No glob: `on_*` or `@*.command` would let future dead code of that shape pass.
3. **The gate's limit is stated, not hidden.** vulture matches names, not
   references, so a dead `start()` passes while any other `.start` is used. The
   gate catches unused names, not every unused method.
4. **Code built ahead of its caller is allowlisted only with a tracked owner.**
   `biff.nostr_event` (owner-attestation checking) has no product caller; it
   stays for trust wave (c), which grades delivery by it, and that issue records
   that the wave wires it or deletes it and drops its two allowlist entries.
5. **What the first scan found is deleted, with tests moved onto product code.**
   `dispatch()` in `biff.dispatch` was a second, in-process copy of the command
   runner in `daemon/methods.py` (left behind by DES-110); it and `CallerPlan`,
   which only it called, are deleted. `DaemonCommand.plan` is now the only CLI
   writer of the plan-gate marker (DES-099 item 3 names both). The parser tests
   check `parse()`'s calls directly; the plan-gate tests run the real CLI against
   a faked active session, because the gate allows every edit when no biff
   session is active and a test without one could not fail. Also deleted:
   `NatsRelay.delete_infrastructure` (DES-016; tests call `purge_data()`),
   `enable_autostart` and `available()` on the service backends with
   `Supervisor.succeeds`, `ServiceSpec.process_name`, `Bech32Key.SECRET`,
   `TalkState.rebind`, `TalkMethods.NAMES`, `caller_stamp.MATCHER`, and
   `SessionUnread.channel_checked_at` with `biff.check_stamp`. DES-087's
   local-relay stamp never had a writer in product code; the local relay refuses
   a channel check (`docs/design/design-channels.md`).

**Rejected.**

- *Scanning `src` and `tests` together.* A test caller would keep code alive, the
  case the earlier rounds kept missing.
- *Per-line suppressions.* They would be counted by the suppression ratchet and
  scatter the allowlist across files.
- *Regaining the LCOM the deletions cost, as DES-110 did.* `LaunchdBackend`,
  `SystemdBackend` and `TalkState` lose methods that shared fields with the rest;
  their remaining methods are unchanged and no restructuring is due, so the three
  small rises (0.006 to 0.013) are recorded as audited `coupling relax` waivers.

**Evidence.** On `main`'s code with the new configuration, `make check-dead`
exited 2 with 14 findings; after the deletions it exits 0. The layer baseline
fell from 150 to 148 violations.

## DES-112: One Layer Component per Program; Nothing Imports the Daemon

**Date:** 2026-12-09
**Status:** SETTLED (approved by Jim, 2026-12-09)
**Topic:** DES-109's components (`core`, `client`, `daemon`, `tools`) did not
match biff's programs, so a client process could carry biffd's code.

**Context.** `tools` held the `biff` command, the Claude Code adapter, the
installer and key custody; `client` held both the connection to biffd and the
`biff mcp` server; `server.app`, `server.state` and `server.tools.*`, which only
`biff mcp` runs, were filed under `daemon`. DES-109 let `tools_entry` import
every daemon layer. Following every import from each entry point, on
2026-12-09: the `biff` command could reach 135 of biffd's modules, nats-py and
nostr-sdk; `biff mcp` 58; `biff-hook` 48; and `import biff` exported
`NatsRelay`, `LocalRelay` and `commands`. Only `biffd` stayed in its own
component and `core`.

**Decision.**

1. **One component per program**, each with the four rings: `core` (shared by
   every program), `link` (the client library for biffd), `daemon` (biffd),
   `mcp` (`biff mcp`), `cli` (`biff` and the REPL), `setup` (enablement, the
   installer, doctor, key custody, the plugin contract), and one
   `plugins_<tool>` layer per AI tool.
2. **Imports run toward `core`.** `core` imports `core`; `link` and `daemon`
   import themselves and `core`; `mcp` and `setup` import themselves, `link`
   and `core`; `cli` imports itself, `setup`, `link` and `core`; a plugin imports
   `link`, `setup` and `core`. `cli_entry` may also import the plugins and
   `mcp_entry` (`biff mcp` is a `biff` subcommand). **Nothing imports `daemon`
   but `daemon`.**
3. **Code two programs share is `core`.** `CommandResult` (`command_result`),
   the stored session records (`daemon.session_store`, `session_select`,
   `session_pointer`, `session_lock`) move to `core`; `checkout` and
   `checkout_reading`, which only `biff mcp` uses, move to `mcp`.
4. **Each program's reach is recorded, and every change to it is reviewed.**
   `tests/entry_reach.json` lists, per program, every module it reaches outside
   the components it may use; the policy test asserts it exactly, so growth
   and shrinkage both show as an edit of that file. The target is an empty
   list for each program. It replaces `tests/client_reach.json`, which covered
   only the client.
5. **A reviewed relabel measures design layer findings against the base
   table.** The `layers-policy-change` label already made the layers gate
   accept the change with `--allow-config-change`. Moving a module also turns
   imports already on `main` into design `layer-import` findings, which the
   layers gate (admitting only imports that exist at the base) guards. So the
   label also sets `DESIGN_LAYERS` to the merge base's `pyproject.toml`, and
   `design check --layers` measures both scans against that table. Every other
   gate-capable rule still blocks, as does an import that breaks the base
   table. Running the whole step as `design diff` was rejected: it would let a
   labelled pull request add an unrelated finding, such as an oversized module.
6. **Follow-ups decided with this:** `import biff` becomes a thin client over
   `link`; `biff daemon …` launches the `biffd` program instead of importing it;
   CI's direct wall moves into `biffd`. Each component later gets its own
   directory, where a nested `pyproject.toml` can hold its four-ring table.
   `layers check src/biff/<component>` reads the nearest table and names modules
   relative to the component (verified on `src/biff/daemon`: 69 modules placed
   from a table in `src/biff/daemon/pyproject.toml`).

**Rejected.**

- *Keeping `tools` and `client` and adding rules.* A rule cannot say "the hooks
  may use the connection but not the MCP server" while both sit in `client`.
- *Nested per-component tables now.* Most of `core`, `cli` and `setup`, and half
  of `daemon`, sit flat in `src/biff/`; a scan of one directory sees only the
  modules inside it. The root table enforces the program boundaries today; the
  nested tables follow each directory move.
- *Letting `cli_entry` import the daemon because the CLI starts biffd.* Starting
  a program is a process launch, not an import.

**Evidence.** Under the new grid `layers show src/biff` places all 346 modules
and counts 128 forbidden imports, against 148 in the baseline before the
change: 33 old rows no longer violate (the plugin reaching biffd through `link`,
`biff mcp`'s own state) and 13 existing imports are newly named (the CLI's use
of biffd's code, and the CLI runtime's use of `biff mcp`'s state). The reach
record starts at
`biff` 120, `biff mcp` 78, `biff-hook` 49, `import biff` 46, `biffd` 0.

## DES-113: biff Adopts the Punt Labs Tool Architecture

**Date:** 2026-12-09
**Status:** SETTLED (directed by Jim, 2026-12-09)
**Topic:** The target for biff's run-time structure and code layout. Detail:
`docs/design/tool-architecture.md`. Org design:
`punt-kit/docs/designs/tool-architecture.md` (punt-kit DES-052).

**Decision.**

1. **biffd holds all logic and all state.** Every other program is a thin
   client with a read cache that biffd's replies fill. This completes the
   direction of DES-095 and DES-103 to DES-110.
2. **Three interfaces on biffd.** REST carries every command and every hook,
   replacing the JSON frames on the loopback WebSocket. MCP is served by biffd.
   Notices go out on a WebSocket the client opens.
3. **`mcp-proxy` replaces `biff mcp` and `biff-hook`.** Hooks keep two local
   checks: the kill switch and whether biff is on in this repository.
4. **Tool descriptions are fixed.** An arrival is signalled by a notice or
   found by polling, never by changing a tool description. This amends DES-106
   item 1.
5. **Mutual TLS on every connection**, replacing the token proof on the
   loopback connection. biffd serves many users and may run on another
   machine; running it locally is always an option. CI's wall goes through a
   remote biffd.
6. **Identity is declared.** The run is `CLAUDE_PID` as Claude Code sets it,
   compared for equality, with no live-ancestor check. This amends DES-058 and
   the corroboration in DES-064.
7. **Code layout.** Python distributions `punt-biff-wire`, `punt-biff-client`
   and `punt-biff-daemon`, each with fixed subpackages and its own four-ring
   oo-ratchet table at zero, and a no-code `punt-biff` that pins them. Wire
   types are generated from one schema. This is the target DES-112 item 6
   pointed at, and it replaces DES-112's component grid once the code is
   split; until then DES-112 is what the checks enforce.
8. **The command line is rewritten in Rust**, as three crates (wire, client,
   command line), after the Python is reorganized. Until then it stays Python,
   as a fourth distribution.
9. **The commands keep their names.** `biff write`, `biff finger`, `biff wall`
   and the rest are not recast as noun then verb.

**Rejected.**

- *Keeping the per-program components inside one distribution.* A client can
  still import biffd's code; only a table and a reach list say it must not.
  Separate distributions make the import fail.
- *Go for the command line.* Go is in use for `mcp-proxy` and works. Rust was
  chosen because biffd is expected to move to Rust, and the client and wire
  crates are then shared.
- *Rewriting the command line first.* It is small only once it does nothing but
  parse, call REST and format.
- *Keeping tool-description changes as a backup signal.* It needs logic in a
  per-session process, which the design removes.

**Amendment 2026-12-10 (directed by Jim, 2026-12-09).**

1. **Reads are sync; writes are async.** biffd records a write, replies that
   it is accepted with a job id, and pushes a notice when it finishes. The
   command line returns on acceptance, with no flag to wait. Every write
   carries a client-chosen request id. A write is sync only as a named
   exception.
2. **The Python client library stays** after the command line moves to Rust.
   Scripting biff from Python is a use worth keeping.
3. **`biff doctor` fails on any version mismatch** between the command line
   and biffd.
4. **opencode needs a plugin.** One opencode server shares one MCP connection
   across many sessions, so a plugin writes the session onto every call. This
   answers the objection in DES-095 that "one shared HTTP endpoint cannot tell
   sessions apart", and amends it: biffd may serve MCP over HTTP when every
   call carries its session.
5. **The pi extension moves into biff.** It is TypeScript and has no client
   class. It reaches biffd's REST and events interfaces directly or by running
   `biff` commands, `biff watch` among them; which is not decided. Today it
   lives in the `pi-tools` repository and drives a `biff` REPL in tmux.
6. **`biff watch` stays.** It is the events interface on the command line.

Not yet settled: whether opencode can present a client certificate to biffd,
and how biffd holding each person's signing key (DES-094) fits a biffd that
serves many users.

## DES-114: Layer Findings Are Cleared by Moving Names to the Ring That Owns Them

**Date:** 2026-12-13
**Status:** SETTLED (directed by Jim, 2026-12-13)
**Topic:** How the layer, design and OO findings of DES-112 are burned down
without changing behavior.

**Decision.**

1. **A finding goes away by moving the imported name into the ring the
   importer may reach, not by moving the importer.** Ring moves are left to a
   labelled config-change pull request, because `layers-ratchet` refuses them
   anywhere else.
2. **`biff.relay_port` holds the `Relay` protocol** and `SESSION_TTL_SECONDS`.
   Application code imports the protocol and never `LocalRelay`. Two
   imports of `nats_relay` stay in the layer baseline: `wall_broadcast`'s
   `NatsRelay` and `doctor`'s `safe_close`. `biff.relay` keeps `LocalRelay`.
3. **State and its operations become one class in the ring that uses them.**
   `AtomicFile` (one writer for config, the status files and the relay),
   `ActiveMarker` and `ResumableName` (the session marker and the alias claim),
   `RepoLabel` (the display name of a repository) and `UnreadStatus` (one value
   for the status file, replacing an 8-argument function). Each has a test file
   that mirrors its module.
4. **A value that crosses rings is a frozen dataclass in `core_domain`.**
   `UnreadStatus` carries a `StatusRow` protocol so the plugin does not import
   the MCP display queue.
5. **Each commit lowers the `allow` of every check it improved**, and the
   baselines are rewritten only by `make update-*`.

**Rejected.**

- *Re-exporting `Relay` from `biff.relay`.* It keeps the forbidden import
  alive and is a compatibility shim.
- *Moving `talk_frame` from `daemon_adapters` to `daemon_domain` in this
  series.* It clears 5 findings but widens a ring, so it waits for its own
  labelled pull request.

**Outcome.** Layers 128 to 95, design 59 to 53, OO 40 to 36, suppressions 127
to 126, coupling unchanged at 69. `chunk_message` also stopped counting a
separator after a flush, so chunks now fill to the 512-character limit.

## DES-115: Layer Gaps Are Cleared by Ports and by Renames to Unassigned Names

**Date:** 2026-12-13
**Status:** SETTLED (directed by Jim, 2026-12-13: one pull request per ten rounds)
**Topic:** Ten more oo-ratchet rounds on DES-114's method, with no behavior
change.

**Decision.**

1. **A consumer in an inner ring is typed against a `Protocol` in its own ring;
   the adapter stays where it was.** New port modules: `session_store_port`
   (`SessionStore`), `channel_check_port` (the check errors and
   `CheckConfirmation`), `harness_record_port` (`KeptSession`,
   `HarnessRecordStore`), `session_pointer_port` (`SessionPointer`) and
   `run_dir_port` (`RunFiles`). Each has a test that the adapter defines what
   the port asks for.
2. **A value or constant an inner ring needs moves to its own top-level
   module**: `session_record` (the kept-session record), `marker_paths`
   (`Scope`, `scope_dir`, `enabled_marker_path`), `default_port`
   (`DEFAULT_PORT`) and `channel_ack_text`.
3. **`HostConnector` is built by its callers**, not by `McpLink.for_host`;
   `McpLaunch.link` builds the MCP link.

**Rejected.**

- *Renaming `talk_frame` and placing it in `daemon_application`.* A new
  top-level name is unassigned under the base-ref config, so `layers-ratchet`
  would accept it, but that moves a module between rings without the labelled
  policy-change pull request DES-114 requires. The round was reverted;
  `talk_frame` stays in `daemon_adapters` and its 5 gaps stay in the baseline
  until that pull request.
- *A yaml-config protocol threaded through `ServerState`* (`mcp_application`
  to `config`, 2 gaps) and *file operations behind a port in `RepoEnablement`*
  (`setup_application` to `ci_workflow` and `git_hooks`, 5 gaps). Each touches
  about eight constructors, so each is its own round.
- *Splitting `client.connection`.* It raised coupling, so the round was
  reverted.

**Outcome.** Layers 95 to 77, design 53 to 51, OO 36 to 33, coupling allow 69
to 68, suppressions (126) unchanged. `repl_notify.NotifyState` became a sealed
class with private fields, which gives the merge-base OO check its required
improved metric.

## DES-116: Coupling Burn-Down by Extracting Collaborators and Splitting Modules

**Date:** 2026-12-14
**Status:** SETTLED
**Topic:** Ten more oo-ratchet rounds (121 to 130) that lower coupling, with
no behavior change except where listed.

**Decisions.**

1. **A class that mixes two jobs hands one to a collaborator it holds.**
   `PumpTask`, `ReconcileLoop`, `WakePokes`, `CheckRequests`,
   `ConnectionHold`, `MailSettlement`, `ReadMethod` and `PeriodicSweep` each
   own one job and their owner delegates. `ReconcileLoop` is the one loop the
   push feed, the talk feed and the session sweep share.
2. **A module over the public-name limit splits by responsibility.**
   `git_repo` leaves `_stdlib`; `wall_format` and `history_format` leave
   `formatting`. Callers import the owner; no module re-exports a name it no
   longer owns.
3. **Doctor and enablement reach the CI workflow and git hooks through the
   `CheckoutDeployments` port**, registered on `PluginRegistry` by `cli`.
   A missing registration raises `LookupError`, which the user-refusal
   handlers do not catch.

**Behavior changes.**

- The periodic session sweep logs a failing check and sweeps again on the
  next interval. Before, the first failure ended the sweep for the life of
  the daemon.
- `BiffDaemon.stop` waits for the sweep, and the release it runs, to finish
  before the relays close.

**Rejected.**

- *Starting the event pump in `PumpTask.__new__`.* A constructor with a
  background task is a side effect; `DaemonLink.open` starts it.
- *Keeping `biff.config` and `Methods.READ_BUDGET` as aliases of moved names.*
  Callers changed instead.

**Outcome.** Coupling allow 29 to 20; layers 37 to 33.

## DES-117: The Daemon Connection Splits by Phase, and Git Runs Through One Query

**Date:** 2026-12-14
**Status:** SETTLED
**Topic:** Ten more oo-ratchet rounds (131 to 140) that lower coupling and
suppressions. One refactor changes a runtime path (decision 1); the rest
preserve behavior.

**Decisions.**

1. **`ConnectionHandler` hands each phase of a connection to its own class.**
   `Wire` owns the socket (send, receive, close, listen), `ServerHandshake`
   proves the token and attaches the session, `RequestAnswerer` answers
   requests and acknowledgements, and `ArrivalSubscriber` starts a
   subscription. `DaemonCore`, the frozen bundle of collaborators a connection
   needs, moves to `daemon/core.py`. `ConnectionHandler` keeps the order of the
   phases and the two ways a connection ends.
2. **One function runs read-only git.** `git_query` takes a timeout (default 5
   seconds). `repo_common_root`, `resolve_hooks_dir`, `owner_name`, the hint
   hooks and the status line call it instead of each building a subprocess
   call with a lint suppression. The status line keeps its 2 second limit.
3. **The REPL's arrivals and its failure guard leave `ReplSession`** as
   `ReplInbox` and `ReplGuard`.
4. **Typer commands in `hook.py` that nothing imports are private**, which
   brings its public names under the limit.

**Behavior changes.**

- `resolve_hooks_dir` now bounds git at 5 seconds. A stalled git raises
  `subprocess.TimeoutExpired`; it does not read as "no hooks", which would let
  uninstall report success with the hooks still in place.

**Rejected.**

- *Moving `SessionTable` out of `daemon/sessions.py`.* The remaining classes
  in that file would have a higher average lack of cohesion than the file had
  before, so the ratchet refuses it.
- *`del` statements in place of `# noqa: ARG002` in `LocalRelay`.* They add
  statements to a file where no metric improves.

**Outcome.** Coupling allow 20 to 14; suppressions 82 to 75.

## DES-118: Suppressions Fall by Making the Code Satisfy the Rule

**Date:** 2026-12-14
**Status:** SETTLED
**Topic:** Ten more oo-ratchet rounds (141 to 150). One round lowers the
design count; nine lower suppressions. Two rounds change what is logged or
printed (see Behavior changes); the rest preserve behavior.

**Decisions.**

1. **`NatsRelay` takes its four keyword options as one `TypedDict`.**
   `tls_handshake_first`, `name`, `repo_name` and `stream_prefix` are
   `Unpack`ed into `**options`, so no call site changes. A misspelt option
   still raises `TypeError`, because a bare `**options` would otherwise ignore
   it; a test pins that.
2. **A suppression goes when the code can satisfy the rule.** Output uses
   `typer.echo` or `sys.stderr.write` where `print` needed a T20 exemption.
   The docstring-gate tests call `main()` in process instead of starting a
   subprocess that needed S603. Test HTTP handlers override `log_request`, not
   `log_message`, whose `format` parameter shadows a builtin. A string-form
   `cast` replaces a pyright ignore. A broad `except Exception` that logs with
   `exc_info=True` needs no BLE001 suppression, so it logs the cause.
3. **Exemptions that excused nothing are deleted.** `statusline.py` had a T20
   exemption and no `print`.

**Behavior changes.**

- The old-name release in `rename_tty`, and the wall and talk wake pokes in
  `NatsRelay`, now log a traceback with the failure.
- `biff` output goes through `typer.echo`, which strips ANSI escapes when
  stdout is not a terminal. The `statusline` command passes `color=True`
  because Claude Code reads it through a pipe; a test pins the escapes.
- Test servers no longer silence error-log lines, only request lines.

**Rejected.**

- *A `NatsLink` value object for `NatsRelay`'s options.* A new import takes
  `nats_relay.py` past its efferent-coupling cap, and a public name added to
  `nats_connection.py` regresses its public-name count.
- *Splitting the five frame senders out of `TalkState` into `TalkSender`.*
  The layers check refuses the new `talk_sender` to `talk_frame` edge, and
  `TalkState` stays over its method cap, so no count would fall. It needs a
  ring-move policy change first.
- *Extracting the session-key listing in `NatsRelay`.* It raises `nats_relay`
  lack of cohesion, which the ratchet refuses.

**Outcome.** Design allow 8 to 7; suppressions 75 to 64.

## DES-119: Test Exemptions Fall by Making the Tests Satisfy the Rule

**Date:** 2026-12-14
**Status:** SETTLED
**Topic:** Seven oo-ratchet rounds (152 to 158). Each lowers the suppressions
count; no source behavior changes. The batch stops at seven because the
remaining causes each need a structure change a round cannot make: see
Rejected.

**Decisions.**

1. **A tests-wide ruff exemption is removed by fixing the tests, not by
   suppressing the rule per line.** Five codes left `"tests/*"`: S105, S106
   (credential-named variables and keywords), FBT (positional booleans),
   PLC0415 (inline imports) and ARG (unused arguments). Tests and
   `pyproject.toml` are outside the per-file oo and coupling metrics, so these
   rounds pass `make check-oo` without touching a source file.
2. **Credential-looking literals get names that say what they are.** Test
   values called `token` or `secret` became `bearer` or `hidden`; literals
   passed to `token=` or `pwd=` became module constants such as `_S3_BEARER`.
3. **Unused fixtures become `@pytest.mark.usefixtures` marks or are dropped.**
   A fake that must keep a keyword name its caller uses (`handoff`, `body`,
   `to_key`, `end`) keeps that name and calls `tests._unused.unused` on what it
   ignores. An overriding method carries `@override`.
4. **Two tests start child processes through one helper.** `tests/_run.py`
   calls `subprocess.run`; the hook-registration and container-path tests use
   it, so S603 is exempt in one file instead of three. Other test files that
   start processes call `subprocess` directly; ruff does not flag them, as
   their argument lists are literals.
5. **`tools/` scripts resolve `uv` and `git` with `shutil.which`.** This clears
   S607 in both; S603 stays because the argument lists are not literals.
6. **Test modules import `readline` lazily through `pytest.importorskip`.**
   A module-level import aborts collection on a Python build without it.

**Behavior changes.**

- `tools/check_python_docs.py` and `tools/test_changed.py` raise
  `FileNotFoundError` when `uv` or `git` is not installed. Before, the
  subprocess call raised the same error from a less direct place.
- Nothing under `src/` changes behavior.

**Rejected.**

- *Hoisting `import psutil` in `caller_stamp.py`.* Round 151 did it and review
  found the hook then crashes with a traceback when psutil cannot be imported,
  because the import ran before the hook's fail-closed handler. It is
  reverted, and a test pins the denial with the cause.
- *A per-file `ARG002` exemption for `relay.py`, and making its self-free
  methods static.* The ratchet refuses a touched source file with no improved
  metric, and static methods broke 13 test subclasses' overrides.
- *Converting `LocalRelay.__init__` to `__new__` to give `relay.py` an
  improved metric.* About fifteen test subclasses define their own `__init__`
  with extra arguments, which `__new__` would reject.
- *Hoisting the inline imports in `hints.py`, `hook.py`, `_hook_entry.py`,
  `collisions.py` and `config.py`.* They keep hook startup cheap and
  `collisions.py` and `config.py` sit at their efferent-coupling cap.
- *Typing the JetStream handle in `nats_relay.py` to drop ten pyright
  ignores.* It needs a new protocol module and registration in four places,
  and removing an ignore improves no per-file metric.
- *Narrowing `main`, `biff` and `KeyCli.attest`.* Each needs a command-line
  shape change; typer vendors its own click, so the current-context lookup
  that would shorten `attest` does not apply.

**Outcome.** Suppressions 64 to 56. Layers 33, design 7, oo 4 and coupling 14
are unchanged.

## DES-120: Layer Edges Fall by Moving Construction to a Ring That May Import the Adapters

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** Six oo-ratchet rounds (161 to 166). Layers fall from 33 to 24 and
suppressions from 56 to 54. No behavior changes. The batch stops at six: the
remaining layer causes need a module to move between rings, which takes its
own labelled `layers-policy-change` configuration PR.

**Decisions.**

1. **A module that builds an adapter moves to the ring that may import it.**
   `create_server` left `server.app` (mcp_application) for `ServerFactory` in
   `server.server_factory` (mcp_entry), which may import the four middleware
   and channel adapters. `server.app` keeps `LiveSession`, now public so the
   factory can use it. Four layer edges clear.
2. **A ring that needs a collaborator in a lower ring takes it as a Protocol
   or a callable.** `HostConnector` (link_application) receives a `Dialer`
   and a `Callable[[RunFiles], DaemonNudge]`; `HostLink` in
   `client.host_link` (link_adapters) supplies the concrete ones. The
   `StartOutcome` alias moved to `supervision.start_outcome` (core_domain) so
   `client.nudge` imports no starter. Two layer edges clear.
3. **Activation questions go through the existing deployments port.**
   `CheckoutDeployments` gains `marker_decision`, `activation_status` and
   `project_scope_active`; `RepoToggle` gains `status`. `doctor` and the MCP
   `status` tool no longer import `biff._stdlib`. Two layer edges clear.
4. **The process-wide tool-list debt is reached through
   `HandshakeDelivery.for_process()`.** `ProcessSession` (mcp_application)
   keeps only the tty name, so it no longer imports an adapters module. One
   layer edge clears.
5. **A noqa that guards an import or an unused argument is removed.**
   `handshake_delivery` imports `get_context` at the top; the test
   notification handler deletes its unused argument.

**Behavior changes.** None. Tests that patched `fastmcp.server.dependencies.get_context`,
`biff.server.mcp_assembly.create_server` and `biff.doctor.is_enabled` patch the
new owner of that name.

**Rejected.**

- *A new module in a ring for a lower-ring caller.* `make check-layers`
  compares against the base configuration, which has no ring for the new
  module, so every edge into it reads as a violation. A new module is only
  usable by an importer in a ring the base configuration already lets import
  anything it builds, which is why the debt holder became a class method.
- *Splitting the `biff` tool's `register.biff` to clear its size cap.* The
  seven tool parameters are the MCP schema; the cap counts them.
- *Making `local` keyword-only in the `biff_relay` tool.* A test pins
  positional calls.
- *Wiring the `doctor` relay probes through a port.* The adapter has to import
  `nats_relay` and `relay_check`, and no ring the CLI wiring sits in may import
  both. This needs a ring move.

**Outcome.** Layers 33 to 24. Suppressions 56 to 54. Design 7, oo 4 and
coupling 14 are unchanged.

## DES-121: Two Modules Move to the Ring Their Importers Need

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** The first ring-move PR of the layer burndown. It carries the
`layers-policy-change` label because it edits the ring table. No code changes.

**Decisions.**

1. **`biff.relay_errors` moves from daemon_domain to core_domain.** It is an
   exception vocabulary built from the nats classes and does no IO, and the
   CLI wall command catches it. One layer edge clears.
2. **`biff.relay_config` moves from daemon_adapters to core_adapters.** It
   reads the config files and locates the local relay's files, and its only
   imports are `git_repo`, `git_root`, `models` and `relay_config_error`, all
   in core. Two layer edges clear: `config` and `relay_check` import it.
3. **The registrations change in four places.** `pyproject.toml` (the ring
   prefixes), `.punt-labs/oo-ratchet/rings.toml`, `tests/layer_map.json` and
   `docs/design/grid-map.csv` agree. `tests/entry_reach.json` loses the two
   modules from the four programs that reached them, because the record lists
   modules outside a program's own components.

**Behavior changes.** None.

**Outcome.** Layers 24 to 21. Design 7, oo 4, coupling 14 and suppressions 54
are unchanged.

## DES-122: Importers Reach Adapters Through Ports in Their Own Ring

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** Batch 18 of the layer burndown (PL-2204). Ten rounds, one cause and
one commit each. No behaviour changes.

**Decisions.**

1. **A layer edge clears by a Protocol in the importer's own ring, not by
   moving the importer.** The port names only the methods the importer calls.
   The adapter that implements it stays in its ring and is reached at run time
   through an object the importer already holds.
2. **`CheckoutDeployments` is the one port for what `enable` deploys into a
   checkout.** It already reached `doctor`, `status` and `enablement` through
   `PluginRegistry.deployments()`, so no new constructor argument was needed.
   Methods added this batch: `verify_personal_targets`, `checkout_artifacts`,
   `activation_journal`, `resolve_relay_config`, `local_relay_check`,
   `config_file_check` and `ci_workflow_check`. `GitCheckoutDeployments`
   answers them in setup adapters.
3. **Two ports for the objects `checkout_artifacts` and `activation_journal`
   return.** `CheckoutArtifactStore` and `ActivationGuide` live in
   `plugins.artifacts_port`; `ActivationJournal` lives in
   `plugins.activation_journal`. A Protocol has no dunder methods, because
   vulture reports them as unused, so the journal exposes `recording()`, which
   returns a context manager.
4. **`IncompleteRestores` moves to its own domain module.** It is a frozen
   value with no IO, and `enablement` reads it.
5. **`status` and the key and role commands read through `ActivationSource`,
   `KeySource` and `RoleSource` ports.**
6. **`wall_broadcast` picks per-repo writes by capability.** A private
   runtime-checkable Protocol names `set_wall_for_repo`, which `NatsRelay`
   has, so the command no longer imports `nats_relay`.
7. **Not done: `doctor` reaching the relay probe.** Moving `safe_close` into
   its own module raises `nats_relay`'s count of imported modules from 10 to
   11, which the coupling baseline refuses. The work is parked until a round
   lowers that count first.

**Behavior changes.** None.

**Outcome.** Layers 21 to 11. Design 7, oo 4, coupling 14 and suppressions 54
are unchanged.

## DES-123: Two More Modules Move to the Ring Their Importers Need

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** The second ring-move PR of the layer burndown. It carries the
`layers-policy-change` label because it edits the ring table. No code changes.

**Decisions.**

1. **`biff.daemon.lifecycle` moves from daemon_adapters to core_adapters.** It
   installs, starts and stops the biffd unit through `supervision` and
   `run_dir`, which are core. `biff daemon install` (daemon entry) and
   `biff install` (CLI entry) both call it. One layer edge clears: `cli_install`.
2. **`biff.talk_frame` moves from daemon_adapters to daemon_application.** It
   builds a frame and hands it to the relay it is given. It reaches the NATS
   connection only through a private Protocol checked at run time, and imports
   no adapter. One layer edge clears: `talk_state`.
3. **The registrations change in four places.** `pyproject.toml`,
   `.punt-labs/oo-ratchet/rings.toml`, `tests/layer_map.json` and
   `docs/design/grid-map.csv` agree. `tests/entry_reach.json` loses
   `biff.daemon.lifecycle` from the `biff` program, which now reaches it as core.

**Not done here.** Besides the three `commands.key` edges, six layer edges
remain that no ring move clears without a policy choice: `cli_app` imports `daemon.app` and `cli_direct_wall` imports
four daemon modules, because the CLI binary hosts `biff daemon` and the CI
wall. Clearing them means either letting the CLI entry import the daemon entry
as a composition root, or moving `cli_direct_wall` into the daemon component.
Neither is decided. `doctor` importing `nats_relay` is the sixth.

**Behavior changes.** None.

**Outcome.** Layers 11 to 9. Design 7, oo 4, coupling 14 and suppressions 54
are unchanged.

## DES-124: The Key Commands and Doctor Reach Adapters Through Ports

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** The tenth burndown batch, rounds 11 to 20. It finishes what DES-122
parked and removes suppressions. Layers fall from 11 to 5.

**Decisions.**

1. **The key errors live in two domain modules.** `key_errors` holds `VaultError`
   and `CorruptKeyError`. `key_store_errors` holds `OwnerKeyDeniedError`,
   `KeyNotFoundError`, `KeyExistsError` and `OwnerKeyMismatchError`. Adding the
   four to `key_errors` raised its public-name count, which the coupling
   baseline refuses, so they have their own module. Each keeps its base class.
2. **`commands.key` types its collaborators as ports.** `KeyCustody` is what the
   command uses of the key store; `KeyDirectory` is what it uses of the Nostr
   directory. The store and the directory satisfy them structurally.
3. **`doctor` probes the relay through `CheckoutDeployments.relay_reachable`.**
   `RelayReach` (a setup adapter) holds the probe; it is the moved
   `_test_nats_connection`. `NatsTeardown.close` (a core adapter) is the moved
   `safe_close`. `nats_relay` reaches it through `NatsSupport.close`, so its
   count of imported modules stays at 10. This closes item 7 of DES-122.
4. **Suppressions fall by removing their causes.** The typer commands take
   booleans as keyword-only parameters, which Typer passes by name. `doctor`
   builds its `CheckResult` values with keywords. `_provision` types the
   JetStream context once. `LocalRelay`'s protocol-required unused arguments get
   one scoped `ARG002` ignore. `_ensure_names_kv` raises `RelayConnectError`
   where it asserted.
5. **`caller_stamp` keeps its lazy `psutil` import.** Moving it to the top of the
   file put a broken `psutil` outside the stamping hook's fail-closed `try`.
   `test_a_psutil_that_cannot_be_imported_fails_closed_with_the_cause` guards it.

**Not done.** Five layer edges remain, all from `cli_entry`: `cli_app` into
`daemon.app` and four from `cli_direct_wall`. They need the policy choice
recorded in DES-123.

**Behavior changes.** None. `_ensure_names_kv` raises a connect error in a state
it never reaches; it no longer vanishes under `python -O`.

**Outcome.** Layers 11 to 5. Suppressions 54 to 38. Design 7, oo 4 and
coupling 14 are unchanged.

## DES-125: The CLI Binary Hosts the Daemon Entry Ring

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** The third ring-policy PR of the layer burndown. It carries the
`layers-policy-change` label because it edits the ring table. No code changes.
It takes the recommendation of DES-123.

**Decisions.**

1. **`cli_entry` may import `daemon_entry`.** The `biff` binary hosts
   `biff daemon`, so its entry ring composes the daemon entry ring. This clears
   the edge `cli_app` to `daemon.app`.
2. **`cli_direct_wall` moves from `cli_entry` to `daemon_entry`.** The CI wall
   poster builds a relay, selects it and runs the wall command itself, so it
   belongs with the daemon entry ring, which may import the daemon adapters and
   application. This clears four edges: to `cli_context`, `commands`,
   `nats_relay` and `relay_select`. `__main__` imports it, which decision 1
   allows.
3. **The registrations change in three places.** `pyproject.toml`,
   `tests/layer_map.json` and `docs/design/grid-map.csv` agree. `rings.toml`
   lists rings, not components, so it is unchanged.

**Rejected.** Moving `cli_context` or `commands` to a CLI ring: `cli_context`
imports the daemon-side `relay_port` and `talk_state`, so it cannot.

**Behavior changes.** None.

**Outcome.** Layers 5 to 0. Design 7, oo 4, coupling 14 and suppressions 38 are
unchanged.

## DES-126: One Class Launches Every Fixed Command Line

**Date:** 2026-12-15
**Status:** SETTLED
**Topic:** Batch 20 of the oo-ratchet burndown (PL-2204). The suppression
baseline fell from 38 to 26 and the coupling baseline from 14 to 13.

**Decisions.**

1. **`ProcessRun` (`process_run.py`, ring `core_adapters`) is the one place
   that launches a process from a literal argument list.** It holds the only
   scoped `S603` ignore in library code apart from `doctor`'s. `git_repo`, `_stdlib`, `identity`, `integration.vox`,
   `prob_gate`, `nostr_directory`, `keychain_vault`, `supervision.runner`,
   `tools/check_python_docs.py` and `tools/test_changed.py` pass it an argument
   list instead of calling `subprocess` themselves, so their inline `noqa`
   comments and per-file ignores are gone. It never uses a shell.
2. **`doctor` keeps its own `subprocess.run` and its `S603` per-file ignore.**
   Its ring, `setup_application`, may not import `core_adapters`.
3. **`ClaudeMdImport` keeps the file locking and writing; `ImportLines` and
   `MarkdownText` (`claude_md_lines.py`) hold the text rules.** Fence scanning
   and line editing share no state with the file handle, which put the file's
   average LCOM at 0.79. It is now 0.36 and the new file's is 0.00.
   `UNCLOSED_FENCE` moves with the text rules; `installer` imports it from there.

**Rejected.** Raising `ProcessRun` into the domain ring so `doctor` could use
it: a subprocess launcher is an adapter. Making the hook helpers public to drop
one file-level `pyright` comment: it adds six public names to `hook.py`, which
the coupling baseline refuses. A top-level `relay_config` import in `config.py`:
it raises that file's efferent coupling. A keyword-only `local` on `biff_relay`:
a test pins its positional order.

**Behavior changes.** None for the commands run. `ProcessRun` passes the same
arguments to `subprocess.run`, except that its argument list is a tuple. Ruff's
`S607` (a program found on `PATH`) no longer checks the `git`, `gh` and `bd`
call sites; they still rely on `PATH`. `tools/test_changed.py` prints git's
stderr when `git diff` fails.

**Outcome.** Suppressions 38 to 26, coupling 14 to 13. Layers 0, design 7 and
oo 4 are unchanged.

## DES-127: Talk Sessions, the Channel Timer and the Test Client Shed Their Constructors

**Date:** 2026-12-16
**Status:** SETTLED
**Topic:** Batch 21 of the oo-ratchet burndown (PL-2204), nine kept rounds. The
design baseline fell from 7 to 6, oo from 4 to 2, coupling from 13 to 9 and
suppressions from 26 to 20. Layers stay at 0.

**Decisions.**

1. **`TalkState` hands its work to four classes.** `TalkSender`
   (`talk_sender.py`), `TalkSubscription` (`talk_subscription.py`), `TalkPeer`
   (`talk_peer.py`, domain ring) and `TalkInbox` (`talk_inbox.py`) hold the
   sending, subscription, peer and inbox state, including the owed accept.
   `TalkState` went from 40 methods to 24 and its average LCOM from 0.77 to
   0.50. Callers read `talk.peer`, `talk.inbox`, `talk.sender` and
   `talk.subscription`.
2. **`RelayWiring` builds the daemon's session records, seed note and spill.**
   `Methods` builds its own `SessionMethods`. `daemon/server.py` imports 10
   modules, not 14.
3. **`JetStreamSetup` (`nats_jetstream_setup.py`) types the provisioning
   calls.** `nats_relay` casts the JetStream context to it, so four pyright
   ignores are gone.
4. **`OneShotTimer` (`channel_timer.py`, ring `core_domain`) owns the deferred
   send's timer handle, task and cancel/arm/stop steps.** `ChannelEmitter`
   keeps one `OneShotTimer`; its file's average LCOM is 0.49, not 0.53. A failed
   firing logs through `UnloggableError.traceable`, so no refusal text reaches
   a log.
5. **The status line and the test child-process helper launch through
   `ProcessRun`.** The `S602` ignore on `statusline.py` and the `S603` ignore
   on `tests/_run.py` are gone.
6. **`StampedClient` has no `__init__`.** Its caller is a class default;
   `StampedClient.declaring(caller, ...)` builds a client with another one.
7. **`LocalRelay` builds itself in `__new__`, and the observed streams in
   `server/channel.py` share a `_ClosesOnExit` base.**

**Rejected.** Moving `_ConnectionHealth` out of `nats_relay.py`: the average
LCOM of what stays rises, and the coupling baseline refuses it. Converting
`NatsRelay.__init__` to `__new__`: the class-level declarations grow the module,
which the oo baseline refuses. A top-level `psutil` import in `caller_stamp.py`:
a test requires a broken `psutil` to fail the stamping hook closed, which needs
the import at call time. Dropping a parameter from `biff key attest`: Typer
offers no public way to read its context outside a parameter. A narrower
exception in `relay_reach.py`: an unlisted error from `nats` would crash
`biff doctor` instead of reporting the relay unreachable.

**Behavior changes.** None. Constructors, callers and tests moved; no command,
tool or wire format changed.

**Outcome.** Design 7 to 6, oo 4 to 2, coupling 13 to 9, suppressions 26 to 20.

## DES-128: The Relay Probe Catches The Connect Failures It Can Name

`RelayReach` (the probe behind `biff doctor`'s relay check) caught every
`Exception` and carried a `noqa: BLE001`. DES-127 rejected narrowing it: an
unlisted error from `nats` would crash `biff doctor` instead of reporting the
relay unreachable.

**New evidence.** Most failures of connecting fall in four families: errors
derived from `nats.errors.Error`; `OSError`, which covers timeouts and TLS;
`ValueError`, for an unparsable URL; and `nkeys`' `NkeysError`, for a bad seed.
The list is not complete. Three routes in `nats` raise outside it:

- `nats/aio/client.py` raises a plain `ValueError` for a server version that is
  not semantic (the family is covered, the source is not `nats.errors`);
- `connect` holds an `assert` (an `AssertionError`) that the current server was
  set;
- a `.creds` file with a JWT block and no `NKEY SEED` block makes `nats` call
  `nkeys.from_seed(None)` while signing the server's nonce, which raises a
  `TypeError`. A server that sends INFO with a nonce is enough to reach it.

**Decision.** The probe's retry loop catches `_CONNECT_FAILURES = (NatsError,
NkeysError, OSError, ValueError)`: those are failures of this relay with these
settings, worth one retry. The broad catch and its suppression leave
`relay_reach.py`; `nkeys` ships no type information, so its class is read off
the module with `import_module`. Anything else propagates from the probe.
`biff doctor` is the outermost boundary of the CLI, so `_check_relay` keeps one
handler there (`noqa: BLE001`, as on main): it names the exception type, scrubs
the relay URL with `Scrub.relay_url`, and reports the relay unreachable. The
seedless-credentials `TypeError` is left to that boundary and tested there with
a fake server that sends a nonce (`tests/test_doctor.py`); the probe's own test
pins that it lets the error out.

**Behavior change.** None for the user: every failure still prints
`connection error (host): ...` or `unreachable (host)` with no credentials. A
retry is now spent only on the four named families, so a bug elsewhere in the
connect path reports at once instead of after a 500 ms pause.

**Suppressions.** `relay_reach.py`'s `noqa` and `doctor.py`'s `S603` per-file
ignore are gone (the `gh` login check launches through `ProcessRun`); `doctor`'s
boundary `noqa` stays.

## DES-129: Cohesive Helpers, a Typed psutil Load and a Keyword-Only `local`

Six oo-ratchet gaps clear in the harness, mcp, client and wire distributions.

1. **`_LockScope` holds the task-scoped lock enrolment of `ActivationWrites`.**
   The journal methods no longer share state with the lock bookkeeping, so the
   file's average LCOM drops from 0.714 to 0.2. The public API is unchanged.
2. **`DaemonDescriptions` hands retry, session-name and refresh-warning state to
   `_HandshakeRetry`, `_SessionName` and `_RefreshWarning`.** The file's average
   LCOM drops from 0.763 to 0.268. Each class resets in the same place the old
   attributes did.
3. **`biff_relay` takes `local` by keyword only.** This replaces the `FBT`
   suppression. Positional callers raise `TypeError`; MCP calls send named
   arguments, and a test pins the keyword-only signature.
4. **`caller_stamp` loads `psutil` with `import_module` on first use** and views
   it through a small Protocol, so the type checkers still see `Process().parents()`.
   A `psutil` that cannot load still fails the stamping hook closed, because the
   load stays inside the function the hook's handler wraps.
5. **`config.py` imports `relay_config` at the top.** The relay-error catch moves
   to `RelayLayers.problem_with`, which keeps `config.py` at ten internal
   imports. It catches `RelayConfigError` only, as the inline block did.

**Rejected.** Launching `ProcessRun` commands through a module-level
`subprocess` reference to hide the call from `S603`: it evades the rule instead
of fixing the code, so the waiver stays visible. Removing the S101 and SLF001
ignores for tests: 9,842 `assert` statements and 938 private-member accesses
have no autofix and rewriting them loses pytest's assertion detail.

**Behavior changes.** Positional use of `biff_relay`'s `local` raises
`TypeError`. Nothing else.

**Outcome.** Coupling 5 to 3, suppressions 19 to 16.

## DES-130: The Hook Handlers Shed Typer; the Stamping Boundary Stays Fail-Closed

**Date:** 2026-12-16
**Status:** SETTLED
**Topic:** Four suppressions in the Claude Code hook modules (a file-level
`pyright` pragma, a `noqa`, and the `PLC0415` per-file ignores for
`_hook_entry.py`, `hints.py` and `hook.py`). The suppression baseline fell from
12 to 8.

**Decisions.**

1. **The hook handlers no longer import typer.** `hook.py` holds the handlers;
   `hook_commands.py` holds the typer commands (`hook_app`); `hook_output.py`
   holds the stdin and stdout helpers; `hook_enablement.py` holds the
   enablement checks. `_hook_entry.py` imports the handlers at the top and
   calls public names, so the `pyright` pragma and its per-file ignore are gone.
   Importing `_hook_entry` loads no typer, psutil, asyncio or pydantic. Typer
   and `session_lifecycle` load on demand through `importlib`.
2. **The stamping boundary in `_hook_entry` keeps `except Exception` and its
   one `noqa: BLE001`.** Claude Code treats a hook that crashes with a non-2
   exit as non-blocking, so a narrowed `except` would let a biff tool call run
   unstamped on any fault it did not name. The boundary denies through
   `stamp_failure` instead. Tests pin a `RuntimeError` and a `TypeError`.
3. **`truncate_plan` and `PLAN_MAX_LENGTH` move to `biff.wire.plan_text`.**
   `hints.py` needed only these two from the pydantic-backed `models`, which
   forced a lazy import. `models` and `plan_source` import the constant from
   the new module (ring `core_domain`).

**Rejected.** Narrowing the stamping boundary to `ImportError`, `OSError`,
`ValueError` and `psutil.Error`: it fails open. Putting the plan text rules in
`_stdlib`: it sits in a higher layer than `models`, which the layers check
refuses. Hoisting the lazy imports in place: it raised `hook.py` past ten
imports, hence the split.

**Behavior changes.** None. Exit codes, stdout JSON and stderr are unchanged.

**Outcome.** Suppressions 12 to 8. Layers 0, design 1, oo 0 and coupling 0
are unchanged.

## DES-131: CliContext Derives Its Repos, a Registrar Builds Sessions

**Date:** 2026-12-16
**Status:** SETTLED
**Topic:** Daemon distribution gaps of the oo-ratchet burndown: the average and
maximum LCOM of `cli_context.py`, the efferent coupling of `sessions.py`, and the
pyright ignore on `nc.jetstream()`.

**Decisions.**

1. **`CliContext.visible_repos` is a derived field.** `__post_init__` computes it
   from the config and the org repos, so a context built by `replace` recomputes
   it. `with_org_repos` and `with_tty_name` return the same context when the
   value is unchanged. The class's maximum LCOM fell from 0.9 to 0.5.
2. **`SessionRegistrar` (`session_registrar.py`) registers sessions.** It owns the
   relay row, org view, `CliContext` and the talk channel, push feed and
   heartbeat, which it hands to `Session` as `Session.Parts`.
   `SessionRegistrar.Pace` groups the heartbeat and org-refresh intervals.
   `SessionTable` takes a registrar; `SessionRegistrar.table(pace, records)`
   builds the table the daemon and the tests use. `sessions.py` imports 9
   internal modules, not 12, and `Session.register`, `Session.Pace` and
   `Session.Rows` are gone.
3. **`NatsProvision` calls `jetstream()` through a typed `_JetStreamSource`
   protocol.** nats-py declares `jetstream(**opts)` without annotations, so the
   pyright ignore is gone.

**Rejected.** Narrowing `NatsSupport.poke` to relay errors: the poke runs after
the JetStream publish succeeded, so a code bug in the wake path must never reach
`deliver` and turn a delivered message into a failure that callers retry and
duplicate; the broad catch stays and `EpisodeLog` logs a bug at ERROR. Narrowing
`NatsConnector._dial`: the broad catch is a credential-redaction boundary that
records only the error type name, raises a `RelayConnectError` with no context
and clears the credentials in `finally`; any fault from nats or nkeys during the
handshake, a seedless credentials file included, must still take that path.
Moving `SessionTable` to its own module: `Session`'s LCOM then stands alone in
`sessions.py` and the coupling baseline refuses the rise.

**Behavior changes.** None for users. An unchanged org-repo set or tty name
returns the same `CliContext`.

## DES-132: The Root Flags Live in `GlobalOptions`, Not in Module State

**Date:** 2026-12-16
**Status:** SETTLED
**Topic:** The root command in `biff.__main__`: eight parameters on the root
callback (the last design gap), four module-level variables the callback wrote
and every subcommand read, and a per-file `PLC0415` ignore for lazy imports.

**Decisions.**

1. **`GlobalOptions` owns the root flags.** `biff.cli.global_options` holds a
   frozen value (`json_output`, `verbose`, `quiet`, `user`, `session`,
   `no_telemetry`). The root callback builds it with `from_values`, which also
   refuses `--verbose` with `--quiet`, and stores it on the click root context.
   Each subcommand reads it with `from_context`; no module state remains.
2. **Typer reads the flags from `GlobalOptions.signature`.** Typer builds one
   click option per callback parameter, so the callback itself takes
   `**values`; `main.__signature__` presents the seven options and the context.
   `biff --help` still lists every flag, and tests pin the help text, the
   defaults, `BIFF_SESSION` and each flag's route to the code that reads it. The
   real parameter count is unchanged; the flag definitions now sit next to the
   class that reads them.
3. **`AdminCommands` holds the install, enable, doctor and version
   subcommands**, so `__main__` keeps the daemon-backed commands only. The
   top-level lazy imports are gone with them.

**Rejected.** Dropping a flag to get under the parameter cap: every flag is
documented behavior. Keeping the module variables: subcommands read hidden
state that tests had to patch, and the root callback was the only code that
could set it.

**Behavior changes.** None. Flags, help text, environment variable and exit
codes are unchanged.

**Outcome.** Design 1 to 0. Suppressions 8 to 7. Layers 0, oo 0 and coupling 0
are unchanged.

## DES-133: `Fault` Replaces the Four `except Exception` Boundaries

**Date:** 2026-12-17
**Status:** SETTLED
**Topic:** The four `noqa: BLE001` comments left in `src`: the stamping boundary
in `_hook_entry`, the relay check in `doctor`, the wake poke in
`NatsConnection.poke` and the dial in `NatsConnector._dial`. The suppression
baseline fell from 6 to 2.

**Decisions.**

1. **One context manager, `biff.wire.fault.Fault`, holds the only
   `except Exception`.** The block runs under `with fault:`. The failure is
   kept as a value: `fault.kind` is the exception's type name, and `fault.exc`
   is the exception. `KeyboardInterrupt`, `SystemExit` and cancellation are not
   `Exception` and pass through. Each boundary acts on the value after the
   block, so the behavior of DES-130 is unchanged: the stamping hook still
   denies on any fault, `doctor` still reports instead of crashing, a failed
   poke still never fails a delivered message, and the dial still raises its
   redacted `RelayConnectError`.
2. **`Fault.recording_kind()` drops the exception.** The dial's frame holds the
   auth kwargs, and an exception's traceback keeps its frames alive. The dial
   therefore keeps only the type name, and `Fault` holds no reference that
   would keep the frame reachable. A test holds a weak reference to the raised
   exception and shows it is freed in this mode and kept in the other.
3. **`Fault` is its own module with no imports beyond typing.** Putting it in
   `failure_log` would load `anyio` on every hook, and the hook entry loads no
   `anyio` today. The module is ring `core_domain`.

**Rejected.** Logging inside each handler so `BLE001` does not fire: three of
the four sites must not log the exception (credentials, relay URL), and the
rule's logging exemption would hide that choice. Narrowing the stamping
boundary: DES-130 shows it fails open.

**Behavior changes.** None. The existing tests for the four sites pass
unchanged. `packages/punt-biff-wire/tests/test_fault.py` pins the two modes
and pass-through of `KeyboardInterrupt`, `SystemExit` and `CancelledError`.

**Outcome.** Suppressions 6 to 2. The two left are the `S101` ignore for tests
and the `S603` ignore for `process_run.py`: each is a rule turned off in
configuration, not code to rewrite. Layers 0, design 0, oo 0 and coupling 0 are
unchanged.

## DES-134: A Plan Is the Agent's Statement; Biff Does Not Guess One From the Branch

**Date:** 2026-12-17
**Status:** SETTLED
**Topic:** The post-checkout git hook and the session-start nudge both built a
plan from the current branch name (biff-ka4). Both are removed. This amends the
"post-checkout: Branch-Aware Plan" decision and the hook table that lists it.

**Decisions.**

1. **No hook derives a plan from a branch name.** The `post-checkout` dispatcher,
   `biff hook git post-checkout`, `handle_post_checkout`, `expand_branch_plan`
   and `git_branch` are deleted. Session start no longer proposes a branch-based
   plan: it tells the agent to set one with `/plan`, as it did when no branch was
   found.
2. **A plan reaches `/who` from three sources.** The agent's own `/plan`; the
   post-commit hint, `✓ <subject>`; and the reminder after a bead claim. Each is
   something the agent or git recorded as having happened. A branch name is
   neither.
3. **An existing `post-checkout` dispatcher is removed by the next `biff
   enable --scope project`, and by `biff uninstall`.** `git_hooks._RETIRED_GIT_HOOKS` names
   hooks biff no longer deploys. For each, biff strips its marked block, deletes
   the file when nothing else is left, and leaves every other line, such as a
   beads post-checkout, as it was. No hook is left calling a command that is
   gone. `check_git_hooks` lists a retired hook only while it still holds
   biff's block, as `<hook> (retired)`, and `biff doctor` reports it with the
   advice to run `biff enable --scope project`; the hook's `|| true` hides every
   failed call, so doctor is the only place the user sees it.
4. **A hook biff cannot safely rewrite is left as it is and named.** A biff
   block with a start marker but no end marker gives no way to tell where biff's
   lines stop, so stripping it could delete the user's lines; a hook that is not
   UTF-8 text cannot be edited as text; a hook biff cannot write raises
   `OSError`; a retired hook that is a symlink is never rewritten, because its
   target may be shared by other repositories. Enable and uninstall leave each
   such file untouched, log a warning, report `<hook> (left: <reason>)`, and
   carry on with the other hooks. Doctor lists a retired hook that cannot be
   fixed by enable as `<hook> (retired; <reason>; enable cannot fix this, edit
   it by hand)`, so it never repeats advice that cannot work.
5. **An empty plan hint is consumed and gives no nudge.** The empty hint existed
   only to clear the plan on a switch to main; nothing writes one now.

**Why.** The branch pattern `[a-z]+-[a-z0-9]{2,4}` read any two-word branch as a
bead ID: `fix/lux-beads-hint` matched `lux-beads`, and the agent was told to set
the plan to a title that `bd` does not know. The feature worked for beads only,
while the team's tracker is Linear. And the branch is a guess at what the agent
is doing; the plan is what the agent says it is doing.

**Rejected.** Tightening the pattern: any pattern over branch names either
misses real work or matches words. Keeping the branch as plain text with no bead
lookup: still a guess, and it overwrote an accurate plan on every checkout.

**Outcome.** A checkout changes no plan. `docs/guides`, `README.md` and the
`claude-code-biff.tex` row for the post-bash plan hint describe the three
sources above.

## DES-135: The `plan` Tool Stores What the Agent Writes; Biff Does Not Look Titles Up

**Date:** 2026-12-18
**Status:** SETTLED
**Topic:** `/plan` no longer expands a bare beads ID to `<id>: <title>` by running
`bd show`. The tool description asks the agent to write `ID: title` itself, for
an issue in beads, Linear, Jira or GitHub Issues. This supersedes biff-5zq (Plan
Auto-Expand) and amends DES-099 and DES-101, which list bead-id expansion among
what only the calling process can do.

**Decisions.**

1. **The message is published as written.** `expand_bead_id`, its ID pattern and
   `PlanMarker.expanded` are deleted. The MCP `plan` tool and `DaemonCommand.plan`
   send the message to biffd unchanged. What only the calling process still does
   for a plan is write the plan-gate marker.
2. **The agent writes `ID: title`, taking the title from the tracker's own
   tool.** The tool description names the four trackers and the command that
   returns a title in each: `bd show`, Linear `get_issue`, Jira `getJiraIssue`,
   `gh issue view`. The agent already has those tools and their credentials;
   biff has neither.

**Why.** The lookup served one tracker, beads, while the team's tracker is Linear.
Its pattern, `[a-z]+-[a-z0-9]{2,4}`, did not match current beads IDs
(`bd-a3f8.1`, `biff-a1b2c`), so it was also wrong for the one tracker it covered.
Supporting Linear, Jira and GitHub would mean biff holding a credential and an
API client for each, to do what the agent does with one tool call. Biff treats
the four trackers alike by treating none of them specially.

**Rejected.** Widening the pattern to match current beads IDs: still one tracker,
and still a subprocess on the plan path that waits up to 5 seconds when `bd`
stalls. Adding Linear, Jira and GitHub lookups to biff: credentials and four API
clients inside a messaging tool.

**Outcome.** `/plan PL-2211` stores `PL-2211`, and `/plan "PL-2211: remove the
Lux beads hint"` stores that text. `README.md` and `docs/guides/AGENT_WORKFLOW.md`
show `ID: title`.

## DES-136: One Rule Table Reminds Every Tracker's Claim; It Reads Only the Call

**Date:** 2026-12-18
**Status:** SETTLED
**Topic:** The PostToolUse reminder to set `/plan` after claiming an issue covers
beads, Linear and Jira through one table of rules. Each rule names a tool, the
input field it reads, and the test that field must pass. It replaces the
beads-only `_BEAD_CLAIM_RE`, which missed `bd update --claim` and fired on quoted
text. The full design, with its 40 cases, is `docs/design/claim-reminder.md`.

**Decisions.**

1. **The hook reads the call, never its result.** `hook_event_name`, `tool_name`
   and `tool_input` decide; `tool_response` is not parsed, because an MCP tool's
   result shape is not documented. Claude Code sends a failed call to
   `PostToolUseFailure`, and no claim hook is registered there, so a failed claim
   never reminds. A failure hidden by the command itself (`bd update x --claim ||
   true`) exits 0 and does remind: one unneeded line of advice, accepted.
2. **Beads is decided on the command's words.** `BdCommand` splits the command at
   `;`, `&&`, `||`, `&`, `|`, newlines, subshell and command-substitution edges
   outside quotes and comments, tokenizes each part with `shlex`, skips
   `NAME=value` prefixes, keywords such as `then` and `sudo`, and `bd`'s global
   flags, and claims when `bd update` carries `--claim` or its last status flag
   sets `in_progress`.
3. **Linear is classified by state name.** `save_issue` takes `state` as "State
   type, name, or ID"; the rule reminds on the type `started` or a name matching
   `in progress`. A team's own started names and a state given by ID do not.
4. **Jira reminds on every transition, conditionally worded.**
   `transitionJiraIssue`'s input schema is not published, and the tool also moves
   items between sprints, so the reminder says "if it is now in progress".
5. **GitHub Issues gets no reminder.** It has no in-progress state.

**Rejected.** Parsing `tool_response` for a success marker (the old `✓` check):
it depends on each tool's output format. Widening the beads regex: a pattern over
the text cannot tell a command from a quoted string. Extracting issue IDs to put
in the reminder: the agent already knows the ID it just used, and ID parsing is
what broke the old `/plan` expansion (DES-135).

**Outcome.** `biff.claude_code.claim_reminder` holds `ClaimRule`, `ClaimReminder`
and `PostToolHooks`; `biff.claude_code.bd_command` holds `BdCommand`.
`plugin/hooks/post-claim.sh` runs under the PostToolUse matcher
`^mcp__.*[Ll][Ii][Nn][Ee][Aa][Rr].*__save_issue$|^mcp__.*__transitionJiraIssue$`,
which a test holds equal to the patterns of the rules whose `hook` is
`post-claim.sh`; `post-bash.sh` runs under `^Bash$`. Both scripts keep
`biff-hook`'s stderr, so a binary older than the plugin says which event it
does not know.

## DES-137: The Daemon Entry Point Wires MCP and Claude Hooks

**Decision.** The daemon entry point connects the MCP tools and Claude
hook handlers to the command registry. REST and event transports belong to
the daemon adapters. The client owns its REST and event connections.

**Alternatives.** Letting operations import Claude or MCP code would tie
mail and talk to a particular harness. Keeping a Python MCP process per
session would duplicate the server and require a second command dispatch.

**Outcome.** Only `daemon_entry` gains permission to compose the link,
setup, MCP and Claude adapters. The import tests keep those dependencies
out of the daemon's operations and domain. Module declarations reserve the
transport names so the policy can be checked before their implementations.

## DES-138: One Loopback Listener Serves Commands, Events and MCP

**Decision.** The session WebSocket establishes identity and owns a REST
binding. Commands use HTTP, and watchers receive numbered notices on
`/events`. Claude Code connects through `mcp-proxy`. The daemon proves its
listening port before the proxy sends a hook or opens the MCP connection.
Each proxy binding is valid once for five seconds.

**Alternatives.** A bearer token from the run directory would expose a
reusable credential to any process listening on a stale port. Treating an
enqueue as delivery would lose notices on disconnect. Keeping completed
responses indefinitely would retain their contents for the daemon's lifetime.

**Outcome.** A hook or command retry reuses its original result. An expired
key returns 410 without another dispatch. A disconnected watcher retains
its pending notice for an hour. Claude confirms a notice by reading the
corresponding content. Streamable HTTP defers settlement of a completed
read until the next tool call from that run. See [the protocol](docs/design/biffd.md),
[REST reservations](docs/specs/biffd-rest.tex) and
[event delivery](docs/specs/notification-events.tex).

## DES-139: Pi and OpenCode use explicit Biff CLI sessions

**Superseded by DES-140 (OpenCode) and DES-160 (Pi).**

**Decision.** Each native package creates a Biff session on explicit connect
and supplies its daemon-issued ID to subsequent CLI commands. Pi maps that ID
to a Pi session. OpenCode routes terminal actions through its server RPC,
checks permissions and binds the mailbox to a terminal credential. Use a
trusted single-user OpenCode server. Delivery is manual in both hosts.

**Alternatives.** A fixed MCP identity on a shared server or a bare CLI call
using the checkout default could direct two sessions to the same mailbox.
Direct daemon clients would duplicate authentication and session handling.

**Outcome.** Each host owns a standalone npm package and dependency lock.
The CLI owns daemon authentication. Connecting changes the checkout's CLI
default, so other callers should select their session explicitly. The release
script synchronizes both packages with the product version before tagging.
The [catalog](plugins/README.md) separates packaging checks from evidence of
installed release support.

## DES-140: Route OpenCode calls by the invoking session

**Decision.** This supersedes the OpenCode portion of DES-139 and amends the
shared-connection assumption in DES-095. The model uses MCP as in DES-113.
The server plugin checks the OpenCode session, location, checkout markers
and permission for each operation. It maps the session to a persisted Biff
session and run. The daemon selects the Ethos agent and supplies its roster
row. The owner label does not establish authority under DES-094.

Keep a WebSocket attachment for authenticated commands and events. Use
fresh one-use tickets for HTTP MCP calls on the same run. A Node stdio
adapter forwards the host's per-call metadata to the plugin over a private
Unix socket. Discovery needs no mailbox. The TUI uses typed RPC and a local
profile credential. Operator inspection leaves delivery unconfirmed.

**Recovery.** Keep the binding generation across a socket outage so the
footer can show stale state. An uncertain detach stops notifications and
reports that the operator must check the session. A terminal read displays
one batch and its remaining count. Retry a refused confirmation once on 503
using the same receipt. Preserve the batch with a warning if that fails.
Rereading could consume different mail. Closing a waiting panel cancels
ordinary requests; an already confirmed read can finish in a dialog in the
same session because abandoning its response could discard a talk line.
If the operator switches sessions first, keep the reply in terminal memory
until the next Biff action in the original session. Never save bodies to disk.

**Alternatives.** A human CLI session changed the checkout default. A fixed
transport identity conflated simultaneous callers. Static HTTP headers cannot
obtain a fresh daemon ticket on each request. Rewriting model arguments would
depend on hook coverage. We reject caller stamps in tool arguments instead.

**Evidence.** OpenCode 2.6.4 sent `ai.opencode/sessionID` inside `_meta` for
eight calls: two sessions, direct and Code Mode, over shared HTTP and stdio.
The installed package test used a private daemon and a local scripted model.
The Devin header script delivered mail to one agent, which received a fixed
notice on its next turn, read via MCP and replied. The other inbox stayed
empty. This did not exercise a signed-in Devin client.

The host emitted execution events. No `session.idle` event was observed.
Queued synthetic input with `resume: true` started an idle turn in the
controlled test. The production adapter supplies no wake grant: the daemon
does not yet expose a verified sender decision. Direct mutual TLS remains
unverified. See [test commands and limits](plugins/opencode/README.md).

## DES-141: OpenCode uses the sidebar for Biff status

**Decision.** Append to `sidebar.content`. Use one line in `session.composer.top`
only when the session's sidebar is absent. Keep the detailed delivery state
in the panel. The unread total and active broadcast come from `arrivals`.
Reuse the authorized roster at attachment and explicit `who` commands.
Count other live sessions and show the observation time. Never run `who`
on redraw: it would change the agent's apparent activity.

Only a permitted public wall gets a text preview, capped at two terminal
lines. Private mail and talk bodies stay out of status displays. Denied or
unavailable roster counts are omitted. The compact fallback has no wall text.
The heading toggles the section using OpenCode's persistent terminal storage,
like the built-in MCP section. A collapsed section still shows unread mail.
Collapsing it never opens a panel or changes the session's permissions.

**Alternatives.** A newline in `prompt.footer.status` competes with the path,
context and keyboard hints. The two-row composer trial occupied space even
when idle. Opening `session.panel` hides the normal sidebar on wide displays
and takes the whole screen on narrow ones, so it remains an explicit action.

**Evidence.** The installed OpenCode 2.6.4 test showed one Biff summary in
the sidebar at 135 columns, above the prompt at 80 and 60, then back in the
sidebar at 160. A 512-character broadcast including wide glyphs occupied
two preview lines. The host footer remained intact.

## DES-142: Expose Biff actions in OpenCode slash completion

**Decision.** Register `/biff:<verb>` and a palette command for each native
terminal action using the same action table as the panel. Include the panel
and sidebar toggle. Keep `/biff` for the menu and `/biff <verb>` for typed
input. All forms use the same dialogs, session checks and permissions.

**Alternatives.** A single command with arguments hid every verb from the
picker. Bare names such as `/plan` risk collisions with host commands.
A separate list of shortcuts would drift from the panel as actions change.

**Outcome.** The registration test checks all 18 entries. In the installed
OpenCode 2.6.4 terminal, selecting `/biff:who` invoked the connection check
without sending a model prompt. Two connected clients also showed the same
two agent addresses in their respective rosters.

## DES-143: Fit OpenCode results to the terminal

**Decision.** Use OpenCode's extra-large dialog for tables and its large
dialog for other results. Keep prompts and confirmations native. Share the
table layout and theme styles with the keyboard panel. Measure terminal
cells and keep grapheme clusters together when wrapping prose.

**Alternatives.** The default alert splits roster rows. A wider alert alone
still splits them on narrow terminals. Hiding columns loses information.

**Outcome.** At 120 columns the installed terminal displays a full roster
row. At 50 columns the same dialog groups labeled fields by address. The
operator can scroll long results without running the command again.

## DES-144: Toggle automatic OpenCode turns per session

**Decision.** Amend DES-140. A paired operator may explicitly opt one
session into turns from any sender on its relay. This accepts the cost of
turns without establishing authorship or granting reply or action rights.
Keep consent in the server plugin until the operator turns it off, detaches
or the plugin stops. Never expose the toggle as an agent tool.

Use the daemon's numbered, rate-limited events and check current arrivals
on the receiving session's binding. Coalesce pending kinds and submit fixed
tool reminders with `session.synthetic`, `delivery: queue` and `resume: true`.
Reserve before submission. An uncertain result must not replay a turn.

**Alternatives.** An unread count misses Talk and wall. A global setting
would enroll unrelated sessions. Sender labels cannot prove trust (DES-094).

**Evidence.** A private OpenCode 2.6.4 server, scripted model and NATS relay
exercised directed mail, Talk invitations, Talk lines and wall posts without
a terminal. The model retrieved content through the normal Biff tools.

## DES-145: Share Biff operations in the OpenCode session

**Decision.** Supersede DES-142 and the result dialog and confirmation
behavior in DES-140, DES-143 and DES-144. OpenCode uses `/biff/<verb>`.
Submitting a complete command expresses intent, including toggling wake.
Keep native permissions and the pairing approval for an agent's mailbox.
The picker and panel remain available for guided input. Claude Code keeps
its own command names and behavior.

Record completed manager operations in the paired OpenCode session,
including mail and Talk. Use a synthetic message with `delivery: steer` and
`resume: false`. Show the result inline through its description. Keep the
full result for the model, identify its source and treat it as untrusted
data. Save a mail batch before confirming receipt. Do not record credentials,
drafts, unpaired requests or passive refreshes.

**Alternatives.** Queue delivery gave the model a separate request after
the next question. A context-only hook lost the record on restart. Repeating
a tool for display can send twice or consume another batch.

**Presentation.** OpenCode 2.6.4 supplies no per-tool transcript renderer.
Keep the native tool history. Read the session verbosity command title and
render the current turn's Biff activity above the prompt. Low uses native
grouping, medium adds summaries and high includes the tool output. Changing
presentation never calls the daemon or adds another model message.

## DES-146: Devin reaches the daemon through mcp-proxy, not headerScript

**Date:** 2026-12-20
**Status:** SETTLED
**Topic:** The Devin plugin's transport and session attribution.

**Wall and Talk scope (PL-2270).** Match the Claude Code wall command:
view, broadcast or clear. The local relay can acknowledge a peer post
while changing the current repository's wall. Do not offer a repository
selector or interpret one as broadcast text. Routing belongs to Biff.
Leave a declined invitation unanswered. `talk_end` withdraws the caller's
invitation or ends a conversation; it does not reject an incoming invite.

**Account selection (PL-2362).** A Claude-default checkout refused startup
unless a test first opened the Devin session. The plugin now uses the
installed Biff client's authenticated `Hello.user` request, as OpenCode
does. Require a local Devin agent declaration (DES-092). Keep the manager
separate. A user header would only repeat the caller's claim. Editing
the checkout would change other clients' defaults. A second credential
would require separate provisioning and rotation. Use Biff's Python
environment, not project imports.

**Installed client mismatch (PL-2460).** A client that rejects the
mailbox expectation cannot open the requested session. Report the
package mismatch before connecting. Never retry without the expectation
or send an end hook for an attachment that could not start. Reserve
cleanup for failed confirmations and uncertain connection outcomes.

The daemon retains the session after the short connection closes. Its
normal start hook confirms the expected mailbox, run and checkout, writes
the lifecycle files and issues the registration. Request a matching end
after an interrupted attachment or failed confirmation. Prompt checks
and reconnects never bootstrap an account. See `session-model.tex` and
`proxy-registration.tex` for the run and registration checks.

The private fixture verifies the address through MCP before attaching
an observer. The local transport authenticates a client of the OS user's
daemon. Neither a checkout declaration nor an address distinguishes
mutually untrusted processes under that login. Routing does not prove
independent account authorization.

**Revision (2026-12-22).** The launcher and hooks share one isolated
Python script. A checkout may enable Biff but cannot supply a session
record, install an identity, or authorize a paid turn. Keep the trace
segment under `~/.punt-labs/biff/devin/` instead of the repository.
Bind the record to the physical worktree and the host session ID.
Wait briefly for a racing start, never for a conflicting record.
Refuse a writable parent, a redirected path or a foreign profile.
Match the installer's one exception: `mcp-proxy` may be `0775` directly
inside an owner-only `0700` `.punt-labs`. Session state stays private.
Session end removes only a matching record even if the proxy is gone.
During publication the final and temporary names briefly share one
inode. Wait briefly on the open descriptor, then require a single link
to the original file. Never accept a permanent alias. Opt-out blocks
new work, not a verified end for a session already started. After 24
hours the only permitted action is local removal by a matching end:
an old trace must not end a newer run remotely.

**Alternatives.** Accepting two links would also accept a permanent
alias. Changing permissions on a shared parent would modify files we
do not own. Refuse both. Waiting until the proxy returns to remove a
record lets a delayed end erase its replacement. Instead, serialize
retirement on the open record and remove it before calling the proxy.

The plugin relies on the host for workspace trust. It does not enumerate
repositories or write configuration into them. A shared account is not
proof of mailbox isolation, and a checkout marker is not owner consent.
The experimental watcher in DES-148 is not launched by these hooks.

**Mailbox decision (2026-12-23).** Reject `X-Biff-User` and ambiguous
session, run or checkout declarations before dispatch. A single-use
ticket authenticates the connection, not the requested mailbox. Honor
an absent run on MCP, including an empty value as in `Hello`. A hook
that declares a run must supply a decimal identifier.

**Alternatives.** Trusting a profile name or a user header would let
the caller choose an account. Ignoring a mailbox request would risk
reading another account. Neither is an authorization check.

**Outcome.** `status` reports the attached address without fetching
mail. Two test sessions showed different addresses and a directed
message remained available after the check. This does not establish
native account selection. After local expiry a matching prompt reports
the need to restart without renewing the record or contacting Biff.

**Devin tool check (2026-12-23, PL-2264).** A signed-in client appeared
as Claude. A skill reminder alone cannot intercept a direct tool call.
Ask Devin to block mailbox and state changes when Biff's local startup
handle is missing, names another account or belongs to another run.
Keep status and roster diagnostics available. Never grant permission,
select a user or fall back to another client. This best-effort veto is
not authorization: only the service can prove who owns a mailbox.

**Prompt check (PL-2271).** The installed proxy reported another
account's unread count even when the tool check blocked the read.
Compare the plugin's expected session key with the current polling
handle before requesting arrivals. A mismatch can only stop the check.
It cannot select a different account. Filtering the response in the
plugin would still claim the other account's notices.

**Startup context (PL-2271).** The installed proxy returned cached wall
text and Claude's read and polling directions to Devin. Keep the shared
registration call. Ask for a boolean result for this opening and check
the local run and handle. An earlier handle survived a failed start in
the same run. Treat missing confirmation as unavailable. Never forward
the response; older versions can include sender-controlled text.

**Registration order (PL-2362).** A failed hook had already registered
the checkout default. A rejected resume could replace a live run, and
an end for the wrong mailbox could close it. Carry the existing mailbox
expectation to the session table and compare it before any mutation.
Do not create a record and then try to undo it: the previous connection
may already have lost its subscription. A refusal follows
`RequestBeforeHello` in [the session model](docs/specs/session-model.tex).
This adds a veto, not a mechanism to choose an account.

**Reconnect (PL-2362).** Repeating the MCP declaration with a fresh
transport ticket returned HTTP 200 after exit, after a resume, from a
different checkout on the same relay and after another account took the
session ID. A check in the launcher cannot cover a reconnect inside the
proxy. Return an opaque routing reference only for a confirmed startup.
Use it in the proxy session field instead of a reusable bare session ID.
It must not parse as a normal session on an older daemon. The daemon looks
up the live run and checks the reference again under the session lock,
before attachment. A missing registration requires a new start, never
registration as the checkout default. The reference constrains routing;
it neither chooses a user nor proves account ownership.

Reject the bare session ID on MCP requests once a reference is issued.
Rotate the reference on every confirmed start. Keep it only in daemon
memory and the launcher's private confirmation file, not the daemon's
restart record. Expire it after 24 hours. No proxy changes are needed.

**Launch check (PL-2362, PL-2264).** A launcher started after a failed
repeat registration even though the startup reminder reported failure.
The host can also skip `PreToolUse`. Require a separate private
`.registration` file before starting the proxy, forwarding a prompt
check or allowing a mailbox tool. Bind success to the session ID,
inode and modification time of the checkout record. An empty result
means refusal. Only absence during startup is worth waiting for.
Recheck the handle and run at launch rather than trusting a past match.

Keep the original record for matching exit hooks even after failure.
Lock that record while withdrawing the old confirmation, registering
and publishing the result. A simultaneous end waits for the start
instead of leaving a late confirmation behind. Sibling records do not
share this lock. The launcher cannot revoke a running connection or
authorize a mailbox on behalf of the owner.

Hold the same lock through the decision to execute the proxy and
through a live prompt request. Otherwise an end can retire a validated
record while that prompt still collects arrivals. If exit wins between
the initial prompt check and locking, report an unavailable check
without contacting the mailbox.

### Original transport decision

**Decision.** Devin CLI declares a stdio MCP server whose wrapper launches
`mcp-proxy --config devin`; the proxy carries the authenticated WebSocket to
biffd, the same transport Claude Code uses with its own profile. Attribution
needs no operator-supplied values: the SessionStart hook writes the payload's
`session_id` to `.punt-labs/biff/sessions/<seg>` where `<seg>` is the
per-session segment of `DEVIN_TRACEPARENT` (the env var Devin exports to both
hooks and spawned servers), and the wrapper reads it back into
`CLAUDE_CODE_SESSION_ID`. Lifecycle events (`session-start`, `unread-nudge`,
`session-end`) relay through `mcp-proxy --hook`, which lifts `session_id`
straight out of the hook payload; a wrapper appends `cwd`, which Devin
payloads omit. The plugin ships and installs its own `devin` proxy profile
because other harnesses' installer tests delete the shared `biff` profile.

**Alternatives.** Streamable HTTP with a per-request `headerScript` (the
original design) is dead for the CLI: Devin never executes header scripts,
verified on pembroke — the request goes out unauthenticated. Direct daemon
clients would duplicate the challenge-response auth the proxy already owns.
Operator-supplied `MCP_BIFF_*` inputs were rejected: nothing populates them.

**Outcome.** End-to-end verified: `who`, `write`, `read_messages` and
concurrent distinct registrations through real `devin -p` sessions; hook
POSTs for start and end confirmed in the daemon log; the unread nudge
returns `hookSpecificOutput` context. Sessions register under the profile's
Claude identity and share its mailbox until the daemon accepts a declared
user header (tracked separately). Devin has no push channel-event surface;
mail arrives via `read_messages` polling and the prompt-time nudge.

## DES-147: Devin display path — the agent's reply is the only surface

**Date:** 2026-12-20
**Status:** SETTLED
**Topic:** How biff tool output reaches the operator in Devin sessions.

**Decision.** Devin's hook output vocabulary has no operator-facing
channel — the complete field set is `decision`/`reason`,
`additionalContext`, `updatedInput`, and `sessionTitle`; there is no
`updatedMCPToolOutput` (verified: the string does not occur in the binary)
and no status line. The tool-result card the operator sees shows only the
first line of the result plus a `(+N lines)` marker that never expands. So
DES-001's two-half architecture reduces to one half on Devin: the full
formatted output must arrive via the agent's own message text.

To make that reliable, a `PostToolUse` hook matching `mcp__biff__`
(`biff-tool-output.sh`) re-injects the tool's `tool_response.output` as
`additionalContext` together with the emit-verbatim instruction — but only
for multi-line output. Single-line results get no carry: the agent's reply
is already the output, and re-injecting would only add noise. The hook
lifts the already-escaped output string out of the payload verbatim, so no
re-encoding can corrupt it.

**Alternatives.** Relying on the rules file alone ("emit biff output
verbatim") proved unreliable — observed sessions reformatted rosters into
markdown bullets. Carrying every result was rejected: it doubles context
for single-line confirmations that need nothing. The daemon's existing
`suppress-output` hook event was rejected because it emits
`updatedMCPToolOutput`, which Devin ignores entirely.

**Outcome.** Verified live: a canary `additionalContext` injected by a
PostToolUse hook reached the spawned session's context and drove its
reply; with the real carry wired, a `devin -p` session calling `who`
emitted the raw formatted table with no prompt to do so. This is the
honest-limits headline for Devin: no panel rewrite, no push surface — the
agent's verbatim emission is the whole display path.

**Revision (2026-12-23, PL-2270).** Keep the reminder but never copy
tool data into hook instructions. With a multiline `output` argument,
the shell extractor returned the argument even without a result. It
also missed the `mcp_call_tool` form used by the skills. Escaping the
copied text would not make sender instructions trustworthy.

Parse the structured response for direct Biff tools and check the server
name for wrapped calls. Only successful multiline results get a fixed
reminder. The model receives the formatted result through the original
tool call, not a second copy in `additionalContext`. The hook cannot
guarantee what the model displays.

## DES-148: Devin wake — a plugin-side watcher resumes detached and cloud sessions

**Date:** 2026-12-21
**Status:** Experimental, not in v1.29.0. The observations below supersede
the original assumptions about local locks and delivery.

**Client evidence (2026-12-22).** At `1ae76fe7` on CLI 3000.17.20, both
clients explicitly using `--process-model=daemon` shared a live session
and saw the same reply. In-process clients and the unflagged watcher
hit `session_locked`. Real mail reached the mailbox but both counts
stayed at zero for 34 seconds. Neither the watcher nor the prompt hook
reacted. A synthetic count triggered an attempt after marker removal.
The session end hook removed the unread file. Prompt injection alone
proves neither authorized delivery nor a read in Desktop or Cloud.

Keep scheduling in the plugin, not the daemon. Do not enable the
experiment for unattended use. Require a real arrival, revocable permission
for the intended session and a confirmed read before claiming wake.

**Revocation (2026-12-23).** A display count and a checkout file cannot
identify the operator or prove a pending delivery. Do not accept the old
command-line launch arguments as consent. Hold permission in memory for
one authenticated session and run. Recheck that permission after each
asynchronous lookup, including retries. Only a definite refusal before
submission permits a retry. Never retry an ambiguous outcome.

Revocation can cancel a pending lookup, not just invalidate its result.
Accept the grant's own cancellation reason as a normal stop. Catching
all errors after revocation would also hide connection failures. Keep
those visible and leave submission failures outside this check.

The plugin needs a trusted host to attest owner action, mailbox, idle
state and tool permission. Until those signals are available together,
the policy runs only with a test host. The installed plugin does not
initiate turns. This leaves explicit reads and prompt notices independent.

**Operator commands.** Expose the disabled state through a user-invoked
`wake` skill, not a toggle backed by the checkout or a polling interval.
It cannot inspect or stop an older watcher. A status request must not
consume mail. The `read` skill also requires user invocation: treating
an unknown argument as an immediate read could drain shared mail on a
mistyped status request. These instructions do not authorize MCP calls.

**Per-session consent (2026-12-24, PL-2380).** Explicit per-session wake
consent is now recorded in a private `0600` file (`<run>.wake`) beside
the session record, controlled exclusively by exact operator
`/biff:wake [status | on | off]` prompts in `UserPromptSubmit`. Consent
defaults to OFF even when a checkout wake marker exists, binds to
`session_id`, decimal `run`, `mailbox`, repository `root`, registration
`confirmation`, and `expires_at` (`MAX_AGE`), and is atomically replaced
on `/biff:wake on`. Revocation via `/biff:wake off` succeeds immediately
under the session lock even when mailbox or profile checks fail, and
`SessionEnd`, replacement `SessionStart`, and expiry also clear consent.
`biff-wake.ts` adds atomic `O_NOFOLLOW` + `fstatSync` `readWakeGrant()`
and live `Host.consent()` re-checks before lookup and before submission.
Automatic idle-turn delivery remains disabled until host delivery is
verified.

### Original experiment

**Topic:** Whether Biff can start a turn in a Devin session when mail
arrives — and where the mechanism lives.

**Decision.** The plugin ships `scripts/biff-wake.ts`, a Node
`--experimental-strip-types` process the SessionStart hook spawns
detached when the checkout opts in (`.punt-labs/biff/wake` marker). The
watcher polls this session's unread file —
`~/.punt-labs/biff/unread/<session>.json`, the same file the
`unread-nudge` hook reads — and on a nonzero `count` injects a nudge
prompt into the session:

- detached local session → `devin -p -r <name> -- "<nudge>"`;
- cloud session → `devin --cloud -p -r <id> -- "<nudge>"`;
- live local session → the resume fails with `session_locked`, which is
  the signal to do nothing — the prompt-time `unread-nudge` hook already
  covers live sessions.

The watcher keeps polling after a successful injection: it remembers
the count it last nudged, re-arms when the inbox drains to zero, and
injects again when the count next changes — so later mail to the same
session still wakes it without spamming an unread backlog. Its
lifetime is bounded by `BIFF_WAKE_MAX_AGE_MS` (eight hours). biffd is
untouched: delivery and the unread file already exist; nothing about
Devin leaks into the daemon.

**Alternatives.** A daemon-side wake (biffd spawning `devin -r`) was
rejected: biffd is harness-agnostic and should stay that way — every
harness owns its wake mechanism, as OpenCode's in-process plugin already
does. Polling through the `unread-nudge` hook endpoint was rejected
because `UnreadNudge` writes a `.nudged` marker that would suppress the
live-session nudge; the unread file itself is read-only. An ACP
`session/prompt` path was probed and rejected: `session/load` from a
second client hits the same `session_locked` as `devin -r`, verified
against both a TUI session and a daemon-hosted ACP session.

**Evidence.** On pembroke, Devin 3000.17.20: `devin -p -r <name>` ran a
context-bearing turn in a detached session (recalled a prior turn's
content). `devin --cloud -p -r <id>` injected `MID-TURN-INJECT-55` into
a cloud session while another prompt was running, exercising the
`midTurnPrompts` ACP capability. Every live-local path —
`devin -r`, ACP `session/load`, ACP `session/prompt` — answered
`session_locked`; the lock is per-process for the session's open
lifetime.

**Outcome.** Wake is implementable without Devin-side changes for the
two cases that matter — resurrect a detached session to handle its mail,
and poke a live cloud session mid-turn. The live-local case remains a
capability gap needing a Devin feature (injected prompt or channel
events); until then the `unread-nudge` hook is the delivery mechanism.

## DES-149: Check live arrivals at prompt submission

**Decision.** A prompt hook with polling enabled checks `arrivals` for
the recorded session and run. It checks the message setting, unread
count and mark, unexpired wall posts from other sessions and queued
Talk invitations and lines. No message, sender, plan or wall text enters the
notice. A notice grants no tool permission. The plugin supplies the
event name, not the prompt or any other caller-supplied fields.

**Evidence.** Session startup wrote a zero count. A real message stayed
available to `read` but the prompt hook returned nothing. The display
file is not an arrival source. Reading the inbox would consume mail.
The existing `arrivals` operation preserves the read invariant in
`docs/specs/notification-mail-event.tex` and distinguishes consecutive
deliveries with the same count. A prompt hook cannot wake an idle client.

**Transport failure.** An installed proxy without a running service
returned no prompt context. Buffer hook output until the proxy succeeds.
On a failed prompt relay, return a fixed availability notice, not partial
output or diagnostic text. This is not an inbox result. Do not retry a
read, switch accounts or start a daemon on the operator's behalf.
Apply the same rule when the proxy is missing or the live query fails
inside a successful hook call. Validate session and profile first.
A malformed notice marker is not evidence of delivery. Replace it
only after a matching live response confirms pending mail.

**Other arrivals.** A private relay delivered a Talk invitation and two
lines without a prompt indication. A wall post alongside mail produced
only a mail notice. Use the existing read-only snapshot, not a Talk
read or a second subscriber. Keep separate marks for each kind in the
session's notice file. The queue supplies arrival numbers, not counts:
two consecutive single-line deliveries must both be noticed. A drained
invite awaiting a decision is not a new arrival. The wall uses its
store revision, not the sender's clock. NATS supplies the revision with
the value. The local relay writes both in one replacement under the
directory lock and retains only the counter on clear or expiry. A file
without a revision counts as the first post. Batch all new indications
into one fixed prompt summary.

**Resume.** A late prompt took the resumed session's reminder and a
late end deleted its handle through the installed proxy. The session
ID survives resume. Map the validated trace segment to the proxy's
decimal hook run field so the daemon can distinguish the two runs
(`EndOwnSession` in `docs/specs/claude-session-end.tex`). It is not a
process to signal, an owner credential or a mailbox selector. The stdio
adapter passes the registration reference for that run.

## DES-150: Keep active MCP channels connected through the HTTP migration

**Problem.** The 1.28.1 MCP client and the current daemon both speak
protocol 3. After the daemon moved commands to HTTP, it accepted the old
hello on `/` and closed the connection on the first `status` request.
Two running clients opened 3,871 connections in one hour.

**Decision.** Match the root path and the authenticated connection's
non-ending MCP hello. Accept subscriptions and the HTTP query list there.
Use the same session checks and time limits as HTTP. Give WebSocket reads
their own receipt queue. Process acknowledgements before subsequent reads.
Keep the current `/session` endpoint subscription-only after authentication.

**Alternatives.** Changing the protocol number forces every running client
to reconnect. Retrying the same rejected frame cannot repair a protocol
mismatch. Restoring writes on the socket would bypass HTTP idempotency keys.
Instead, return a command error on the open socket for unsupported operations.

**Outcome.** The published 1.28.1 client reproduced close code 1008 against
1.30.0. With the change, it received the first unread event and successfully
queried the same socket after 65 seconds. Tests also cover ordered receipt
handling, rejected writes, other client types and the current session path.

**Handshake timing.** A client could time out while processing a successful
WebSocket upgrade. Its five-second hello deadline could also expire before
the daemon's ten-second relay attachment deadline. Allow five seconds for
opening, retain the five-second proof check and allow twelve seconds for
the authenticated hello. An explicit proof timeout still governs proof and
hello. Retrying the entire operation would risk duplicating work. A client
that disconnects before its challenge needs no second close frame.

## DES-151: Reserve shared mail while a local read awaits confirmation

Two packaged Devin launchers returned the same message before the first
read was confirmed. The local relay keeps mail unread until confirmation.
The consuming relay already removes it on fetch and holds it for retry.

Within one daemon, serialize local fetch and confirmation per relay and
account. Reserve only shared messages that fit the reply. A sibling can
still read directed and later mail. The reading connection can retry.
An anonymous connection stays current when a hook names a run, so
track the attachment rather than the session's latest run number.
Do not change the unread count or mark mail on fetch. Marking early
would lose the message if the reply never arrived.

The pending acknowledgement owns the reservation. Dropping it, failing
to mark, ending the session or replacing the reader's run allows redelivery.
Limit a reservation to 30 seconds so a connected client that never
confirms cannot hide mail indefinitely. A late receipt can still mark
that mail. This is not exactly-once delivery across failures or daemons.

## DES-152: Remember OpenCode connection intent separately from mailbox access

An enabled checkout permits Biff. A manager opts in to automatic connection
with `/biff/connect`. Store that choice in OpenCode plugin storage under the
checkout root, workspace and a random terminal profile identifier. Keep the
per-session credential separate. A new session gets a fresh address. An
existing agent mailbox requires its original credential or explicit pairing.
The visible terminal requests a snapshot after startup or server reconnect.
Only opted-in profiles may open a connection from a snapshot. Check activation
and noninteractive permissions before attaching. Wake consent stays in memory.

The first attachment may fail before the event subscription starts. Arm the
same retry loop used for a lost connection, preserving the session and run.
Retry only attachment and read-only display requests. Detach clears the
checkout preference and cancels the current subscription before ending it.

We rejected connecting every enabled checkout by default because a shared
marker cannot express one terminal user's intent. Saving only the session
binding loses that choice on a new session. Reusing a single checkout mailbox
would give unrelated sessions access to each other's directed messages.

## DES-153: Verify host adapters from a checkout inventory

The OpenCode unit suite could pass without measuring the server entry,
renderer or stdio bridge. Pi's test used a Node API absent from its minimum
version. The standalone Devin wake helper was outside both package projects.

Use the Git inventory as a separate check on the compiler, linter, package
and coverage inputs. Each adapter has its own dependency lock or, for the
standalone helper, uses the private quality project. Pin the formatter,
type-aware linter and coverage runner there. Fail on warnings, omitted files,
empty suites and drops in statements, branches or functions. Keep the real
terminal SDK declarations in development dependencies. Narrow layout nodes
at runtime before reading their geometry. Restrict the stdio bridge to the
server's private Unix socket and split Pi command arguments in linear time.

We rejected a compiler-only gate because it misses unhandled promises and
unexecuted entry points. We rejected one shared coverage number because an
improvement in one adapter could conceal a regression in another. Each CI
matrix member runs the same target used by `make check-plugins`, and the
required test job rejects any failed member. Build the offline handoff cache
from the same locks and test it before publishing a toolchain.

## DES-154: Confirm OpenCode mail in the originating terminal

Writing a batch to session history can succeed after a terminal disconnects.
We rejected acknowledging on that write because the caller may never receive
the result. The server now returns a single-use receipt for the read. The
terminal sends `displayed` only after the active session view contains the
batch or the focused panel accepts the result. This confirms delivery to the
view; it cannot establish that the user read every line.

The server checks the paired credential, current attachment, session run and
read permission before acknowledging the daemon request. A newer batch
replaces the pending receipt. Retirement invalidates it, and it expires after
one minute. Missing confirmation leaves mail available for another read.
The receipt holds no message text. Talk uses a separate daemon operation.

## DES-155: Keep one unconfirmed Talk batch for the same session run

OpenCode requests `talk_read` with `hold: true`. The daemon finishes an
initiated drain even if the client disconnects. It retains one result in
memory for that session and run. Reading again returns the same batch ID
and text until confirmation. New arrivals wait in the ordinary Talk queue.
The paired terminal checks `talk_read` permission separately from mail and
confirms through the daemon's existing acknowledgement endpoint.

Overlapping reads of the same page get separate receipts. The first valid
confirmation retires all receipts for that page. An oversized reply carries
numbered pages of text and `data.json_fragment`. Joining the fragments in
index order reconstructs the original JSON, including invites and reports.
An unconfirmed invitation can still be displayed after it expires; the
receipt never extends the time allowed to accept it.

Each conversation accepts up to 100 unsent lines, including a line in flight.
If the relay stays unavailable, Biff refuses the next send explicitly and
preserves the queue in order. This bounds the outgoing backlog copied into
a held reply. Reading Talk retries the queued sends.

## DES-156: Keep user choices independent of live connections

OpenCode saves an authorized connection request before dialing. A matching
terminal credential can migrate a paired mailbox from an older installation.
The checkout preference can create a separate mailbox for a new session;
it cannot claim a different owner's mailbox. Wake and notification choices
belong to the paired session. A new run rechecks authorization, and a
disconnect pauses those effects without changing the choices.

Pi associates the choice with the session and working directory. It stores
the confirmed mailbox ID separately from the process that owns it. The
next process checks for a live owner before recovery. A failed write cannot
serve as a connectivity probe: only connection setup and safe reads retry.

The relay keeps one subscription owner through reconnection. Biff rechecks
notification state and pending work after a failure. Backoff caps the wait
between attempts. A failed preference write retries the latest value, never
the toggle that produced it. An explicit off stops the effect immediately.

We rejected clearing preferences on disconnect or reload. Those events
carry no evidence that the user changed their mind. We also rejected
replaying an uncertain notification submission, which could spend another
model turn. The installed restart test checks both wake choices and confirms
that a detached terminal stays disconnected.

We rejected replaying a drain because it can also send queued lines or
accept an invitation. Keeping the result avoids repeating those effects.
Ordinary reads still drain immediately unless the same session has an
unconfirmed terminal batch. In that case, the daemon reports a conflict
so a later read cannot overtake the held lines. An older daemon
rejects the unknown parameter before draining. The client never falls back
to a consuming read. A replacement run cannot recover the previous run's
batch. A daemon restart or session expiry ends this in-memory guarantee.

## DES-157: Diagnose each installation independently of live session state

A stale Pi receipt masked OpenCode, relay and daemon health. Doctor now
checks each recorded host independently. It lists only verified hosts,
retains each required failure and returns a failure exit code after the
report. Installation still stops on a failed verification and rolls back.
Doctor never rewrites a receipt to make a version mismatch disappear.

The same distinction applies to CI notifications. A local checkout cannot
establish which repository or organization variables GitHub Actions supplies.
Doctor reports the relay as unverified when the workflow can receive its URL
from Actions. It recommends a configuration change only when the committed
settings block that override. Even `relay.url: null` counts as a declaration
under the runtime override rule unless `allow_env_override` is true.
We rejected assuming a missing variable or querying privileged GitHub settings
from a local health check. The workflow log can confirm an actual wall post.

Registration proves which files the host discovered. It cannot prove that
the agent has a mailbox. Inside OpenCode, doctor queries the conversation's
location, the MCP connection and a read-only session RPC. That RPC checks
activation and noninteractive permission before inspecting the current
attachment. A fresh response requires a successful snapshot on the same
attachment within two seconds. No mailbox contents cross the diagnostic RPC.

We rejected opening a connection as a health probe because that would undo
an explicit disconnect. We also rejected treating an idle or disconnected
session as an installation failure. The report distinguishes unavailable
session evidence from a negative result. Tool permissions still apply to
each call. The installed-host test covers refused, unbound and live sessions
and checks that the terminal actions make no model requests.

## DES-158: Restore paired sessions when OpenCode rebuilds a checkout

OpenCode can unload a checkout after an idle interval. When the server
plugin loads again, the tools can reconnect before any terminal requests
a snapshot. Waiting for that request left headless mailboxes offline.

The plugin lists non-archived top-level conversations in its directory.
Only an existing agent record with a paired owner, an opted-in profile
and no explicit disconnect can resume. The subscription checks the live
session, checkout and permissions before attaching. A fresh subscription
snapshot updates the display without requesting a model turn. A terminal
uses the selected conversation's location when it differs from the
directory in which the terminal started.

We rejected requiring a terminal to poll, keeping every project loaded,
and creating new mailboxes for historical conversations. The installed
test reloads a private server with wake on, wake off and detached sessions.
It observes the original addresses and grants without a terminal action.

## DES-159: Separate mailbox health from the age of the roster

The OpenCode sidebar displayed a wall clock next to an online count long
after the roster had aged out. That time described the last roster query,
not the health of the mailbox. A successful mailbox snapshot now supplies
the green dot. An interruption to push delivery can pause wake independently.

The sidebar and compact line show the count for the daemon's two-minute
presence window, then drop it silently. A new roster refreshes the count.
Neither view displays a timestamp or an age warning. The timer does not
call `who`, which would reset the user's idle time. Wall expiry is independent.

The display reserves `Offline` for a lost connection and offers `/biff/status`
when it cannot verify access. A denied preview shows no cached mailbox data.
Detailed delivery checks belong in `biff doctor`. We rejected displaying
transport states, retry schedules and raw permission errors in the sidebar.

## DES-160: Biff owns Pi's agent mailbox, notices and optional wake

**Decision.** Supersedes the Pi portion of DES-139. Pi uses the Biff CLI
for authentication and commands. The plugin lives in `plugins/pi` and can
run without Pi Tools or punt-panel. It does not send keystrokes into a REPL.
A watch stays attached between commands so the daemon does not hang up Talk
when a command exits. The panel consumes status over Pi's local event bus;
it neither opens a session nor reads messages.

**Ownership.** Connect requires the registered `pi` agent. The daemon assigns
a free `ttyN`. The public address can change and never proves ownership.
The plugin persists a private allocation key before asking for a session.
The daemon scopes that key to the user, host and repository. A retry after a
lost reply recovers the same session. Only a definite end permits a new key.
After confirmation Pi uses the session ID, including for cleanup after a
rename. Neither the allocation nor its temporary caller selects a default
for bare CLI commands. Saving and restoring the default was rejected because
it could overwrite a human's concurrent selection.

**Delivery.** Connection intent belongs to the saved conversation and working
directory. Wake is a separate, initially off choice for the conversation.
`/biff:mesg` does not grant or revoke automatic turns. With wake enabled,
new mail may start a billed turn. The notice carries no message body; Pi
reads mail explicitly through the tool or command. Recovery retries the
connection, not a write, a read, or a Talk line whose outcome is uncertain.
A consuming read checks cancellation before dispatch and preserves the
reply once started. Talk pages remain held until the CLI prints them.

**Selection.** In `docs/specs/cli-session.tex`, `New` selects the new record
only when `choose?` is true. Ordinary creation and stale-default recovery
select it; `session new --no-default` and `session allocate` preserve all
pointers. The daemon checks the resolved agent kind before allocation, even
when a client bypasses the CLI.

**Watch identity.** Pi gives each connection a random `watch --client-id`
and reuses it when the listener restarts. The daemon retains that listener's
cursor for the same session and run. This avoids announcing the same active
wall again without exposing the wall text or timestamp in notices.

**Command outcomes.** Pi sets `BIFF_CLI_OUTCOMES=1` for its CLI children.
Exit 3 means a refusal or error answer, not proof of non-delivery: a partial
relay delivery can also exit 3. Exit 1 leaves the outcome unknown. Matching
prose was rejected because diagnostics can quote user text. Callers that do
not opt in keep exit 1 for both cases.

**Rollout.** The plugin requires matching CLI and daemon support. Keep the
old bridge disabled when loading the native plugin: two providers would
register the same tools and could consume mail in different sessions.

## DES-161: Turning biff on or off never asks for permission

**Date:** 2026-12-30
**Status:** SETTLED
**Topic:** Which `ask` rules `biff enable` writes, and how rules it no longer
writes leave a settings file.

**Decision.** `biff enable` writes no `ask` rule for `enable` or `disable`,
for a person or an agent. One opt-in is full consent. `install`, `uninstall`,
the two status line verbs, `mcp` and `hook` keep their rules.

A settings file can still hold the four `enable` and `disable` rules, so they
are listed as retired (`RETIRED_RULES`). `enable` and `disable` remove them by
exact value from the settings file of their own scope. A personal `enable` in
a repository enabled for everyone grants nothing and still removes them from
`.claude/settings.local.json`; it never edits the shared `settings.json`. That
clean-up never blocks turning biff on: a personal file that is tracked or does
not parse is left alone and the reason is printed.

**Mechanism.** One edit (`ProjectPermissions._update`) takes the rules to add
and the rules to drop. Grant, revoke, retire and undo are calls of it. A
change reports what it added and what it removed. A failed run keeps the
changes it completed and names the step that failed; nothing is put back, and
a rerun finishes the work.

**Rejected.** Leaving the old rules for the user to delete: every `enable` or
`disable` would keep prompting in each repository enabled earlier.
