"""Tests for ``biff.wire.plan_text``: clipping generated plan text."""

from __future__ import annotations

from biff.wire.models import validate_plan
from biff.wire.plan_text import PLAN_MAX_LENGTH, truncate_plan


class TestTruncatePlan:
    def test_short_text_unchanged(self) -> None:
        assert truncate_plan("→ short") == "→ short"

    def test_at_cap_unchanged(self) -> None:
        text = "x" * PLAN_MAX_LENGTH
        assert truncate_plan(text) == text

    def test_over_cap_clipped_to_fit(self) -> None:
        result = truncate_plan("x" * (PLAN_MAX_LENGTH + 100))
        assert len(result) == PLAN_MAX_LENGTH
        assert result.endswith("…")

    def test_clipped_result_passes_validate_plan(self) -> None:
        # a generated hint from a pathologically long branch must not fail
        # its own automatic /plan — truncated output is always acceptable.
        validate_plan(truncate_plan("→ " + "b" * 1000))
