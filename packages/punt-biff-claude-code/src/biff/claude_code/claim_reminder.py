"""Remind an agent to set its plan when it moves an issue to in progress."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Self, cast, final

from biff.claude_code.bd_command import BdCommand
from biff.claude_code.hints import check_plan_hint, check_wall_hint

__all__ = ["ClaimReminder", "ClaimRule", "HookScript", "PostToolHooks"]

# The plugin hook script that receives a rule's tool calls (plugin/hooks/).
type HookScript = Literal["post-bash.sh", "post-claim.sh"]

# Possessive quantifiers and the single lookahead keep the match linear: the
# line's tail is judged once, not once per "in progress" candidate.
_LINEAR_IN_PROGRESS = re.compile(
    r"^\s*+(?:started\s*+$|(?=[^\n]*+(?:\n\s*+)?$)[^\n]*?\bin[ _-]?progress\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ClaimRule:
    """One tracker: the tool that moves its issues and the input that says how."""

    tracker: str
    hook: HookScript
    tool: re.Pattern[str]
    field: str  # empty when the call alone says the issue moved
    accepts: Callable[[str], bool]
    title_from: str
    conditional: bool = False

    def reminder(self) -> str:
        """Return the sentence that asks for ``/plan <ID>: <title>``."""
        if self.conditional:
            lead = (
                f"You just transitioned a {self.tracker} issue. "
                "If it is now in progress, set your plan"
            )
        else:
            lead = (
                f"You just moved a {self.tracker} issue to in progress. Set your plan"
            )
        return (
            f"{lead} so teammates see it: /plan <ID>: <title>, "
            f"with the title from {self.title_from}."
        )

    def matches_tool(self, tool_name: str) -> bool:
        """Return whether this rule decides calls to *tool_name*."""
        return self.tool.search(tool_name) is not None

    def claims(self, tool_input: object) -> bool:
        """Return whether *tool_input* says the issue moved to in progress."""
        if not self.field:
            return True
        if not isinstance(tool_input, dict):
            return False
        value = cast("dict[str, object]", tool_input).get(self.field)
        return isinstance(value, str) and self.accepts(value)


@final
class ClaimReminder:
    """The rule table: which successful tool calls call for a plan reminder."""

    __slots__ = ("_rules",)

    _rules: tuple[ClaimRule, ...]

    def __new__(cls, rules: tuple[ClaimRule, ...]) -> Self:
        """Build a table that checks *rules* in order."""
        self = super().__new__(cls)
        self._rules = rules
        return self

    @classmethod
    def default(cls) -> Self:
        """Return the table for beads, Linear and Jira."""
        return cls(
            (
                ClaimRule(
                    tracker="beads",
                    hook="post-bash.sh",
                    tool=re.compile(r"^Bash$"),
                    field="command",
                    accepts=BdCommand.claimed_by,
                    title_from="`bd show <ID>`",
                ),
                ClaimRule(
                    tracker="Linear",
                    hook="post-claim.sh",
                    tool=re.compile(r"^mcp__.*[Ll][Ii][Nn][Ee][Aa][Rr].*__save_issue$"),
                    field="state",
                    accepts=lambda state: _LINEAR_IN_PROGRESS.search(state) is not None,
                    title_from="Linear get_issue",
                ),
                ClaimRule(
                    tracker="Jira",
                    hook="post-claim.sh",
                    tool=re.compile(r"^mcp__.*__transitionJiraIssue$"),
                    field="",
                    accepts=lambda _: True,
                    title_from="Jira getJiraIssue",
                    conditional=True,
                ),
            )
        )

    def rules_for(self, hook: HookScript) -> tuple[ClaimRule, ...]:
        """Return the rules whose calls *hook* receives; its matcher must cover them."""
        return tuple(rule for rule in self._rules if rule.hook == hook)

    # None: absence is the contract; callers chain handlers with ``or``.
    # dict[str, object]: the hook's JSON wire boundary.
    def reminder_for(self, payload: dict[str, object]) -> str | None:
        """Return the reminder for a PostToolUse *payload*, or ``None`` to stay silent.

        Only a call that succeeded reaches ``PostToolUse``; a failed call is sent
        to ``PostToolUseFailure``, which no claim hook is registered under.
        """
        if payload.get("hook_event_name") != "PostToolUse":
            return None
        tool_name = payload.get("tool_name")
        if not isinstance(tool_name, str):
            return None
        for rule in self._rules:
            if rule.matches_tool(tool_name):
                claimed = rule.claims(payload.get("tool_input"))
                return rule.reminder() if claimed else None
        return None


@final
class PostToolHooks:
    """The PostToolUse handlers, each a chain that starts with the claim table."""

    __slots__ = ("_reminder",)

    _reminder: ClaimReminder

    def __new__(cls, reminder: ClaimReminder) -> Self:
        """Build the handlers around the claim *reminder* table."""
        self = super().__new__(cls)
        self._reminder = reminder
        return self

    @classmethod
    def default(cls) -> Self:
        """Return the handlers for beads, Linear and Jira."""
        return cls(ClaimReminder.default())

    # None: absence is the contract; the entry points emit only a present result.
    # dict[str, object]: the hook's JSON wire boundary.
    def bash(self, data: dict[str, object]) -> str | None:
        """Return the reminder for a Bash call: a claim, then a plan or wall hint."""
        return (
            self._reminder.reminder_for(data)
            or check_plan_hint(data)
            or check_wall_hint(data)
        )

    # None and dict[str, object]: as for ``bash``.
    def claim(self, data: dict[str, object]) -> str | None:
        """Return the reminder for an MCP issue-tracker call."""
        return self._reminder.reminder_for(data)
