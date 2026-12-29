"""The panel and claim-reminder patterns match as before and stay linear."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from itertools import product
from typing import cast

import pytest

from biff.claude_code.claim_reminder import ClaimReminder, ClaimRule
from biff.claude_code.tool_panel import ToolPanel

_OLD_IN_PROGRESS = re.compile(
    r"^\s*(started|.*\bin[ _-]?progress\b.*)\s*$", re.IGNORECASE
)
_OLD_LOGIN = re.compile(r".*Login: *([^ ]*).*")
_SIZE = 100_000
_BUDGET_SECONDS = 1.0


def _linear_rule() -> ClaimRule:
    rules = ClaimReminder.default().rules_for("post-claim.sh")
    return next(r for r in rules if r.tracker == "Linear")


def _strings(pieces: tuple[str, ...], longest: int) -> list[str]:
    return [
        "".join(parts)
        for n in range(longest + 1)
        for parts in product(pieces, repeat=n)
    ]


def _timed(action: Callable[[], object]) -> float:
    start = time.perf_counter()
    action()
    return time.perf_counter() - start


def test_state_matches_as_before() -> None:
    rule = _linear_rule()
    pieces = ("started", "In Progress", "in_progress", " ", "\n", "x", "progress")
    differing = [
        state
        for state in _strings(pieces, 4)
        if rule.claims({"state": state}) != (_OLD_IN_PROGRESS.search(state) is not None)
    ]
    assert differing == []


def _finger_summary(line: str) -> object:
    output = ToolPanel("finger", line).render()["hookSpecificOutput"]
    return cast("dict[str, object]", output)["updatedMCPToolOutput"]


def test_login_matches_as_before() -> None:
    pieces = ("Login:", " ", "bob", "x Login:", "\t")
    differing = [
        line
        for line in _strings(pieces, 4)
        if line.strip() and _finger_summary(line) != _OLD_LOGIN.sub(r"\1", line)
    ]
    assert differing == []


@pytest.mark.parametrize(
    "state",
    ["in progress " * (_SIZE // 12) + "\nx", " " * _SIZE + "x", "a " * _SIZE],
    ids=["repeated-candidates", "leading-spaces", "no-match"],
)
def test_state_is_linear(state: str) -> None:
    rule = _linear_rule()
    assert _timed(lambda: rule.claims({"state": state})) < _BUDGET_SECONDS


def test_login_is_linear() -> None:
    panel = ToolPanel("finger", "a" * _SIZE)
    assert _timed(panel.render) < _BUDGET_SECONDS
