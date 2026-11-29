"""What a spill records as its relay tells accounts apart, and holds no URL text."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from biff.daemon.relay_identity import NO_IDENTITY, RELAY_PREFIX, RelayIdentity
from biff.daemon.spill_entry import Spilled
from biff.models import BiffConfig, RelayAuth

if TYPE_CHECKING:
    from pathlib import Path

_KEY: Final = b"k" * 32


def _config(
    url: str | None = "tls://connect.ngs.global",
    auth: RelayAuth | None = None,
    repo: str = "biff",
) -> BiffConfig:
    return BiffConfig(user="kai", repo_name=repo, relay_url=url, relay_auth=auth)


def _id(config: BiffConfig, key: bytes = _KEY) -> str:
    return RelayIdentity(key).of(config)


def _creds(path: Path, name: str) -> RelayAuth:
    file = path / name
    file.write_text("creds")
    return RelayAuth(user_credentials=str(file))


def test_private_and_demo_credentials_on_one_host_never_match(tmp_path: Path) -> None:
    private = _config(auth=_creds(tmp_path, "private-org.creds"))
    demo = _config(auth=_creds(tmp_path, "demo.creds"))
    assert _id(private) != _id(demo)


def test_a_missing_credential_does_not_match_a_present_one(tmp_path: Path) -> None:
    assert _id(_config(auth=_creds(tmp_path, "p.creds"))) != _id(_config(auth=None))


def test_two_clusters_sharing_a_first_server_never_match() -> None:
    one = _config("tls://h:4222,tls://h2:1")
    other = _config("tls://h:4222,tls://h3:1")
    assert _id(one) != _id(other)


def test_the_same_relay_and_credentials_match_across_a_restart(tmp_path: Path) -> None:
    auth = _creds(tmp_path, "p.creds")
    before = _id(_config(auth=auth))
    after = _id(_config(auth=RelayAuth(user_credentials=auth.user_credentials)))
    assert before == after


def test_a_different_repository_is_a_different_identity() -> None:
    assert _id(_config(repo="a")) != _id(_config(repo="b"))


def test_a_different_token_is_a_different_identity() -> None:
    one = _config(auth=RelayAuth(token="aaaaaaaaaa"))
    two = _config(auth=RelayAuth(token="bbbbbbbbbb"))
    assert _id(one) != _id(two)


def test_the_local_relay_has_an_identity_that_can_replay() -> None:
    assert _id(_config(url=None)).startswith(RELAY_PREFIX)


@pytest.mark.parametrize("url", ["x", "QZXJ7WKV", "Q" * 32, "tls://", "tls://[bad"])
def test_a_url_no_relay_matches_has_the_constant_identity(url: str) -> None:
    assert _id(_config(url)) == NO_IDENTITY


def test_a_secret_typed_after_the_scheme_appears_nowhere_in_the_identity() -> None:
    secret = "q" * 40
    identity = _id(_config(f"tls://{secret}"))
    assert (secret in identity, identity.startswith(RELAY_PREFIX)) == (False, True)


@pytest.mark.parametrize(
    "recorded",
    ["relay.example:4222|repo", "<unknown host>|repo", NO_IDENTITY, "local|repo"],
)
def test_a_recorded_relay_not_made_by_a_keyed_digest_never_replays(
    recorded: str,
) -> None:
    entry = Spilled.model_validate_json(
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", '
        f'"session_key": "kai:s", "relay": "{recorded}", "held": []}}'
    )
    assert entry.never_replays


def test_mail_with_no_recorded_relay_predates_the_field_and_is_filed() -> None:
    entry = Spilled.model_validate_json(
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", "held": []}'
    )
    assert not entry.never_replays


def test_a_keyed_identity_replays() -> None:
    entry = Spilled.model_validate_json(
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", '
        f'"relay": "{_id(_config())}", "held": []}}'
    )
    assert not entry.never_replays
