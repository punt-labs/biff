"""``StateBlueprint`` uses the relay it is given, or the one that does nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff._cli_runtime import CliInvocation
from biff.cli_display import CliDisplay
from biff.models import BiffConfig
from biff.relay import DormantRelay, LocalRelay
from biff.server.state_factory import StateBlueprint

if TYPE_CHECKING:
    from pathlib import Path

    from biff.relay import Relay


class _FalseyRelay(LocalRelay):
    """A relay a truthiness test would mistake for no relay."""

    def __bool__(self) -> bool:
        return False


def _blueprint(relay: Relay | None) -> StateBlueprint:
    return StateBlueprint(
        BiffConfig(user="kai", repo_name="_test-blueprint"),
        CliInvocation.repo_toggle(),
        CliDisplay.status_display(),
        relay=relay,
    )


def test_an_injected_relay_is_used_even_when_it_is_falsey(tmp_path: Path) -> None:
    relay = _FalseyRelay(tmp_path / "injected")

    assert _blueprint(relay).build().relay is relay


def test_with_no_relay_the_state_gets_the_one_that_does_nothing() -> None:
    assert isinstance(_blueprint(None).build().relay, DormantRelay)
