"""Tests for judging a signature that verifies."""

from __future__ import annotations

import pytest

from biff.commands.attestation_verdict import AttestationVerdict

_EXPIRY = "2030-01-01 00:00 UTC"


def _signer(*, pinned: bool) -> AttestationVerdict.Signer:
    return AttestationVerdict.Signer("kai", "@kai", "matches your pin", pinned=pinned)


@pytest.mark.parametrize(
    ("live", "pinned", "state"),
    [
        (True, True, "valid"),
        (False, True, "expired"),
        (True, False, "unpinned"),
        (False, False, "unpinned-expired"),
    ],
)
def test_the_state_follows_liveness_and_the_local_pin(
    *, live: bool, pinned: bool, state: str
) -> None:
    verdict = AttestationVerdict.signed(_signer(pinned=pinned), _EXPIRY, live=live)
    assert (verdict.owner, verdict.state, verdict.standing) == (
        "kai",
        state,
        "matches your pin",
    )


def test_a_pinned_verdict_does_not_disclaim_the_key() -> None:
    verdict = AttestationVerdict.signed(_signer(pinned=True), _EXPIRY, live=True)
    assert verdict.text == f"authorized by @kai: valid until {_EXPIRY}"


def test_an_unpinned_verdict_says_nothing_local_confirms_the_key() -> None:
    verdict = AttestationVerdict.signed(_signer(pinned=False), _EXPIRY, live=False)
    assert "nothing local confirms that key" in verdict.text
    assert verdict.text.endswith(f"expired {_EXPIRY}")
