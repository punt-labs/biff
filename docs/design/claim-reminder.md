# Claim reminder for beads, Linear and Jira

When an agent moves an issue to in progress, biff reminds it to set its plan as
`/plan ID: title`, so teammates see what it is working on. One rule table
covers beads, Linear and Jira. GitHub Issues has no in-progress state and gets
no reminder.

## Decisions

1. **One rule table, input only.** Each rule names a tool, the input field it
   reads, and the test that field must pass to mean "moved to in progress".
   The hook reads `hook_event_name`, `tool_name` and `tool_input` and never
   parses `tool_response`. The response shape of an MCP tool is undocumented.
2. **A failed call does not remind; a masked failure may.** Claude Code sends
   a failed call to `PostToolUseFailure`: it "Runs when a tool that started
   executing fails ... the tool threw an error, or an MCP tool returned an
   error result" (code.claude.com/docs/en/hooks; its failed `npm test`
   example, exit 1, arrives as `PostToolUseFailure`). `bd` exits 1 on every
   failed claim (Evidence). The claim hooks are registered under `PostToolUse`
   only, and `ClaimReminder` stays silent unless `hook_event_name` is exactly
   `PostToolUse`. A command that hides `bd`'s exit status
   (`bd update x --claim || true`, `| tail`, `; echo done`) exits 0, arrives as
   `PostToolUse`, and reminds. Accepted: the cost is one unneeded line of
   advice, and the old guard (a `✓` in stdout) depended on `bd`'s output
   format, which decision 1 rules out.
3. **No issue-ID parsing.** The reminder names the tracker and the tool that
   gives the title; the agent already knows the ID it just used. Parsing IDs
   out of commands is what broke the old beads support (`bd-a3f8.1`,
   `biff-a1b2c` failed `^[a-z]+-[a-z0-9]{2,4}$`).
4. **Jira reminds on every transition.** Atlassian describes
   `transitionJiraIssue` as "Transition an work item to a new status, and/or
   assign it to a sprint or backlog", and does not publish its input schema
   (Unverified). The hook cannot tell a move to "In Progress" from a move to
   "Done" or a sprint change, so every successful call reminds, worded
   conditionally: "You just transitioned a Jira issue. If it is now in
   progress, set your plan ...".
5. **Linear classifies by name.** `save_issue` takes `state` as "State type,
   name, or ID". The hook reminds when `state` is the type `started` or a name
   matching `\bin[ _-]?progress\b`, case-insensitive. A team's own started
   names ("In Review", "Doing", "WIP") and a state given by ID do not remind.

## Evidence

| Fact | Source |
|------|--------|
| `--claim` sets assignee and `in_progress` | `bd update --help`: "Atomically claim the issue (sets assignee to you, status to in_progress; idempotent if already claimed by you)" |
| `-s` is `--status` | `bd update --help`: `-s, --status string  New status` |
| Global flags that take a value | `bd --help`: `--actor string`, `--db string`, `-C, --directory string`, `--dolt-auto-commit string` |
| Failed claim exits 1 | Probe in a scratch database: `bd update probe-zzz --claim` → exit 1, `Error resolving probe-zzz: no issue found matching "probe-zzz"`; `--status bogus` → exit 1 |
| Successful claim exits 0, also when repeated | Probe: `bd update probe-otl --claim` twice → `✓ Updated issue: probe-otl — probe issue` both times |
| Linear `save_issue` `state` | Linear MCP `save_issue` input schema, field `state`: `"description": "State type, name, or ID"`, `"type": "string"` |
| Linear workflow state types | Linear MCP `get_issue` returns `statusType` (`"statusType": "started"` for "In Progress", read on PL-2241 2026-12-18); the type set is backlog, unstarted, started, completed, canceled, triage (Linear docs, "Issue statuses"; not re-read, unverified) |
| Jira tool names and descriptions | support.atlassian.com/atlassian-rovo-mcp-server/docs/supported-tools/: `getJiraIssue` "Get a Jira work item by ID or key."; `transitionJiraIssue` as quoted in decision 4 |
| Hook matchers are unanchored JavaScript regexes over `tool_name` | code.claude.com/docs/en/hooks |

## Unverified

- **Jira `transitionJiraIssue` input.** Only tool names and one-line
  descriptions are published; the schema needs an authenticated MCP client.
  Decision 4 makes the rule independent of it.
- **Linear state type list.** Only `started` is used; it was read from a live
  `get_issue` answer.

## Tool names

An MCP tool's name is `mcp__<server>__<tool>`, and `<server>` depends on how
the server was installed:

| Install | Linear | Jira |
|---------|--------|------|
| claude.ai connector | `mcp__claude_ai_Linear__save_issue` | `mcp__claude_ai_Atlassian__transitionJiraIssue` |
| Plugin | `mcp__plugin_engineering_linear__save_issue` | `mcp__plugin_engineering_atlassian__transitionJiraIssue` |
| `claude mcp add` | `mcp__linear__save_issue`, `mcp__linear-server__save_issue` | `mcp__atlassian__transitionJiraIssue` |

## Rule table

| Tracker | Hook script | `tool` pattern | Input field | Claim when | Title from |
|---------|-------------|----------------|-------------|------------|------------|
| beads | `post-bash.sh` | `^Bash$` | `command` | `BdCommand.claimed_by(command)` | `bd show <ID>` |
| Linear | `post-claim.sh` | `^mcp__.*[Ll][Ii][Nn][Ee][Aa][Rr].*__save_issue$` | `state` | matches `(?i)^\s*(started\|.*\bin[ _-]?progress\b.*)\s*$` | Linear `get_issue` |
| Jira | `post-claim.sh` | `^mcp__.*__transitionJiraIssue$` | none | always | Jira `getJiraIssue` |

Rules are checked in table order and the first whose `tool` matches decides:
its field test reminds or stays silent, and no later rule is tried. A field
that is missing or not a string is silent.

### `hooks.json`

Each rule names the hook script that receives its calls. A script's matcher
is its rules' patterns joined with `|`, so it runs for exactly the calls the
table can claim: `^Bash$` for `post-bash.sh` (anchored, so `BashOutput` does
not run it), and for `post-claim.sh`:

```json
{
  "matcher": "^mcp__.*[Ll][Ii][Nn][Ee][Aa][Rr].*__save_issue$|^mcp__.*__transitionJiraIssue$",
  "hooks": [{"type": "command", "command": "${CLAUDE_PLUGIN_ROOT}/hooks/post-claim.sh"}]
}
```

A test reads `hooks.json` and asserts, for each script, that its matcher equals
`"|".join(rule.tool.pattern for rule in ClaimReminder.default().rules_for(script))`.
The `hook` field is typed `Literal["post-bash.sh", "post-claim.sh"]`, so a rule
cannot name a script that has no matcher.

### Beads command parsing

`BdCommand(command).claims()` decides on tokens, never on a regex over the text:

1. Remove each here-document body (the lines after a `<<WORD` or `<<-WORD`
   operator, up to the line holding only `WORD`): it is data, not commands.
   Split the command into segments at newlines and at `;`, `&&`, `||`, `&`,
   `|`, `(`, `$(`, `)` and backticks outside quotes and comments; a `#` that
   starts a word begins a comment that runs to the end of the line. Tokenize
   each segment with `shlex.split(segment, comments=True)` (POSIX mode); a
   segment `shlex` cannot split (unbalanced quote) is skipped.
2. In each segment skip leading `NAME=value` tokens and the words `!`, `{`,
   `if`, `elif`, `then`, `else`, `while`, `until`, `do`, `time`, `nohup`,
   `command`, `exec` and `sudo`. The next token must have basename `bd`;
   otherwise the segment is not a `bd` call.
3. After `bd`, skip global flags: a flag in `{--actor, --db, -C, --directory,
   --dolt-auto-commit}` also consumes the next token unless written `--flag=value`;
   any other token starting with `-` is skipped alone. The next token must be
   `update`.
4. The segment claims when a later token is `--claim`, or when the last
   status flag sets `in_progress`: `--status in_progress`, `-s in_progress`,
   `--status=in_progress`, `-s=in_progress` or `-sin_progress`. A later
   `--status open` overrides an earlier `in_progress`, as it does in `bd`.

Any claiming segment makes the command a claim. Quoted text is one token, so
`git commit -m "bd update x --claim"` and `bd update x --notes "try --claim"`
do not claim.

Not recognized, and so silent: a prefix command that takes arguments
(`timeout 5 bd ...`, `sudo -u kai bd ...`), a command substitution inside
double quotes (`echo "$(bd update x --claim)"`), and a status in capitals.

## Classes and entry points

Two new modules, within the three-classes-per-module limit:

- `biff.claude_code.bd_command`: `BdCommand`, `@final`. `BdCommand(command)`
  splits the command into segments; `claims() -> bool` applies the steps above;
  the classmethod `claimed_by(command: str) -> bool` is the beads rule's
  `accepts` test.
- `biff.claude_code.claim_reminder`:
  - `ClaimRule`: `@dataclass(frozen=True, slots=True)` with `tracker: str`,
    `hook: HookScript` (`Literal["post-bash.sh", "post-claim.sh"]`),
    `tool: re.Pattern[str]`, `field: str` (empty for "no field"),
    `accepts: Callable[[str], bool]`, `title_from: str`, and
    `reminder() -> str`. The Jira rule's reminder carries the conditional
    wording through a `conditional: bool` field.
  - `ClaimRule.reminder()` renders one sentence pattern for every tracker:
    `"You just moved a {tracker} issue to in progress. Set your plan so
    teammates see it: /plan <ID>: <title>, with the title from {title_from}."`
    With `conditional` set (Jira) the first sentence becomes
    `"You just transitioned a Jira issue. If it is now in progress, set your
    plan ..."`. Tests assert the tracker name and `title_from` appear.
  - `ClaimReminder`: `@final`, built by the classmethod `default()` from the
    three rules, with `reminder_for(payload: dict[str, object]) -> str | None`
    and `rules_for(hook: HookScript) -> tuple[ClaimRule, ...]`, which returns
    the rules whose calls that script receives. The `| None` return carries an
    inline justification comment (PY-TS-14): absence is the contract, and
    callers chain handlers with `or`. The `dict[str, object]` payload carries
    one too: it is the hook's JSON wire boundary.
  - `PostToolHooks`: `@final`, holding a `ClaimReminder`; `default()` builds it
    from `ClaimReminder.default()`. Its methods `bash(data) -> str | None`
    (`ClaimReminder`, then `check_plan_hint`, then `check_wall_hint`) and
    `claim(data) -> str | None` (`ClaimReminder` only).

`handle_post_bash` and `_BEAD_CLAIM_RE` are deleted from `hook.py`.
`_hook_entry._cc_post_bash`, a new `_hook_entry._cc_post_claim`, and the
`post-bash` and new `post-claim` commands in `hook_commands` each read the
input, call the matching `PostToolHooks` method and emit the result; none
holds a handler chain of its own. Enablement gating stays where it is today:
`_hook_entry` gates every event not in `UNGATED_CC_EVENTS` before dispatch
(`post-claim` is not added to that set), and `hook_commands` checks
`is_biff_enabled()` inside each command.

`plugin/hooks/post-claim.sh` is `post-bash.sh` with `post-claim` in place of
`post-bash`. Both call `biff-hook ... || true` without discarding stderr: the
hook never fails the tool call, and a `biff-hook` too old to know the event
says so. Both new modules are registered in
`.punt-labs/oo-ratchet/rings.toml` and `tests/layer_map.json`.

## Cases

Each row names its test. Rows 1–34 are tier 2 unit tests in
`tests/test_claim_reminder.py` (`ClaimReminder` and `BdCommand`) and
`tests/test_post_tool_hooks.py`. Rows 35–37 run the real `plugin/hooks/*.sh`
with the project's `biff-hook` and are marked `@pytest.mark.subprocess`, which
`addopts` excludes: `make check` does not run them; `make test-subprocess` (or
`-m subprocess`) does, and the test stage records that run. Rows 38–40,
52 and 53 are tier 2 and read `hooks.json` or use a stub `biff-hook`, as
`tests/test_session_init_hook.py` does, so enablement and registration stay
under `make check`. Every unit payload
carries `hook_event_name` unless the row says otherwise.

| # | Test | Event | Tool | Input | Expected |
|---|------|-------|------|-------|----------|
| 1 | `test_bd_claim_flag` | PostToolUse | Bash | `bd update probe-otl --claim` | beads reminder |
| 2 | `test_bd_status_space` | PostToolUse | Bash | `bd update probe-otl --status in_progress` | beads reminder |
| 3 | `test_bd_status_equals` | PostToolUse | Bash | `bd update probe-otl --status=in_progress` | beads reminder |
| 4 | `test_bd_status_short` | PostToolUse | Bash | `bd update probe-otl -s in_progress` | beads reminder |
| 5 | `test_bd_status_quoted` | PostToolUse | Bash | `bd update probe-otl --status "in_progress"` | beads reminder |
| 6 | `test_bd_global_flags_and_two_ids` | PostToolUse | Bash | `bd --db p --sandbox update a b --claim` | beads reminder |
| 7 | `test_bd_after_cd` | PostToolUse | Bash | `cd /x && bd update probe-otl --claim` | beads reminder |
| 8 | `test_bd_by_path` | PostToolUse | Bash | `/usr/local/bin/bd update probe-otl --claim` | beads reminder |
| 9 | `test_bd_with_env_prefix` | PostToolUse | Bash | `BEADS_DB=x bd update probe-otl --claim` | beads reminder |
| 10 | `test_bd_masked_failure_reminds` | PostToolUse | Bash | `bd update x --claim \|\| true`; `bd update x --claim \| tail -1`; `bd update x --claim; echo done` | beads reminder (decision 2) |
| 11 | `test_bd_other_status` | PostToolUse | Bash | `bd update probe-otl --status closed` | silent |
| 12 | `test_bd_claim_in_later_segment_text` | PostToolUse | Bash | `bd update probe-otl --title t && echo --claim` | silent |
| 13 | `test_bd_claim_inside_commit_message` | PostToolUse | Bash | `git commit -m "bd update x --claim"` | silent |
| 14 | `test_bd_claim_inside_grep_pattern` | PostToolUse | Bash | `grep "bd update.*--claim" notes.md` | silent |
| 15 | `test_bd_claim_inside_flag_value` | PostToolUse | Bash | `bd update x --notes "try --claim"` | silent |
| 16 | `test_bd_list_in_progress` | PostToolUse | Bash | `bd list --status=in_progress` | silent |
| 17 | `test_unbalanced_quote_segment_skipped` | PostToolUse | Bash | `echo "unterminated; bd update x --claim` | silent |
| 18 | `test_unrelated_command` | PostToolUse | Bash | `git status` | silent |
| 19 | `test_command_missing` | PostToolUse | Bash | `tool_input` is `{}` | silent |
| 20 | `test_command_not_string` | PostToolUse | Bash | `{"command": 3}` | silent |
| 21 | `test_tool_input_not_dict` | PostToolUse | Bash | `tool_input` is `"bd update x --claim"` | silent |
| 22 | `test_linear_in_progress_name` | PostToolUse | `mcp__claude_ai_Linear__save_issue` | `{"id": "PL-1", "state": "In Progress"}` | Linear reminder |
| 23 | `test_linear_started_type` | PostToolUse | `mcp__plugin_engineering_linear__save_issue` | `{"id": "PL-1", "state": "started"}` | Linear reminder |
| 24 | `test_linear_padded_lowercase` | PostToolUse | `mcp__linear-server__save_issue` | `{"id": "PL-1", "state": " in progress "}` | Linear reminder |
| 25 | `test_linear_create_in_progress` | PostToolUse | `mcp__linear__save_issue` | `{"team": "PL", "title": "t", "state": "In_Progress"}` | Linear reminder |
| 26 | `test_linear_other_states` (parametrized) | PostToolUse | `mcp__claude_ai_Linear__save_issue` | `state` each of `Done`, `Todo`, `In Review`, `Doing`, `progressive`, a UUID | silent |
| 27 | `test_linear_no_state` | PostToolUse | `mcp__claude_ai_Linear__save_issue` | `{"id": "PL-1", "title": "t"}` | silent |
| 28 | `test_linear_state_not_string` | PostToolUse | `mcp__claude_ai_Linear__save_issue` | `{"id": "PL-1", "state": 3}` | silent |
| 29 | `test_linear_other_tool` | PostToolUse | `mcp__claude_ai_Linear__get_issue` | `{"id": "PL-1"}` | silent |
| 30 | `test_save_issue_on_other_server` | PostToolUse | `mcp__notion__save_issue` | `{"state": "In Progress"}` | silent |
| 31 | `test_jira_transition` (parametrized over the three Jira names) | PostToolUse | `...__transitionJiraIssue` | `{"issueIdOrKey": "KEY-1", "transition": {"id": "21"}}`; `{}` (sprint-only shape unknown) | Jira reminder, conditional wording |
| 32 | `test_jira_other_tool` | PostToolUse | `mcp__claude_ai_Atlassian__editJiraIssue` | any dict | silent |
| 33 | `test_github_issue_tool` | PostToolUse | `mcp__github__update_issue` | `{"state": "open"}` | silent |
| 34 | `test_wrong_or_missing_event` (parametrized) | `PostToolUseFailure`; `PreToolUse`; field missing | Bash, Linear, Jira | inputs of rows 1, 22, 31 | silent |
| 35 | `test_post_bash_script_reminds` | PostToolUse | Bash | row 1 through `post-bash.sh`, biff enabled | stdout JSON `hookSpecificOutput.additionalContext` carries the beads reminder |
| 36 | `test_post_claim_script_reminds` | PostToolUse | Linear | row 22 through `post-claim.sh`, biff enabled | `additionalContext` carries the Linear reminder |
| 37 | `test_post_claim_script_failure_silent` | PostToolUseFailure | Linear | row 22's input through `post-claim.sh`, biff enabled | empty stdout, exit 0 |
| 38 | `test_post_claim_script_disabled_repo` | — | — | `post-claim.sh` with stdin `{}` in a repo without the enabled marker, stub `biff-hook` | stub not called |
| 39 | `test_hooks_json_matcher_equals_each_scripts_rules`; `test_hooks_json_matcher_names_the_tracker_tools` | — | — | each script's `hooks.json` matcher vs `ClaimReminder.default().rules_for(script)` | equal strings; the `post-claim.sh` matcher, as an unanchored search, matches the seven Tool names entries and not `mcp__notion__save_issue`, `mcp__plugin_biff_tty__plan`, `mcp__github__create_pull_request`, `Bash` |
| 40 | `test_claim_hooks_not_on_failure_event` | — | — | `hooks.json` | `post-claim.sh` and `post-bash.sh` appear under `PostToolUse` only |
| 41–49 | `test_bd_claim_in_other_shell_forms` (parametrized) | PostToolUse | Bash | `sleep 1 & bd update x --claim`; `(bd update x --claim)`; `echo $(bd update x --claim)`; ``echo `bd update x --claim` ``; `if true; then bd update x --claim; fi`; `sudo bd update x --claim`; `bd update x --claim  # it's mine`; `bd update x -s=in_progress`; `bd update x -sin_progress` | beads reminder |
| 50 | `test_bd_claim_inside_a_comment` | PostToolUse | Bash | `git log  # ; bd update x --claim` | silent |
| 51 | `test_bd_last_status_flag_wins` | PostToolUse | Bash | `bd update x --status in_progress --status open` | silent |
| 52 | `test_post_bash_matcher_is_only_bash` | — | — | `post-bash.sh` matcher in `hooks.json` | matches `Bash`, not `BashOutput` |
| 53 | `test_script_passes_on_a_biff_hook_error_without_failing` (both scripts) | — | — | stub `biff-hook` that prints `Unknown claude-code event: x` to stderr and exits 1, biff enabled | script exits 0; the message reaches stderr |
| 54 | `test_bd_claim_text_in_a_heredoc` | PostToolUse | Bash | `cat <<'EOF' > notes.md` / `bd update x --claim` / `EOF` (three lines) | silent |
| 55 | `test_bd_claim_flag_after_a_comment_mark` | PostToolUse | Bash | `bd update x --title foo # --claim` | silent |
| 56 | `test_bd_claim_as_an_if_condition` | PostToolUse | Bash | `if bd update x --status in_progress; then echo done; fi` | beads reminder |

`tests/test_hook.py` tests that call `handle_post_bash` move to the new API or
are deleted with a reason: `TestHandlePostBash` maps onto rows 1–21;
`test_failed_bead_claim_ignored` and `test_is_error_prevents_claim_nudge`
model payloads that cannot occur (`bd` exits 1 on failure; `is_error` is not a
hook field) and are replaced by row 34; the two "no stdout" logging tests go
with the stdout check; the two `_beads_and_lux_on` tests move to
`PostToolHooks.bash`.
