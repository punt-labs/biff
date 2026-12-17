"""The names a NATS relay gives its subjects, keys and consumers."""

from __future__ import annotations

import pytest

from biff.daemon.stores.nats_naming import NatsNaming
from biff.nats_relay import NatsRelay


def _relay() -> NatsRelay:
    return NatsRelay(repo_name="acme__app", stream_prefix="test")


def test_a_tty_subject_is_repo_user_and_tty() -> None:
    assert _relay()._subject_for_key("kai:ab12") == "test.acme__app.inbox.kai.ab12"


def test_a_cross_repo_subject_replaces_the_repo() -> None:
    subject = _relay()._subject_for_key("kai:ab12", target_repo="other")
    assert subject == "test.other.inbox.kai.ab12"


def test_a_broadcast_subject_has_one_token_fewer_than_a_tty_subject() -> None:
    assert _relay()._user_subject("kai") == "test.acme__app.inbox.kai"


def test_a_session_row_key_is_repo_user_tty() -> None:
    assert _relay()._kv_key("kai:ab12") == "acme__app.kai.ab12"


def test_the_wall_key_is_the_repo_and_wall() -> None:
    assert NatsRelay.wall_kv_key("acme__app") == "acme__app.wall"


def test_a_talk_subject_names_the_identity_alone() -> None:
    assert _relay().talk_notify_subject("kai:ab12") == "test.talk.notify.kai:ab12"


def test_a_channel_check_subject_names_the_identity_alone() -> None:
    subject = _relay().channel_check_subject("kai:ab12")
    assert subject == "test.channel.check.kai:ab12"


def test_an_inbox_poke_subject_never_matches_the_inbox_stream_filter() -> None:
    subject = _relay().inbox_notify_subject("acme__app", "kai")
    assert subject == "test.acme__app.notify.kai"
    assert subject.split(".")[2] != "inbox"


def test_a_wall_poke_subject_is_user_independent() -> None:
    assert _relay().wall_notify_subject("acme__app") == "test.acme__app.wallnotify"


def test_a_tty_durable_name_flattens_the_session_key() -> None:
    assert _relay()._durable_name("kai:ab12") == "acme__app-inbox-kai-ab12"


def test_a_user_durable_name_cannot_collide_with_a_tty_one() -> None:
    assert _relay()._user_durable_name("kai") == "acme__app-userinbox-kai"


@pytest.mark.parametrize("value", ["", "a.b", "a*", "a>", "a b", "a:b"])
def test_a_subject_metacharacter_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="Invalid username"):
        NatsNaming._validate_user(value)


def test_a_repo_with_a_dot_is_refused_before_it_names_a_poke() -> None:
    with pytest.raises(ValueError, match="Invalid repo name"):
        _relay().wall_notify_subject("a.b")
