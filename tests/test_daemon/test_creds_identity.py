"""A creds file is read as nats-py reads it, and a bad one gives no identity."""

from __future__ import annotations

import base64
import json
from operator import attrgetter
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import pytest
from nats.aio.client import Client as NatsClient

from biff.daemon.operations.relay_identity import (
    NO_IDENTITY,
    RELAY_PREFIX,
    RelayIdentity,
)
from biff.daemon.stores.seed_key import SeedKey
from biff.wire.models import BiffConfig, RelayAuth

if TYPE_CHECKING:
    from collections.abc import Callable

_KEY: Final = b"k" * 32
_BEGIN: Final = "-----BEGIN NATS USER JWT-----"
_END: Final = "------END NATS USER JWT------"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _jwt(claims: object) -> str:
    return f"{_b64(b'{}')}.{_b64(json.dumps(claims).encode())}.sig"


def _file(path: Path, text: str) -> str:
    path.write_text(text)
    return str(path)


def _block(jwt: str) -> str:
    return f"{_BEGIN}\n{jwt}\n{_END}\n"


def _id(path: str) -> str:
    config = BiffConfig(
        user="kai",
        repo_name="r",
        relay_url="tls://relay.example",
        relay_auth=RelayAuth(user_credentials=path),
    )
    return RelayIdentity(_KEY).of(config)


_GOOD: Final = {"sub": "UUSER", "iss": "AACCOUNT"}


@pytest.mark.parametrize(
    "payload",
    [
        {**_GOOD, "nats": "x"},
        {**_GOOD, "nats": [1]},
        {**_GOOD, "nats": 7},
        {"iss": "AACCOUNT"},
        {**_GOOD, "sub": 5},
        {"sub": "UUSER", "iss": 5},
        {**_GOOD, "nats": {"issuer_account": 5}},
        {"sub": "UUSER"},
        [1, 2],
        "just a string",
    ],
    ids=[
        "nats-str",
        "nats-list",
        "nats-number",
        "sub-missing",
        "sub-int",
        "iss-int",
        "issuer-account-int",
        "iss-missing",
        "claims-list",
        "claims-string",
    ],
)
def test_a_creds_file_with_bad_claims_has_no_identity(
    payload: object, tmp_path: Path
) -> None:
    path = _file(tmp_path / "x.creds", _block(_jwt(payload)))
    assert _id(path) == NO_IDENTITY


@pytest.mark.parametrize(
    "jwt",
    ["hdr", "a.@@@@.c", f"a.{_b64(b'not json')}.c", "a..c", ""],
    ids=["header-only", "not-base64", "not-json", "empty-payload", "empty"],
)
def test_a_creds_file_with_a_bad_jwt_has_no_identity(jwt: str, tmp_path: Path) -> None:
    assert _id(_file(tmp_path / "x.creds", _block(jwt))) == NO_IDENTITY


def test_a_normal_creds_file_has_an_identity(tmp_path: Path) -> None:
    assert _id(_file(tmp_path / "x.creds", _block(_jwt(_GOOD)))).startswith(
        RELAY_PREFIX
    )


_A: Final = {"sub": "UUSER-A", "iss": "AACCOUNT-A"}
_B: Final = {"sub": "UUSER-B", "iss": "AACCOUNT-B"}


def _nats_py_choice(path: str) -> str:
    """Return the JWT nats-py's own reader picks from the creds file at *path*."""
    read = cast(
        "Callable[[str], bytearray]", attrgetter("_read_creds_user_jwt")(NatsClient())
    )
    return bytes(read(path)).decode()


@pytest.mark.parametrize(
    "text",
    [
        f"# BEGIN NATS USER JWT (comment)\n{_jwt(_A)}\n{_block(_jwt(_B))}",
        f"{_block(_jwt(_B))}# BEGIN NATS USER JWT (comment)\n{_jwt(_A)}\n",
        f"{_block(_jwt(_A))}{_block(_jwt(_B))}",
    ],
    ids=["comment-then-block", "block-then-comment", "two-blocks"],
)
def test_a_creds_file_with_two_jwt_blocks_is_refused(text: str, tmp_path: Path) -> None:
    assert _id(_file(tmp_path / "x.creds", text)) == NO_IDENTITY


def test_biff_reads_the_jwt_nats_py_signs_in_with(tmp_path: Path) -> None:
    path = _file(tmp_path / "x.creds", _block(_jwt(_A)) + "\n# seed follows\n")
    chosen = RelayIdentity.user_jwt((tmp_path / "x.creds").read_bytes())
    assert (chosen, _id(path).startswith(RELAY_PREFIX)) == (
        _nats_py_choice(path),
        True,
    )


def test_where_nats_py_would_sign_in_as_the_comments_jwt_biff_refuses(
    tmp_path: Path,
) -> None:
    text = f"# BEGIN NATS USER JWT (comment)\n{_jwt(_A)}\n{_block(_jwt(_B))}"
    path = _file(tmp_path / "x.creds", text)
    assert (_nats_py_choice(path) == _jwt(_A), _id(path)) == (True, NO_IDENTITY)


def _demo_path() -> Path:
    return (
        Path(__file__).parents[2]
        / "packages"
        / "punt-biff-wire"
        / "src"
        / "biff"
        / "wire"
        / "data"
        / "demo.creds"
    )


def test_the_shipped_demo_creds_have_a_keyed_identity_and_nats_pys_jwt() -> None:
    demo = _demo_path()
    chosen = RelayIdentity.user_jwt(demo.read_bytes())
    assert (chosen, _id(str(demo)).startswith(RELAY_PREFIX)) == (
        _nats_py_choice(str(demo)),
        True,
    )


def test_a_spill_against_the_demo_relay_keeps_its_identity_across_a_restart(
    tmp_path: Path,
) -> None:
    config = BiffConfig(
        user="kai",
        repo_name="r",
        relay_url="tls://connect.ngs.global",
        relay_auth=RelayAuth(user_credentials=str(_demo_path())),
    )
    before = RelayIdentity(SeedKey(tmp_path / "relay-seed.key").load()).of(config)
    after = RelayIdentity(SeedKey(tmp_path / "relay-seed.key").load()).of(
        config
    )  # restart
    assert (before == after, before.startswith(RELAY_PREFIX)) == (True, True)


@pytest.mark.parametrize(
    "claims_jwt",
    [
        "e-_.eyJzdWIiOiJVLV8iLCJpc3MiOiJBLV8ifQ.s-_-",  # '-' and '_' in all three
        "ey-J.eyJzdWIiOiJVU0VSIiwiaXNzIjoiQUNDIn0.sig_with-dash",
    ],
)
def test_base64url_dashes_and_underscores_are_part_of_a_jwt(
    claims_jwt: str, tmp_path: Path
) -> None:
    path = _file(tmp_path / "x.creds", _block(claims_jwt))
    assert RelayIdentity.user_jwt(Path(path).read_bytes()) == _nats_py_choice(path)


def test_a_jwt_line_cut_by_the_read_cap_has_no_identity(tmp_path: Path) -> None:
    long_line = "a" * 20_000
    path = _file(tmp_path / "x.creds", _block(long_line))
    assert (RelayIdentity.user_jwt(RelayIdentity.head(path)), _id(path)) == (
        None,
        NO_IDENTITY,
    )
