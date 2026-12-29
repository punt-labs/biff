"""The ``biff`` command runs as a client of biffd, holding no relay of its own."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.claude_code.hook import handle_pre_tool_use
from biff.cli.daemon import DaemonCommand
from biff.client.errors import DaemonUnreachableError
from biff.client.markers import PlanGate
from biff.client.nudge import DaemonNudge
from biff.daemon.operations import methods as methods_module
from biff.daemon.operations.methods import Methods
from biff.daemon.operations.read_method import Outcome
from biff.wire._stdlib import biff_data_dir
from biff.wire.command_result import CommandResult
from biff.wire.run_dir import RunDir
from biff.wire.session_store import CliSessionStore
from biff.wire.supervision.health import HealthProbes
from biff.wire.unreadable_reply import UnreadableReplyError
from tests._unused import unused

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pydantic import JsonValue
    from typer.testing import Result

    from biff.client.start_outcome import StartOutcome
    from biff.daemon.operations.attachment import Attachment
    from tests.test_daemon.conftest import Harness


def _command(
    harness: Harness,
    ref: str | None = None,
    nudge: Callable[[], int] | None = None,
) -> DaemonCommand:
    return DaemonCommand(
        user_override="kai",
        session_ref=ref,
        run_dir=harness.run_dir,
        nudge=nudge or (lambda: harness.daemon.port),
    )


async def _text(command: DaemonCommand, method: str, **params: JsonValue) -> str:
    """Run *method*, show the result, confirm it, and return the text shown."""
    answer = await command.call(method, **params)
    shown: list[str] = []
    await answer.deliver(lambda result: shown.append(result.text))
    return shown[0]


@pytest.mark.usefixtures("repo")
async def test_a_command_prints_the_text_biffd_rendered(harness: Harness) -> None:
    answer = await _command(harness).call("who")
    assert (answer.result.error, "kai" in answer.result.text) == (False, True)
    await answer.abandon()


@pytest.mark.usefixtures("repo")
async def test_passive_status_distinguishes_replacement_mail(
    harness: Harness, repo: Path
) -> None:
    async def snapshot() -> tuple[int, int]:
        answer = await _command(harness).call("status", passive=True)
        await answer.deliver(lambda _result: None)
        data = cast("dict[str, int]", answer.result.json_data)
        return data["unread"], data["arrival_mark"]

    await _leave_mail(harness, repo)
    before, first = await snapshot()
    await _text(_command(harness), "read")
    await _leave_mail(harness, repo)
    after, second = await snapshot()
    assert before == after == 1
    assert second > first


@pytest.mark.usefixtures("repo")
async def test_passive_cli_polls_preserve_mail_routing(harness: Harness) -> None:
    async def clock(*, passive: bool) -> str:
        cmd = _command(harness)
        answer = (
            await cmd.call("who", passive=True) if passive else await cmd.call("who")
        )
        await answer.deliver(lambda _result: None)
        rows = cast("list[dict[str, str]]", answer.result.json_data)
        return rows[0]["last_tool_at"]

    before = await clock(passive=False)
    await _text(_command(harness), "status", passive=True)
    assert await clock(passive=True) == before
    assert await clock(passive=False) > before


@pytest.mark.usefixtures("repo")
async def test_consecutive_commands_share_one_session(harness: Harness) -> None:
    assert await _text(_command(harness), "status") == await _text(
        _command(harness), "status"
    )


@pytest.mark.usefixtures("repo")
async def test_a_new_session_records_the_tty_name_biffd_claimed(
    harness: Harness,
) -> None:
    await _text(_command(harness), "who")
    (record,) = CliSessionStore.default().list()
    assert record.tty != "pending"


@pytest.mark.usefixtures("repo")
async def test_a_command_that_never_reaches_biffd_leaves_no_session_behind(
    harness: Harness,
) -> None:
    def down() -> int:
        raise DaemonUnreachableError("biffd is not answering")

    with pytest.raises(DaemonUnreachableError):
        await _command(harness, nudge=down).call("who")
    assert CliSessionStore.default().list() == ()
    await _text(_command(harness), "who")  # biffd is up now
    (record,) = CliSessionStore.default().list()
    assert record.tty == "tty1"


async def test_plan_syncs_the_marker_in_the_calling_repository(
    harness: Harness, repo: Path
) -> None:
    answer = await _command(harness).plan("ship biffd")
    await answer.deliver(lambda _result: None)
    (record,) = CliSessionStore.default().list()
    assert PlanGate.has(str(repo), record.session_id)


@pytest.mark.usefixtures("repo")
async def test_a_bare_issue_id_reaches_biffd_as_written_and_bd_never_runs(
    harness: Harness, bd_sentinel: Path
) -> None:
    shown: list[str] = []
    answer = await _command(harness).plan("biff-ka4")
    await answer.deliver(lambda result: shown.append(result.text))

    assert (shown, bd_sentinel.exists()) == (["Plan:\n   biff-ka4"], False)


@pytest.mark.usefixtures("repo")
async def test_a_plan_whose_marker_cannot_be_written_fails_the_command_clearly(
    harness: Harness,
) -> None:
    plans = biff_data_dir() / "plans"
    plans.parent.mkdir(parents=True, exist_ok=True)
    plans.write_text("a file where the plans directory belongs")

    with pytest.raises(DaemonCommand.FAILURES) as excinfo:
        await _command(harness).plan("ship biffd")

    assert isinstance(excinfo.value, OSError)
    assert "edit gate will deny" in str(excinfo.value)


@pytest.fixture
def gated(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], bool]:
    """Run as a harness session the edit gate enforces; report whether it allows.

    With no biff session active the gate allows every edit, so an active one
    is faked here, as in ``test_plan_gate_scoping``.
    """
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-sess")
    active = repo.parent / "active"
    active.mkdir()
    (active / "someone").write_text("someone:tty\nrepo\n")
    monkeypatch.setattr("biff.wire._stdlib.active_dir", lambda: active)
    payload: dict[str, object] = {"session_id": "claude-sess", "cwd": str(repo)}
    return lambda: handle_pre_tool_use(payload) is None


async def _plan(harness: Harness, message: str) -> None:
    answer = await _command(harness).plan(message)
    await answer.deliver(lambda _result: None)


async def test_the_edit_gate_passes_after_a_cli_plan_under_a_harness_session(
    harness: Harness, gated: Callable[[], bool]
) -> None:
    before = gated()
    await _plan(harness, "ship biffd")
    assert (before, gated()) == (False, True)


async def test_the_edit_gate_denies_again_after_a_cli_plan_is_cleared(
    harness: Harness, gated: Callable[[], bool]
) -> None:
    await _plan(harness, "ship biffd")
    await _plan(harness, "")
    assert gated() is False


@pytest.mark.usefixtures("repo")
async def test_tty_renames_the_stored_record(harness: Harness) -> None:
    answer = await _command(harness).tty("review")
    await answer.deliver(lambda _result: None)
    (record,) = CliSessionStore.default().list()
    assert (answer.result.error, record.tty) == (False, "review")


@pytest.mark.usefixtures("repo")
async def test_a_refused_tty_name_leaves_the_record_alone(harness: Harness) -> None:
    answer = await _command(harness).tty("not a valid name!")
    await answer.deliver(lambda _result: None)
    (record,) = CliSessionStore.default().list()
    assert (answer.result.error, record.tty) == (True, "tty1")


@pytest.mark.usefixtures("repo")
async def test_a_tty_rename_the_record_refuses_is_undone_in_the_relay(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _text(_command(harness), "who")  # the session exists, named tty1

    def refuse(_self: CliSessionStore, _session_id: str, _tty: str) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(CliSessionStore, "rename", refuse)
        with pytest.raises(OSError, match="disk full"):
            await _command(harness).tty("review")
    status = await _text(_command(harness), "status")
    assert "session: tty1" in status  # the relay name is back
    (record,) = CliSessionStore.default().list()
    assert record.tty == "tty1"


@pytest.mark.usefixtures("repo")
async def test_an_unknown_session_name_is_refused(harness: Harness) -> None:
    with pytest.raises(ValueError, match="unknown session"):
        await _command(harness, ref="nosuch").call("who")


@pytest.mark.usefixtures("repo")
async def test_a_later_command_sees_what_an_earlier_one_set(harness: Harness) -> None:
    await _text(_command(harness), "plan", message="held")
    answer = await _command(harness).call("who")
    rows = cast("list[dict[str, str]]", answer.result.json_data)
    await answer.abandon()
    assert {row["user"]: row["plan"] for row in rows}["kai"] == "held"


def _reshape_replies(
    monkeypatch: pytest.MonkeyPatch, reshape: Callable[[dict[str, JsonValue]], None]
) -> None:
    real = Methods.call

    async def reshaped(
        self: Methods, attachment: Attachment, method: str, raw: dict[str, JsonValue]
    ) -> Outcome:
        out = await real(self, attachment, method, raw)
        result = dict(cast("dict[str, JsonValue]", out.result))
        reshape(result)
        return Outcome(result, out.acknowledge)

    monkeypatch.setattr(methods_module.Methods, "call", reshaped)


async def _leave_mail(harness: Harness, repo: Path) -> None:
    """Make the CLI's session exist and give it one unread message."""
    await _text(_command(harness), "who")
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("write", to="kai", message="precious")


async def test_a_reply_from_an_older_biffd_is_refused_before_mail_is_confirmed(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _leave_mail(harness, repo)
    with monkeypatch.context() as patch:

        def drop_text(result: dict[str, JsonValue]) -> None:
            del result["text"]

        _reshape_replies(patch, drop_text)
        with pytest.raises(UnreadableReplyError, match="biff daemon restart"):
            await _command(harness).call("read")
    assert "precious" in await _text(_command(harness), "read")


async def test_a_reply_with_a_field_biffd_never_sends_is_refused(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reply this biff does not know is refused, and the mail stays unread."""
    await _leave_mail(harness, repo)
    with monkeypatch.context() as patch:

        def add_field(result: dict[str, JsonValue]) -> None:
            result["future"] = 1

        _reshape_replies(patch, add_field)
        with pytest.raises(UnreadableReplyError, match="biff daemon restart"):
            await _command(harness).call("read")
    assert "precious" in await _text(_command(harness), "read")


async def test_mail_stays_unread_when_the_result_cannot_be_shown(
    harness: Harness, repo: Path
) -> None:
    await _leave_mail(harness, repo)
    answer = await _command(harness).call("read")

    def closed_pipe(_result: CommandResult) -> None:
        raise BrokenPipeError

    with pytest.raises(BrokenPipeError):
        await answer.deliver(closed_pipe)
    assert "precious" in await _text(_command(harness), "read")


async def test_mail_is_read_once_it_has_been_shown(
    harness: Harness, repo: Path
) -> None:
    await _leave_mail(harness, repo)
    assert "precious" in await _text(_command(harness), "read")
    assert await _text(_command(harness), "read") == "No new messages."


async def test_a_backlog_says_how_much_mail_is_left(
    harness: Harness, repo: Path
) -> None:
    await _text(_command(harness), "who")
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    for n in range(300):
        await eric.request("write", to="kai", message=f"letter {n:03d} " + "x" * 100)
    answer = await _command(harness).call("read")
    result = answer.result
    await answer.abandon()
    assert "more unread; run biff read again" in result.text
    payload = cast("dict[str, JsonValue]", result.json_data)
    assert cast("int", payload["more"]) > 0


class _Probe:
    """biffd answers once the starter has run, if the starter launched it."""

    def __init__(self, starter: _Starter, port: int | None) -> None:
        self._starter = starter
        self._port = port

    def live_port(self, timeout: float) -> int | None:
        unused(timeout)
        return self._port if self._starter.starts else None


class _Starter:
    """A fake service backend that records starts and reports one outcome."""

    def __init__(self, outcome: StartOutcome) -> None:
        self._outcome: StartOutcome = outcome
        self.starts: list[str] = []

    def start(self) -> StartOutcome:
        self.starts.append("start")
        return self._outcome

    def exit_note(self) -> str:
        return ""  # the fake process never exits


def _nudge(outcome: StartOutcome, *, port: int | None) -> tuple[DaemonNudge, _Starter]:
    """A nudge over a fake backend: *port* answers once the starter has run."""
    starter = _Starter(outcome)
    nudge = DaemonNudge(_Probe(starter, port), starter, patience=0.05, interval=0.01)
    return nudge, starter


@pytest.mark.usefixtures("repo")
async def test_a_command_with_biffd_down_starts_it_first(harness: Harness) -> None:
    nudge, starter = _nudge("launched", port=harness.daemon.port)
    text = await _text(_command(harness, nudge=nudge.ensure_running), "who")
    assert (starter.starts, "kai" in text) == (["start"], True)


def _run_cli(
    nudge: DaemonNudge, run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Result:
    command = DaemonCommand(
        user_override="kai",
        session_ref=None,
        run_dir=RunDir(run_dir),
        nudge=nudge.ensure_running,
    )

    def this_command(
        _cls: type[DaemonCommand],
        _user: str | None,
        _session: str | None,
        repo: Path | None = None,
    ) -> DaemonCommand:
        unused(repo)
        return command

    monkeypatch.setattr(DaemonCommand, "for_this_process", classmethod(this_command))
    return CliRunner().invoke(app, ["who"])


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ("not_installed", "biffd is not installed. Run: biff install"),
        (
            "launched",
            (
                "biffd is installed but did not start within 5 seconds. "
                "Run: biff daemon status, then biff doctor"
            ),
        ),
    ],
)
@pytest.mark.usefixtures("repo")
def test_when_biffd_cannot_be_started_the_command_exits_1_with_the_design_message(
    outcome: StartOutcome,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nudge, _ = _nudge(outcome, port=None)
    result = _run_cli(nudge, tmp_path / "run", monkeypatch)
    assert (result.exit_code, message in result.output) == (1, True)


@pytest.mark.usefixtures("repo")
async def test_a_stale_recorded_port_does_not_hide_a_healthy_daemon(
    harness: Harness,
) -> None:
    """A crash on a custom port leaves serve.port stale; the daemon on the other
    port answers the nudge's probe, and the command must connect to that port."""
    starter = _Starter("launched")
    stale = 1  # nothing listens here
    harness.run_dir.write_port(stale)
    nudge = DaemonNudge(HealthProbes(stale, harness.daemon.port), starter)
    text = await _text(_command(harness, nudge=nudge.ensure_running), "who")
    assert ("kai" in text, starter.starts) == (True, [])
