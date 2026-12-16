"""``biff session new|ls|use|end`` against a real filesystem relay."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from biff.daemon.operations.session_host import SessionHost
from biff.daemon.operations.session_verbs import SessionVerbs
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig, Message
from biff.wire.session_id import CLI_ROLE
from biff.wire.session_pointer import CurrentPointer
from biff.wire.session_record import CliSessionEndedError
from biff.wire.session_routing import SessionRouting
from biff.wire.session_select import SessionSelectionError, SessionSelector
from biff.wire.session_store import CliSessionStore


@pytest.fixture()
def host(tmp_path: Path) -> SessionHost:
    root = tmp_path / "repo"
    root.mkdir()
    return SessionHost(
        relay=LocalRelay(tmp_path / "relay"),
        config=BiffConfig(user="kai", repo_name="biff"),
        selector=SessionSelector(
            store=CliSessionStore(tmp_path / "sessions"),
            pointer=CurrentPointer(tmp_path / "current"),
            user="kai",
            repo="biff",
            repo_root=root,
            hostname="h1",
        ),
        hostname="h1",
        pwd=str(root),
    )


class TestNew:
    async def test_prints_the_name(self, host: SessionHost) -> None:
        result = await SessionVerbs(host).new("main")
        assert not result.error
        assert result.text == "main"

    async def test_auto_name(self, host: SessionHost) -> None:
        assert (await SessionVerbs(host).new(None)).text == "tty1"

    async def test_a_name_shaped_like_a_session_id_is_refused(
        self, host: SessionHost
    ) -> None:
        with pytest.raises(ValueError, match="looks like a session id"):
            await SessionVerbs(host).new("cli-0123456789abcdef")
        assert host.selector.store.list() == ()

    async def test_taken_name_is_an_error_with_no_fallback(
        self, host: SessionHost
    ) -> None:
        await SessionVerbs(host).new("main")
        with pytest.raises(ValueError, match="already in use"):
            await SessionVerbs(host).new("main")
        assert len(host.selector.store.list()) == 1

    async def test_leaves_the_pointer_to_the_caller(self, host: SessionHost) -> None:
        await SessionVerbs(host).new("main")
        assert host.selector.pointed() is None


class TestLs:
    async def test_empty(self, host: SessionHost) -> None:
        result = await SessionVerbs(host).ls(include_ended=False)
        assert result.text == "No sessions."
        assert result.json_data == []

    async def test_lists_name_user_repo_state_and_id(self, host: SessionHost) -> None:
        record = await host.create("main")
        result = await SessionVerbs(host).ls(include_ended=False)
        assert "main" in result.text
        assert record.session_id in result.text
        assert result.json_data == [
            {
                "name": "main",
                "user": "kai",
                "repo": "biff",
                "state": "live",
                "last_attached": record.last_attached_at.isoformat(timespec="seconds"),
                "id": record.session_id,
            }
        ]

    async def test_ended_hidden_unless_all(self, host: SessionHost) -> None:
        await SessionVerbs(host).new("main")
        await SessionVerbs(host).end("main")
        hidden = await SessionVerbs(host).ls(include_ended=False)
        shown = await SessionVerbs(host).ls(include_ended=True)
        assert hidden.json_data == []
        assert "ended" in shown.text
        assert shown.json_data != []


class TestUse:
    async def test_names_the_session_and_leaves_the_pointer(
        self, host: SessionHost
    ) -> None:
        a = await host.create("alpha")
        result = await SessionVerbs(host).use("alpha")
        assert result.text == "alpha"
        assert result.json_data == SessionVerbs._row(a)
        assert host.selector.pointed() is None
        assert host.selector.store.read(a.session_id).state == "live"

    async def test_does_not_revive_a_dormant_session(self, host: SessionHost) -> None:
        a = await host.create("alpha")
        host.selector.store.lapse(a.session_id)
        await SessionVerbs(host).use("alpha")
        assert host.selector.store.read(a.session_id).state == "dormant"

    async def test_unknown_is_an_error(self, host: SessionHost) -> None:
        with pytest.raises(SessionSelectionError, match="unknown session: nope"):
            await SessionVerbs(host).use("nope")

    async def test_ended_is_the_named_error(self, host: SessionHost) -> None:
        await SessionVerbs(host).new("alpha")
        await SessionVerbs(host).end("alpha")
        with pytest.raises(CliSessionEndedError, match="session new --tty alpha"):
            await SessionVerbs(host).use("alpha")


class TestEnd:
    async def test_drains_unread_mail_then_ends(self, host: SessionHost) -> None:
        record = await host.create("alpha")
        key = SessionRouting(record.session_id, role=CLI_ROLE).session_key("kai")
        await host.relay.deliver(
            Message(from_user="eric", from_tty="tty2", to_user=key, body="hello")
        )

        result = await SessionVerbs(host).end("alpha")

        assert result.text == "ended alpha"
        assert host.selector.store.read(record.session_id).state == "ended"
        mailbox = await host.relay.fetch_user_inbox("kai")
        assert [m.body for m in mailbox] == ["hello"]

    async def test_by_id(self, host: SessionHost) -> None:
        record = await host.create("alpha")
        await SessionVerbs(host).end(record.session_id)
        assert host.selector.store.read(record.session_id).state == "ended"

    async def test_already_ended_is_an_error(self, host: SessionHost) -> None:
        await SessionVerbs(host).new("alpha")
        await SessionVerbs(host).end("alpha")
        with pytest.raises(CliSessionEndedError):
            await SessionVerbs(host).end("alpha")

    async def test_unknown_is_an_error(self, host: SessionHost) -> None:
        with pytest.raises(SessionSelectionError, match="unknown session"):
            await SessionVerbs(host).end("ghost")


class TestForeignRepo:
    async def test_end_refuses_a_session_of_another_repo(
        self, host: SessionHost, tmp_path: Path
    ) -> None:

        other_sel = dataclasses.replace(
            host.selector, repo="other", repo_root=tmp_path / "other"
        )
        other = dataclasses.replace(host, selector=other_sel)
        record = await host.create("alpha")
        key = SessionRouting(record.session_id, role=CLI_ROLE).session_key("kai")
        await host.relay.deliver(Message(from_user="eric", to_user=key, body="keep me"))

        with pytest.raises(SessionSelectionError, match="belongs to repo biff"):
            await SessionVerbs(other).end("alpha")

        assert host.selector.store.read(record.session_id).state == "live"
        assert await host.relay.get_session(key) is not None
        assert [m.body for m in await host.relay.fetch(key)] == ["keep me"]
