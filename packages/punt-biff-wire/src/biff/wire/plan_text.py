"""The longest plan, and clipping generated plan text to it."""

from __future__ import annotations

__all__ = ["PLAN_MAX_LENGTH", "truncate_plan"]

PLAN_MAX_LENGTH = 512
"""Longest accepted plan; matches ``Message.body`` and ``WallPost.text``."""


def truncate_plan(text: str) -> str:
    """Clip machine-generated plan text to fit :data:`PLAN_MAX_LENGTH`.

    Generated hints (a branch name, a commit subject) are not user-supplied
    plans and must never reach the reject path — a long branch would otherwise
    fail its own automatic ``/plan`` and leave the plan cleared.  An over-long
    value is cut to ``PLAN_MAX_LENGTH`` with a trailing ellipsis; a value that
    already fits is returned unchanged.
    """
    if len(text) <= PLAN_MAX_LENGTH:
        return text
    return text[: PLAN_MAX_LENGTH - 1] + "…"
