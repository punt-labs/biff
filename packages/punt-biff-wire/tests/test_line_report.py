"""A line report: the wire record of what became of one line a session sent."""

from __future__ import annotations

from typing import get_args

import pytest
from pydantic import ValidationError

from biff.wire.line_report import LineOutcome, LineReport


@pytest.mark.parametrize("outcome", get_args(LineOutcome.__value__))
def test_each_outcome_survives_the_wire(outcome: str) -> None:
    report = LineReport.model_validate(
        {"line": "hi", "partner": "eric:tty1", "outcome": outcome}
    )
    again = LineReport.model_validate(report.model_dump(mode="json", by_alias=True))
    assert again == report
    assert again.outcome == outcome


def test_an_unknown_outcome_is_refused() -> None:
    with pytest.raises(ValidationError):
        LineReport.model_validate(
            {"line": "hi", "partner": "eric:tty1", "outcome": "lost"}
        )


def test_a_report_without_its_partner_is_refused() -> None:
    with pytest.raises(ValidationError):
        LineReport.model_validate({"line": "hi", "outcome": "sent"})
