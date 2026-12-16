"""Tests for the activation source port."""

from __future__ import annotations

from biff.daemon.domain.activation_source import ActivationSource


class _Fixed:
    def status(self) -> str:
        return "Biff checkout: off"


class TestActivationSource:
    def test_an_object_that_describes_itself_is_a_source(self) -> None:
        assert isinstance(_Fixed(), ActivationSource)

    def test_an_object_without_status_is_not_a_source(self) -> None:
        assert not isinstance(object(), ActivationSource)
