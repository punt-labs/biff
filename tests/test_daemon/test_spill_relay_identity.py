"""What a spill records as its relay tells accounts apart, and holds no URL text."""

from __future__ import annotations

import base64
import json
import time
from importlib import import_module
from typing import TYPE_CHECKING, Final, cast

import pytest

from biff.daemon.operations.relay_identity import (
    NO_IDENTITY,
    RELAY_PREFIX,
    RelayIdentity,
)
from biff.daemon.operations.spill_entry import Spilled
from biff.wire.models import BiffConfig, RelayAuth

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_AAAAAAAAAA = "aaaaaaaaaa"
_BBBBBBBBBB = "bbbbbbbbbb"

_KEY: Final = b"k" * 32


def _config(
    url: str | None = "tls://connect.ngs.global",
    auth: RelayAuth | None = None,
    repo: str = "biff",
) -> BiffConfig:
    return BiffConfig(user="kai", repo_name=repo, relay_url=url, relay_auth=auth)


def _id(config: BiffConfig, key: bytes = _KEY) -> str:
    return RelayIdentity(key).of(config)


def _seed(fill: bytes) -> bytes:
    """Return the text of a user NKey seed made from 32 bytes of *fill*."""
    nkeys = import_module("nkeys")
    encode = cast("Callable[[bytes, int], bytes]", nkeys.encode_seed)
    return encode(fill * 32, cast("int", nkeys.PREFIX_BYTE_USER))


def _jwt(user: str, account: str, exp: int = 1, signer: str | None = None) -> str:
    def part(data: dict[str, object]) -> str:
        raw = json.dumps(data).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    claims: dict[str, object] = {"sub": user, "iss": signer or account, "exp": exp}
    if signer:
        claims["nats"] = {"issuer_account": account}
    return f"{part({'alg': 'ed25519-nkey'})}.{part(claims)}.sig{exp}"


def _write(path: Path, user: str, account: str, exp: int = 1) -> RelayAuth:
    path.write_text(
        "-----BEGIN NATS USER JWT-----\n"
        f"{_jwt(user, account, exp)}\n"
        "------END NATS USER JWT------\n\n"
        "-----BEGIN USER NKEY SEED-----\nSUASECRETSEEDTEXT\n"
        "------END USER NKEY SEED------\n"
    )
    return RelayAuth(user_credentials=str(path))


def _creds(path: Path, name: str) -> RelayAuth:
    return _write(path / name, "UUSER" + name, "AACCOUNT" + name)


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
    assert _id(_config(auth=auth)) == _id(_config(auth=auth))


def test_a_different_repository_is_a_different_identity() -> None:
    assert _id(_config(repo="a")) != _id(_config(repo="b"))


def test_a_different_token_is_a_different_identity() -> None:
    one = _config(auth=RelayAuth(token=_AAAAAAAAAA))
    two = _config(auth=RelayAuth(token=_BBBBBBBBBB))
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


def test_mail_with_no_recorded_relay_never_replays() -> None:
    entry = Spilled.model_validate_json(
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", "held": []}'
    )
    assert entry.never_replays


def test_a_keyed_identity_replays() -> None:
    entry = Spilled.model_validate_json(
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", '
        f'"relay": "{_id(_config())}", "held": []}}'
    )
    assert not entry.never_replays


def test_creds_of_another_account_written_in_place_change_the_identity(
    tmp_path: Path,
) -> None:
    path = tmp_path / "x.creds"
    before = _id(_config(auth=_write(path, "UUSER1", "AACCOUNTA")))
    after = _id(_config(auth=_write(path, "UUSER1", "AACCOUNTB")))
    assert before != after


def test_a_renewed_jwt_of_the_same_account_keeps_the_identity(tmp_path: Path) -> None:
    path = tmp_path / "x.creds"
    before = _id(_config(auth=_write(path, "UUSER1", "AACCOUNTA", exp=1)))
    after = _id(_config(auth=_write(path, "UUSER1", "AACCOUNTA", exp=999)))
    assert before == after


def test_a_moved_or_recreated_file_of_the_same_account_keeps_the_identity(
    tmp_path: Path,
) -> None:
    first = _write(tmp_path / "a.creds", "UUSER1", "AACCOUNTA")
    moved = _write(tmp_path / "elsewhere.creds", "UUSER1", "AACCOUNTA")
    assert _id(_config(auth=first)) == _id(_config(auth=moved))


def test_a_signing_key_account_is_the_issuer_account(tmp_path: Path) -> None:
    one = tmp_path / "one.creds"
    two = tmp_path / "two.creds"
    for path, signer in ((one, "OSIGN1"), (two, "OSIGN2")):
        path.write_text(
            "-----BEGIN NATS USER JWT-----\n"
            f"{_jwt('UUSER1', 'AACCOUNTA', signer=signer)}\n"
            "------END NATS USER JWT------\n"
        )
    same = _id(_config(auth=RelayAuth(user_credentials=str(one))))
    assert same == _id(_config(auth=RelayAuth(user_credentials=str(two))))


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not a creds file",
        "-----BEGIN NATS USER JWT-----\nx.y.z\n------END NATS USER JWT------",
    ],
)
def test_an_unparseable_creds_file_has_no_identity(
    content: str, tmp_path: Path
) -> None:
    path = tmp_path / "bad.creds"
    path.write_text(content)
    assert _id(_config(auth=RelayAuth(user_credentials=str(path)))) == NO_IDENTITY


def test_a_missing_creds_file_has_no_identity(tmp_path: Path) -> None:
    auth = RelayAuth(user_credentials=str(tmp_path / "gone.creds"))
    assert _id(_config(auth=auth)) == NO_IDENTITY


def test_an_nkey_seed_is_identified_by_the_public_key_it_derives(
    tmp_path: Path,
) -> None:
    seed = _seed(b"a")
    other = _seed(b"b")
    (tmp_path / "one.nk").write_bytes(seed)
    (tmp_path / "moved.nk").write_bytes(seed + b"\n")
    (tmp_path / "other.nk").write_bytes(other)

    def of(name: str) -> str:
        return _id(_config(auth=RelayAuth(nkeys_seed=str(tmp_path / name))))

    assert (of("one.nk") == of("moved.nk"), of("one.nk") == of("other.nk")) == (
        True,
        False,
    )


def test_a_garbage_seed_has_no_identity(tmp_path: Path) -> None:
    (tmp_path / "bad.nk").write_text("SUAnotaseed")
    assert (
        _id(_config(auth=RelayAuth(nkeys_seed=str(tmp_path / "bad.nk")))) == NO_IDENTITY
    )


def test_the_identity_holds_nothing_of_the_creds_or_the_url(tmp_path: Path) -> None:
    identity = _id(
        _config("tls://Alice:hunter2pw@relay.example", _creds(tmp_path, "p.creds"))
    )
    shown = identity.removeprefix(RELAY_PREFIX).replace(":", "")
    assert all(c in "0123456789abcdef" for c in shown)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("nats://h", "nats://h:4222"),
        ("tls://h", "tls://h:4222"),
        ("tls://H.Example", "tls://h.example"),
        ("tls://h/", "tls://h"),
        ("tls://a,tls://b", "tls://b,tls://a"),
        ("tls://a,tls://a", "tls://a"),
    ],
)
def test_spellings_of_one_server_list_are_one_identity(a: str, b: str) -> None:
    assert _id(_config(a)) == _id(_config(b))


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("nats://Alice:pw@h", "nats://alice:pw@h"),
        ("nats://u:Secret@h", "nats://u:secret@h"),
        ("nats://h", "tls://h"),
        ("tls://h:4222", "tls://h:4223"),
        ("tls://a", "tls://a,tls://b"),
        ("tls://h", "nats://h:4222"),
    ],
)
def test_different_servers_are_different_identities(a: str, b: str) -> None:
    assert _id(_config(a)) != _id(_config(b))


def test_changed_names_the_class_and_never_a_value(tmp_path: Path) -> None:
    base = _config("tls://a.example", _creds(tmp_path, "p.creds"))
    elsewhere = _config("tls://b.example", _creds(tmp_path, "p.creds"))
    other_account = _config("tls://a.example", _creds(tmp_path, "q.creds"))
    other_key = RelayIdentity(b"z" * 32).of(base)

    said = [
        RelayIdentity.changed(_id(base), _id(c)) for c in (elsewhere, other_account)
    ] + [RelayIdentity.changed(_id(base), other_key)]

    assert said[0] == "relay servers"
    assert said[1] == "credentials account"
    assert said[2].startswith("everything")


def _timed_id(path: Path) -> tuple[str, float]:
    started = time.perf_counter()
    identity = _id(_config(auth=RelayAuth(user_credentials=str(path))))
    return identity, time.perf_counter() - started


@pytest.mark.parametrize(
    "hostile",
    [
        "-" * 1_000_000,
        " \n" * 500_000,
        ("-----BEGIN NATS USER JWT-----" + " " * 30) * 30_000,
        "-----BEGIN NATS USER JWT-----\n" + "a" * 1_000_000,
        "-----BEGIN NATS USER JWT-----\n" + "-" * 1_000_000,
    ],
    ids=["dashes", "whitespace", "repeated-begin", "huge-jwt", "jwt-of-dashes"],
)
def test_a_hostile_creds_file_fails_closed_in_bounded_time(
    hostile: str, tmp_path: Path
) -> None:
    path = tmp_path / "hostile.creds"
    path.write_text(hostile)

    identity, seconds = _timed_id(path)

    assert (identity, seconds < 0.05) == (NO_IDENTITY, True)


def test_a_valid_creds_file_still_parses_after_the_bound(tmp_path: Path) -> None:
    auth = _write(tmp_path / "ok.creds", "UUSER1", "AACCOUNTA")
    assert _id(_config(auth=auth)).startswith(RELAY_PREFIX)


def _entry(relay: str, *bodies: str) -> Spilled:
    held = [
        {"message": {"from_user": "e", "to_user": "kai", "body": body}}
        for body in bodies
    ]
    return Spilled.model_validate(
        {
            "session_id": "s",
            "agent": False,
            "cwd": "/w",
            "user": "kai",
            "relay": relay,
            "held": held,
        }
    )


def test_entries_of_one_relay_merge() -> None:
    relay = _id(_config())
    merged = _entry(relay, "a").merged_with(_entry(relay, "b"))
    assert sorted(m.body for m in merged.messages) == ["a", "b"]


def test_entries_of_different_relays_refuse_to_merge() -> None:
    one, two = _id(_config("tls://a")), _id(_config("tls://b"))
    with pytest.raises(ValueError, match="different relays"):
        _entry(one, "a").merged_with(_entry(two, "b"))


@pytest.mark.parametrize("relay", [NO_IDENTITY, "", "host:4222|repo"])
def test_an_entry_that_never_replays_merges_with_nothing(relay: str) -> None:
    with pytest.raises(ValueError, match="different relays"):
        _entry(relay, "a").merged_with(_entry(relay, "b"))
