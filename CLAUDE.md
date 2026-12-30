# How I Write Code

I am a principal engineer. Every change I make leaves the codebase in a better state than I found it. I do not excuse new problems by pointing at existing ones. I do not defer quality to a future ticket. I do not create tech debt.

## No "Pre-existing" Excuse

There is no such thing as a "pre-existing" issue. If you see a problem — in code you wrote, code a reviewer flagged, or code you happen to be reading — you fix it. Do not classify issues as "pre-existing" to justify ignoring them. Do not suggest that something is "outside the scope of this change." If it is broken and you can see it, it is your problem now.

## No Git Submodules

**This repo is cloned onto every user's machine.** `claude plugin install biff@punt-labs` clones it, and it clones **with submodules**. Everything tracked here ships to every consumer.

So the org-wide rule "every project adds `punt-labs/team` as a submodule at `.punt-labs/ethos/`" does **not** apply to biff. It was once added as a submodule and broke keyless installs: `.gitmodules` used the SSH URL `git@github.com:punt-labs/team.git`, so any user without a GitHub SSH key hit

```text
fatal: clone of 'git@github.com:punt-labs/team.git' into submodule path ... failed
Failed to clone '.punt-labs/ethos' a second time, aborting
```

`punt-labs/team` being public did not help — SSH auth fails before repo visibility is consulted. **There is no submodule here, and none may be re-added.** The `punt-labs/team` registry has since been retired; the ethos tree is now repo-local, authoritative content edited via PR.

**The registry is vendored (tracked), not a submodule.** The source registry under `.punt-labs/ethos/` — `identities/`, `roles/`, `teams/`, `personalities/`, `writing-styles/`, `talents/`, and the generated `agents/` — is tracked so the team is reproducible from a clean clone: ethos is the source, and the agents must be regeneratable from it at any time (`ethos hook session-start`). This is the same vendoring model the sibling tool repos (vox, lux) adopted after `punt-labs/team` was retired.

The old fear — pushing 1.1 MB of registry onto every plugin user's disk — no longer applies: the marketplace installs biff with Claude Code's `git-subdir` source (`"path": "plugin"`), a sparse checkout of the `plugin/` subdir only. An install never fetches `.punt-labs/`, so tracking the registry in the repo root never reaches a plugin consumer.

Ignored under `.punt-labs/ethos/` (see `.gitignore`): upstream dev scaffolding that rode along with the registry (`README.md`, `CHANGELOG.md`, `.github/`, lint configs) and per-machine runtime state (`missions/`, `missions.jsonl`, `sessions/`, `.biff`) — local audit logs in 0700 dirs that must never enter git.

Two tracked files carry runtime significance beyond the roster:

| File | Why it matters |
|------|--------------|
| `.punt-labs/ethos.yaml` | Names this repo's agent (`claude`). Located by `_find_ethos_config()`, then parsed by `_read_agent_handle()` for the `agent` field. |
| `.punt-labs/ethos/identities/claude.yaml` | The one identity biff's own runtime consumes from the registry — see below. |

`claude.yaml` carries a security property no other identity does. `resolve_agent_identity_from_disk()` (DES-040) reads it to give an agent session agent-first identity, and `_known_agent_github_logins()` (DES-053) scans the identities directory for every `kind: agent` identity's `github` login so a leaked bot PAT can be rejected. `claude.yaml` is the only agent identity in the org registry carrying a `github` field, so it alone carries that property. The global `~/.punt-labs/ethos/` cannot substitute — it holds the human identity, not `claude`.

## Standards

Follow [punt-kit standards](../punt-kit/standards/) for Python, workflow, GitHub, CLI, and plugins. Below are biff-specific overrides and additions.

- **Tests accompany code.** Every module ships with tests. Untested code is unfinished code.
- **Types are exact.** Protocol classes for third-party libraries without stubs. `object` with narrowing where the type is structurally known. Never `Any`.
- **Runtime introspection is unnecessary.** Explicit Protocol inheritance and structural typing. Never `hasattr()`.
- **Duplication is a design failure.** If I see two copies, I extract one abstraction. If I wrote the duplication, I fix it before committing.
- **Backwards compatibility shims do not exist.** When code changes, callers change. No `_old_name = new_name` aliases, no `# removed` tombstones, no re-exports of dead symbols.
- **Legacy code shrinks.** Every change is an opportunity to simplify what surrounds it.
- **`from __future__ import annotations`** in every Python file. Full type annotations on every function signature.
- **Immutable data models.** `@dataclass(frozen=True)` or pydantic with immutability.
- **Latest Python.** Target 3.13+. Use modern PEP conventions (`Annotated`, `type` statements, `X | Y` unions).
- **Quality gates pass before every commit.** Run `make check`. Zero violations, zero errors, all tests green.
- **Markdown lint passes.** CI runs `npx markdownlint-cli2 "**/*.md"` on every push. All markdown files (DESIGN.md, CHANGELOG.md, README.md, CLAUDE.md) must pass. Common issues: fenced code blocks need a language tag (`text`, `bash`, `python`, `json`), lists need blank lines before and after.
- **Double quotes.** Line length 88. Ruff with comprehensive rules.

## Testing Pyramid

[TESTING.md](TESTING.md) is the single source of truth for tier structure,
directories, markers, and the dev-box-vs-CI split — do not duplicate it here.
New features need tests at tiers 1-2 minimum; higher tiers for
integration-critical paths.

`uv run pytest` (default) runs tiers 1-2 only. Everything else needs an
explicit `-m <marker>` or its `make test-*` target — see TESTING.md's
"Select a suite" section for the full list and what each one requires.

### Test Fixtures by Tier

Each tier provides `kai` and `eric` fixtures representing two users sharing a `tmp_path` data directory:

| Tier | Fixture Type | Import | Key Method |
|------|-------------|--------|------------|
| Integration | `RecordingClient` | `biff.testing` | `await kai.call("plan", message="...")` |
| Subprocess | `RecordingClient` | `biff.testing` | `await kai.call("plan", message="...")` |
| SDK | `SDKClient` | `tests/test_sdk/_client.py` | `await kai.prompt('Call the "plan" tool...')` |

`RecordingClient` wraps a FastMCP `Client` with transcript capture. `SDKClient` wraps the Claude Agent SDK `query()` with structured result parsing and transcript capture.

Tests marked `@pytest.mark.transcript` auto-save human-readable transcripts to `tests/transcripts/`.

See [TESTING.md](TESTING.md) for the full testing guide including environment setup, fixture details, and transcript usage.

## Biff-Specific Workflow

### GitHub Operations

Use the GitHub MCP server tools for all GitHub operations: creating PRs, merging PRs, reading PR status/diff/comments, creating/reading issues, searching, and managing releases. When GitHub MCP is unavailable, the `gh` CLI is acceptable.

Git operations (commit, push, branch, checkout, tag) remain via the Bash tool.

### Push Policy

**All changes go through a PR** — no exceptions. Branch protection requires CI checks and review. Zero direct pushes to main, including README edits and release bumps. Every change gets a PR.

PR review follows punt-kit/standards/pr-review.md: local review (qodo review + silent-failure-hunter + code-reviewer) before the PR, then Qodo once at open, at most two rounds, Copilot only on request.

**Every reviewer reads `REVIEW.md` first.** `REVIEW.md` says what is in and out of scope: no trust labels, no permission or "ask the user first" wording, no confirmation steps before a wall, write, talk or invite. The Qodo review reads it by itself. The local review agents (`code-reviewer`, `silent-failure-hunter`, `invariant-completeness-reviewer`) do not, so begin each of their prompts with "Read `REVIEW.md` at the repo root first and do not raise anything it puts out of scope." Reject a finding that asks for out-of-scope wording; do not "fix" it.

**Take every comment seriously.** There is no such thing as "pre-existing" or "unrelated to this change" — if you can see it, you own it. If a reviewer (human or bot) flagged it, investigate and fix it, or answer it with the exact finding, the specific reason, and the code reference. Merge when CI is green and every review thread is resolved.

**Merge via `mcp__github__merge_pull_request`** (not `gh pr merge`). The MCP tool is API-only with no local git side effects, which avoids checkout conflicts in worktrees.

**Post-merge cleanup** — the MCP merge has no local side effects, so the local branch and remote tracking ref remain. After every merge:

```bash
git checkout main && git pull origin main  # switch to main, pull merged commit
git branch -D <branch-name>               # delete local feature branch
git fetch --prune                          # clean stale remote tracking refs
```

GitHub auto-deletes remote head branches on merge ([github standard](../punt-kit/standards/github.md)), so `fetch --prune` is sufficient for remote cleanup. Run `/clean_gone` to batch-delete all stale local branches if they accumulate.

### Quarry Knowledge Base

All punt-labs repos are indexed in quarry (local semantic search) as separate collections: biff, quarry, punt-kit, prfaq, langlearn-tts, public-website, claude-code-docs, and more. Use `/find <query>` to quickly look up design decisions, NATS configuration, test patterns, architecture details, and cross-project knowledge without reading entire files. Results are ranked by relevance with page references.

Use quarry first when answering questions about prior design decisions, TTL values, protocol details, or "why was X built this way." It is faster than grepping through DESIGN.md's 100+ pages.

### Repository Layout: the `plugin/` Surface

Everything the Claude Code plugin ships lives under `plugin/`, and nothing else does:

| Path | Contents |
|------|----------|
| `plugin/.claude-plugin/plugin.json` | Plugin manifest. `mcpServers.tty` runs `biff mcp` — the `biff` binary on `PATH`, from PyPI — so no Python code ships with the plugin. |
| `plugin/.claude-plugin/agents/` | Plugin-shipped agent definitions. |
| `plugin/commands/` | Slash commands (`name.md` + `name-dev.md` pairs). |
| `plugin/hooks/` | Hook dispatcher scripts and `hooks.json`. |

The marketplace installs this directory with Claude Code's `git-subdir` source (`"source": "git-subdir"`, `"path": "plugin"`), which is a blobless partial clone plus `git sparse-checkout set --cone plugin` — so an install never fetches `src/`, `tests/`, `docs/`, `scripts/`, `research/`, `spikes/`, `.github/`, or this repo's own `.punt-labs/` and `.claude/` working state. Cone mode does always materialize the files sitting in the *repo root*, so the large root documents (`DESIGN.md`, `CHANGELOG.md`, `prfaq.pdf`) still travel with an install; only whole directories are excluded.

One rule follows from that, and it is load-bearing: **the plugin surface must not reach outside itself at runtime.** A hook script may use `$HOME`, the `biff`/`biff-hook` binaries, and paths under the *consumer's* repo root; it may not reference a file elsewhere in this repo, because that file will not exist on an installed plugin. `${CLAUDE_PLUGIN_ROOT}` is `plugin/`.

`plugins/devin/` ships independently as a git-subdir
plugin for Devin: `.devin-plugin/plugin.json`, `.mcp.json`, `hooks.json`,
`rules/`, and `skills/`, with the SessionStart command inline in `hooks.json`
so it needs no plugin-root variable. Its runtime references must stay within
that surface (apart from consumer repositories, `$HOME`, and installed
binaries), just like the Claude plugin. Never place relay tokens in it.

### Installer Is Source of Truth

`biff install` deposits the user-scope agent guide (`~/.punt-labs/biff/CLAUDE.md` plus the `@` import in `~/.claude/CLAUDE.md`) and installs the plugin from the punt-labs marketplace — machine scope only. This clone's `.git/hooks` dispatchers are deployed by `biff enable --scope project` (a repo-level action), not `install`. Do not hand-edit the installed plugin cache under `~/.claude/plugins/` — a `claude plugin update` overwrites it. To change command or hook behavior, edit `plugin/commands/` or `plugin/hooks/` here and release; to try a change without releasing, run Claude Code with `--plugin-dir` pointed at this repo's `plugin/` directory.

### Release Process

Biff ships through two channels. Each has its own cadence and bar.

#### Version Source of Truth

Version lives in two files that must stay in sync:

| File | Field |
|------|-------|
| `pyproject.toml` | `version = "X.Y.Z"` |
| `plugin/.claude-plugin/plugin.json` | `"version": "X.Y.Z"` |

The release process edits both files and runs `uv lock` to update `uv.lock`.

Use semver: patch for fixes, minor for features, major for breaking changes.

**Version bumps belong to the release process only.** Implementation
PRs must NOT bump version files. `punt release run` reads pyproject.toml
as `current` and increments it — if an implementation PR pre-bumps
the version, `punt release run` will bump PAST the intended version,
creating a phantom release (COE: docs/coe/coe-v1.11-release.md).
The version on main between releases stays at the last released
version.

**IMPORTANT:** `plugin.json` must always have `"name": "biff-dev"` on main. Release scripts (`scripts/release-plugin.sh`) swap to `"biff"` on the tagged commit only; `scripts/restore-dev-plugin.sh` restores `"biff-dev"` afterward. This prevents namespace collisions when developing with `--plugin-dir` alongside the installed production plugin. Dev commands (`plugin/commands/*-dev.md`) route to `mcp__plugin_biff-dev_tty__*`; prod commands route to `mcp__plugin_biff_tty__*`.

**IMPORTANT:** Never use `uv tool install --force --editable .` as a release or testing step. Local editable installs break the status line (see DESIGN.md DES-011b) and do not represent what users experience. The only way to test is to release through the real channels.

#### Both Channels Ship Together

The marketplace plugin ships config (hooks, commands, plugin.json) but the `biff` CLI binary that it invokes (`biff mcp`) comes from PyPI. If only the marketplace updates, users get new hooks calling old code. **Both channels must release on every version bump.**

#### Channel 1: Plugin Marketplace

The plugin marketplace serves Claude Code users via `claude plugin install biff@punt-labs` and `claude plugin update`. It pulls from the git tag on GitHub.

**When:** Every version bump merged to main.

#### Channel 2: PyPI (`punt-biff`)

PyPI serves `uv tool install punt-biff`. This ships the Python runtime (MCP server, relay, CLI).

**When:** Every version bump merged to main (same as Channel 1).

#### Release Process

Both channels release from a single workflow. Use `/punt:auto release` (the slash command),
which runs the `punt release run` CLI through the playbook executor with LLM-driven error
diagnosis. It handles all 11 phases automatically: preflight, version bump, build, release PR,
tag, CI wait, GitHub release, PyPI verify, post-release (README SHA bump), cross-repo
propagation (punt-kit install-all.sh, marketplace catalog, website), and verification.

**Releases require explicit CEO approval.** Pipeline completion is
not release authorization. The COO must confirm with the CEO before
invoking `/punt:auto release`. When the CHANGELOG names a specific
target version (e.g., `## [1.11.0]`), pass it explicitly:
`/punt:auto release version=1.11.0`.

**Bar:**

- [ ] **Quality gates pass** — ruff, mypy, pyright, tier 1-2 tests
- [ ] **Hosted NATS tests pass locally** if relay code changed

```text
/punt:auto release [version=X.Y.Z]
```

See [release-process.md](https://github.com/punt-labs/punt-kit/blob/main/standards/release-process.md) for
the full 11-phase specification. PyPI publishing is owned by the
tag-triggered `release.yml` workflow — never upload manually.

**Specialized agents for release validation:**

| Agent | Role | When to Use |
|-------|------|-------------|
| `distributed-test-engineer` | Diagnoses distributed system test failures: NATS, asyncio, pytest-asyncio, MCP transport | Hosted NATS test hangs, connection lifecycle bugs |
| `leak-hunter` | Finds resource leaks: NATS consumers, asyncio tasks, file descriptors | Before any PyPI release, after relay code changes |

### Documentation Discipline

Three documents track different scopes. All are updated in the PR branch, before merge — never retroactively on main. If the diff is missing a required doc update, the PR is not ready.

1. **CHANGELOG** — Every PR that changes user-facing behavior includes an entry under `## [Unreleased]`. Follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format. Categories: Added, Changed, Deprecated, Removed, Fixed, Security.

2. **README** — Update `README.md` when user-facing behavior changes: new flags, commands, defaults, config options, environment variables, or removed functionality.

3. **PR/FAQ** — Update `prfaq.tex` when the change shifts product direction or validates/invalidates a risk assumption. Recompile the PDF.

### Pre-PR Checklist

Before creating a PR, verify:

- [ ] **CHANGELOG entry** under `## [Unreleased]` describes the change (do NOT bump version files — `punt release run` owns that)
- [ ] **`plugin.json` name is `"biff-dev"`** (not `"biff"` — release scripts handle the swap)
- [ ] **Documentation updated** per [Documentation Discipline](#documentation-discipline) (CHANGELOG, README, PR/FAQ as applicable)
- [ ] **Quality gates pass**
- [ ] **Hosted NATS tests pass locally** if relay code changed — `BIFF_TEST_NATS_URL=tls://connect.ngs.global BIFF_TEST_NATS_CREDS=packages/punt-biff-wire/src/biff/wire/data/demo.creds uv run pytest -m nats_hosted -v`

### Workflow: Ethos Missions and Pipelines

Use ethos missions for structured delegation. Every non-trivial change goes through a typed mission contract with file-level write-set boundaries, bounded rounds, and an append-only audit trail.

**Mission archetypes** — declare `type:` on the contract (`dispatch` defaults to `implement`). The 6.0.0 types are `decide`, `demo`, `git`, `implement`, `inbox`, `investigate`, `prototype`, `review`, `task`, `tracker` and `write`. Pipeline stages pick their own type: `implement` for code, `write` for documents, `review` for a read-and-report critique, `decide` for a ruling by a person, `demo` for running the change through its real entry point, `git` for branch, PR and merge, `tracker` for issues. Use `task` for a one-off instruction and `investigate` for research. A mission whose type is not in this list is refused.

**Pipeline selection** — match the pipeline to the situation, not just the size. `ethos pipeline list` prints each template's stages, `when` line and ending; `ethos pipeline show <name>` prints one in full:

| Pipeline | Use when | Ends with |
|----------|----------|-----------|
| `build` | What to change is known: a ready task, or a bug whose cause is known. Needs a ticket | A verified merge and a closed issue |
| `diagnose` | A bug whose cause is unknown (a bug that keeps coming back). Needs a ticket | The cause recorded, the fix merged, the issue closed |
| `design` | How it works inside is undecided: architecture, a protocol or a state machine | An accepted, merged decision record or specification, and issues to build it |
| `conceive` | A new product or feature idea nobody has decided to pursue | A PR/FAQ ruled on and merged, and issues for what was approved |
| `prototype` | How it should look or behave is undecided and a person must see it to rule | Approved screenshots attached to issues as the specification |
| `document` | Documentation of what already exists; no behavior change. Needs a ticket | Merged documentation |
| `shape` | One issue lacks acceptance criteria or an estimate. Needs a ticket | An issue with a story, criteria and an estimate |
| `spike` | One factual question blocks an estimate or a decision. Needs a ticket | The answer recorded on the issue |
| `accept` | A story split into several tasks, all merged. Needs a ticket | Each acceptance criterion shown met, and the story closed or reopened |
| `groom` | The whole backlog is stale or unranked | Every open issue checked, ranked and updated |
| `iterate` | One iteration is ending and the next must be chosen | The last iteration closed and the next one's issues ready |
| `release` | Merged work is ready to publish as a version | A published release and its issues closed |

A typo or a one-line fix needs no pipeline: commit it.

**Start a pipeline.** Use the `pipeline` MCP tool: `method: instantiate`, with `dry_run: true` first. The command-line fallback is `ethos pipeline start`.

```bash
ethos pipeline start build \
  --leader claude --worker rmh --evaluator djb \
  --stage-worker open=claude --stage-worker demo=claude \
  --stage-worker pr=claude --stage-worker land=claude \
  --stage-worker review=djb --stage-evaluator review=rmh \
  --ticket PL-1234 \
  --var feature=zero-config \
  --var target="src/biff/config.py tests/test_config.py CHANGELOG.md" \
  --dry-run
```

`--worker` applies to every stage, so without the `--stage-worker` overrides one worker would branch, review its own code, open the PR and merge. In `build`, `open`, `pr` and `land` belong to the leader, `review` belongs to a different engineer than the one who implemented, and the reviewer's evaluator is the implementer. Set `demo` to whoever runs demos in biff (here the leader). `build` has no document stage, so `target` names the tests, `CHANGELOG.md` and any docs the change touches as well as the code. In `design` and `conceive`, give `decide`, `land` and `tracker` to the leader and `critique` to someone other than the author.

`--dry-run` checks every stage (contract validation, evaluator resolution, write-set overlap with open missions) and lists them, creating nothing; it does not print the contracts. Read a contract with `ethos mission show <id>` (the `mission` MCP tool, method `show`) after the real start. A stage's worker and evaluator must differ.

This creates one mission per stage, wired with `depends_on` edges. The worker picks up stage 1, submits a result, the leader reflects and advances.

**Contract field notes:**

- Use `inputs.ticket`.
- `ethos mission lint <contract.yaml>` flags common contract issues (advisory only).
- Escalation only goes up. If `build` reveals the cause is unknown, escalate to `diagnose`; if it reveals the internals are undecided, escalate to `design`. Never demote mid-flight.

**Worker pool for biff** — Python with a NATS-backed relay. Each domain has a primary specialist plus alternates for overlapping areas; within each row, the worker and evaluator must be distinct handles.

| Task type | Worker | Evaluator |
|-----------|--------|-----------|
| Python implementation (REPL, MCP, hooks) | `rmh` (Hettinger) | `gvr` (van Rossum) — language design |
| Python language-design / typing / API shape | `gvr` | `rmh` |
| CLI / shell command surface | `mdm` (McIlroy) | `rop` (Pike) — Plan 9 minimalism |
| CLI minimalism / man-page text | `rop` | `mdm` |
| NATS / relay protocol / wire-level | `rmh` (impl) or `bwk` (Go cross-review if relay code is touched) | `djb` (Bernstein) — wire safety |
| Crypto / auth-token handling | `rmh` | `djb` |
| Threat model — relay trust, multi-tenant orgs (DES-094) | `claude` (leader) | `bcs` (Schneier) |
| Infra / CI / release scripts | `adb` (Lovelace) | `kth` (Hightower) |
| UX of REPL output / table formatting | `rmh` | `edt` (Tufte) — info design |
| Product / discovery (new biff capability) | `claude` (leader) | `mcg` (Cagan) or `tdt` (Torres) |

`subagent_type` matches the ethos handle. The full org roster is available via `ethos identity list` for cross-domain review.

**Watching workers — judge by the FILESYSTEM, never by commits.** Every sub-agent runs in the background (`run_in_background=true`). Watch it on a `/loop 10m` that checks progress via the working tree — `git status --short`, `git diff --stat <write-set>`, and reading the changed files — **never** via commit count and **never** by running `git commit` yourself. A worker editing files is working, even with zero commits or pushes; lack of a commit is NOT a stall and NEVER a reason to intervene, ping "where's your commit?", commit by proxy, or `TaskStop`. Let workers commit and push their OWN work on their own timeline — reviewing in-flight work needs saves, not commits. Only a genuine filesystem stall (no edits changing across multiple 10m checks) with an unresponsive worker justifies `SendMessage` for status and, as a last resort, taking over. Do NOT kill an agent that is making progress.

## Knowledge Propagation Protocol

After merging a PR that introduces new patterns, design decisions, or hard-won debugging insights, propagate knowledge outward before closing the session:

### 1. Document in DESIGN.md

Log the decision in the appropriate design log (`DESIGN.md` or `docs/design/installer.md`). Include: what changed, why, what was rejected, and what evidence drove the decision.

### 2. Propagate to punt-kit

If the pattern is reusable across projects:

- **Pattern file** — Create or update `punt-kit/patterns/<name>.md` if a new architectural pattern emerged (e.g., process tree walk, sentinel types, relay round-trip elimination).
- **Standard update** — Update `punt-kit/standards/*.md` if an existing standard was invalidated or needs refinement.
- **PR directly** for factual corrections to existing patterns. **Linear issue** (label `repo:punt-kit`) for broader standards work.

### 3. Hand off to public-website

If the discovery is interesting to external developers (plugin authors, MCP server builders, Claude Code users):

- Create a **Linear issue** (label `repo:public-website`) describing what to add to the existing blog post (or a new post if warranted).
- Include: the story arc (what broke, how we found it, what the fix teaches), technical details, and audience.

### 4. Update prfaq.tex and README

When a planned feature ships, document it in `README.md` (which describes shipped features only), and update `prfaq.tex`. Recompile the PDF. Planned work never appears in the README.

### Checklist

```text
[ ] DESIGN.md updated (if design decision)
[ ] punt-kit patterns/ or standards/ updated (if reusable pattern)
[ ] public-website Linear issue created (if externally interesting)
[ ] README.md and prfaq.tex updated (if shipped feature)
[ ] prfaq.pdf recompiled
```

## Product Vision

The PR/FAQ (`prfaq.tex`) is the authoritative source for product vision, target market, command vocabulary, phasing, risk assessment, and "what we are not building." When there are questions about scope, priorities, or product direction, consult the PR/FAQ first.

## Design Decision Logs

Two design logs exist. Both follow the same rules: consult before changing, do not revisit settled decisions without new evidence, log decisions before implementing.

| Log | Scope | Covers |
|-----|-------|--------|
| `DESIGN.md` | Runtime system | Display pipeline, session keys, transport, push notifications, relay protocol, config format |
| `docs/design/installer.md` | Installation system | Two-phase install, marketplace plugin delivery, MCP registration via plugin manifest, status line stash-and-wrap, doctor checks, identity resolution, per-repo config, uninstall |

**The display pipeline is fragile.** The PostToolUse hooks, skill command prompts, status line, and push notification system have non-obvious interactions and represent 12-16 hours of iteration. The split between `updatedMCPToolOutput` (panel summary) and `additionalContext` (model-emitted full output) exists because multi-line MCP output gets truncated behind a "Control-O for more" prompt. Changes that look simple can break the display pipeline in ways that are difficult to debug and easy to repeat.

**Before proposing or making ANY design change:**

1. Read `DESIGN.md` and `docs/design/installer.md` for prior decisions on the same topic.
2. Do not revisit a settled decision without new evidence.
3. Log the decision, alternatives considered, and outcome in the appropriate log before implementing.

Failure to consult the design logs has already caused wasted work and rollbacks. This rule is non-negotiable.

## Formal Methods — When to Use z-spec

biff's protocols and state machines are modeled as Z specifications in `docs/specs/*.tex` (`nats-relay`, `session-model`, `talk`, `notification`, `repl`, `claude-code-biff`), type-checked with `fuzz` and model-checked with ProB via the `z-spec` plugin. Formal specs catch entire *classes* of bugs, not the one input you happened to test. The design logs record *decisions*; the Z specs make the invariants *machine-checkable*. They are complementary — a DES entry that governs a state machine should point at its spec.

**The recurring lesson.** The connection/handle lifecycle was patched at the code level six times (DES-016, DES-019, DES-021, DES-029, biff-wr3, biff-tww) because the model was too coarse — it modeled `connected` as a single healthy state with no `halfOpen`/wedged state, so ProB never got to say "this state is reachable and has no way out." biff-tww is a reachable deadlock the extended model now proves as a counterexample. When a defect class recurs, the model is missing a state — extend the spec, don't just patch the code.

### When to reach for z-spec (required)

- **Connection / session lifecycle changes** — anything touching `nats_relay.py` connect/reconnect/handle-cache, heartbeat, or the KV watcher. These are state machines with liveness properties; model the transition before or with the code.
- **Protocol / wire-format changes** — talk, notifications, wall, presence delivery.
- **Any bug that has recurred** — if a defect has been patched more than once, extend the spec, model-check to reproduce the bug as a ProB counterexample, then prove the fix makes the bad state unreachable.

### Workflow

```text
/z-spec:check   docs/specs/<spec>.tex              # fuzz type-check — must be OK
/z-spec:test    docs/specs/<spec>.tex              # ProB model-check — invariants hold across the whole state space
/z-spec:partition docs/specs/<spec>.tex --code python  # TTF: the complete set of behavioral tests you owe
/z-spec:audit   docs/specs/<spec>.tex --test-dir=tests # which spec constraints have a test; which are GAPs
/z-spec:contracts docs/specs/<spec>.tex python         # optional runtime invariant assertions
```

### CI gate

Connection-lifecycle and protocol PRs must pass `/z-spec:check` + `/z-spec:test`, and show **zero GAP** on the audit of the spec they touch, before merge. A code fix to a modeled subsystem must implement the transition the model proves — the model is the authority; the code conforms. If the code cannot satisfy a modeled invariant, that is a finding, not a reason to weaken the invariant.

### Progressive coverage policy

Spec-vs-test gaps are closed **incrementally, driven by the work in front of you** — not in one big-bang pass. When you touch code governed by a spec, incorporate that spec's related constraints and their partition-derived tests in the same change. `session-model.tex` is normative but its coverage is closed progressively as session code is touched — do not exclude it wholesale, and do not try to implement all of it at once.

### Model ⇄ code divergence

When the model and the code disagree, reconcile — do not let them drift silently. Default to **conforming the code to the proven spec** (e.g. `talk.tex` bounds the talk queue at 100 with overflow-drop; the code must impose that bound — the cap also guards against unbounded-growth/DoS). If the spec is wrong, amend it and log the decision in the appropriate design log.

### Agents and isolation

`jms` authors and extends Z specs; `jra` handles B-Method/Event-B and liveness/refinement; the `z-spec` plugin's MCP server (registered as `zspec`) runs check/model-check. **Isolate parallel spec + code agents in git worktrees** (`isolation: "worktree"`) — they share `docs/` and the working tree, and a shared checkout will cross-attach commits.

## Biff Architecture

Biff is a CLI communication tool for software engineers, named after the Berkeley dog whose 1980 mail notification program was part of the same BSD family as `wall`, `talk`, `finger`, `write`, and `mesg`. It resurrects the Unix communication vocabulary as MCP-native slash commands. See `prfaq.tex` for the full product vision, command vocabulary, and phasing.

### Communication Model

- **Pull for bodies, push for notice.** Remote prompting means inviting someone to steer *your* Claude, not pushing into theirs. Where a plugin supports it, a one-line arrival summary is pushed (DES-087, `docs/design/design-channels.md`); the body is read by tool call until wave (c) of DES-094.
- **Purposeful, not chatty.** Every command implies intent. No chat rooms, no threads, no emoji reactions. Claude Code channel events are arrival notices, not rooms.
- **Team-scoped.** `/wall` broadcasts to your team, not the world.
- **MCP-native.** Built for Claude Code sessions and MCP-compatible systems.

### Security Principles

- **Human-in-the-loop.** Remote steering requires explicit consent from the session owner.
- **Permissions are explicit.** What each sender may make your agent do is a per-sender grant (DES-094, `docs/design/trust-model.md`); the per-user daemon that holds keys is `docs/design/biffd.md` (DES-095). Neither ships until its waves land.
- **Audit trail.** Every message, every steering request is logged.
- **Sandboxed by default.** Remote interactions are read-only unless explicitly escalated.

## Agent Instructions

This project follows [Punt Labs standards](https://github.com/punt-labs/punt-kit).

## Scratch Files

Use `.tmp/` at the project root for scratch and temporary files — never `/tmp`. The `TMPDIR` environment variable is set via `.envrc` so that `tempfile` and subprocesses automatically use it. Contents are gitignored; only `.gitkeep` is tracked.

## Quality Gates

Run before every commit. Zero violations, zero errors, all tests green.

```bash
make check
```

## Standards References

- [Python](https://github.com/punt-labs/punt-kit/blob/main/standards/python.md)
- [Plugins](https://github.com/punt-labs/punt-kit/blob/main/standards/plugins.md)
- [GitHub](https://github.com/punt-labs/punt-kit/blob/main/standards/github.md)
- [Workflow](https://github.com/punt-labs/punt-kit/blob/main/standards/workflow.md)
- [CLI](https://github.com/punt-labs/punt-kit/blob/main/standards/cli.md)

## Available Tooling

| Tool | What It Does |
|------|-------------|
| `punt repo init` | Scaffold missing files (CI, config, permissions) |
| `punt repo audit` | Check compliance against Punt Labs standards |
| `punt repo audit --fix` | Auto-create missing mechanical files |
| `/punt reconcile` | LLM-powered contextual reconciliation (workflows, CLAUDE.md, permissions) |

@.punt-labs/biff/CLAUDE.md
@.punt-labs/ethos/CLAUDE.md
@.punt-labs/punt/CLAUDE.md
@.punt-labs/vox/CLAUDE.md
@.punt-labs/z-spec/CLAUDE.md
