"""The root Biff Typer app and its session management group."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Protocol, Self, final

import typer

from biff.claude_code._hook_cli import HookAwareCli
from biff.daemon.app.app import DaemonApps

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.cli.daemon import Answer, DaemonCommand


__all__ = ["SessionCli", "build_app"]


def build_app() -> typer.Typer:
    """Return the root app with the daemon group."""
    app = HookAwareCli.create_app()
    app.add_typer(DaemonApps.group(), name="daemon")
    return app


class _Run(Protocol):
    def __call__(
        self,
        ctx: typer.Context,
        call: Callable[[DaemonCommand], Awaitable[Answer]],
        *,
        user: str | None = None,
        repo: Path | None = None,
    ) -> None: ...


@final
class SessionCli:
    """Bind session commands to the same invocation runner as the root CLI."""

    __slots__ = ("_run",)

    _run: _Run

    def __new__(cls, run: _Run) -> Self:
        """Use the supplied CLI runner for every session operation."""
        self = super().__new__(cls)
        self._run = run
        return self

    def typer_app(self) -> typer.Typer:
        """Return the session command group."""
        group = typer.Typer(help="Create, list, select and end named CLI sessions.")
        group.command("new")(self.new)
        group.command("allocate")(self.allocate)
        group.command("ls")(self.ls)
        group.command("use")(self.use)
        group.command("end")(self.end)
        group.command("talk")(self.talk)
        group.command("talk-read")(self.talk_read)
        group.command("talk-end")(self.talk_end)
        return group

    def talk(
        self,
        ctx: typer.Context,
        to: str,
        message: Annotated[str, typer.Argument(help="Opening or next line.")] = "",
        *,
        line: Annotated[
            bool, typer.Option("--line", help="Only send to an existing conversation.")
        ] = False,
    ) -> None:
        """Invite, accept or send once without starting an interactive terminal."""
        self._run(ctx, lambda d: d.call("talk", to=to, message=message, line=line))

    def talk_read(self, ctx: typer.Context) -> None:
        """Read pending talk invitations and lines for this session."""
        self._run(ctx, lambda d: d.call("talk_read", hold=True))

    def talk_end(self, ctx: typer.Context) -> None:
        """End this session's talk or withdraw its invitation."""
        self._run(ctx, lambda d: d.call("talk_end"))

    def allocate(
        self,
        ctx: typer.Context,
        *,
        key: Annotated[str, typer.Option("--key", help="32 lowercase hex digits.")],
    ) -> None:
        """Create or recover a registered agent session without selecting it."""
        self._run(ctx, lambda d: d.allocate(key))

    def new(
        self,
        ctx: typer.Context,
        *,
        tty: Annotated[
            str | None,
            typer.Option("--tty", help="Exact session name; errors if taken."),
        ] = None,
        repo: Annotated[
            Path | None,
            typer.Option("--repo", help="Repo for the session (default: current)."),
        ] = None,
        as_user: Annotated[
            str | None,
            typer.Option("--as", help="Identity for this session only."),
        ] = None,
        no_default: Annotated[
            bool,
            typer.Option("--no-default", help="Leave the CLI default alone."),
        ] = False,
    ) -> None:
        """Create a session and select it unless --no-default is given."""
        self._run(
            ctx,
            lambda d: d.session_new(tty or "", make_default=not no_default),
            user=as_user,
            repo=repo,
        )

    def ls(
        self,
        ctx: typer.Context,
        *,
        here: Annotated[
            bool, typer.Option("--here", help="Only this repository's sessions.")
        ] = False,
        all_flag: Annotated[
            bool,
            typer.Option("--all", help="Include ended sessions still retained."),
        ] = False,
    ) -> None:
        """List this host's sessions."""
        self._run(ctx, lambda d: d.session_ls(include_ended=all_flag, here=here))

    def use(
        self,
        ctx: typer.Context,
        name: Annotated[str, typer.Argument(help="Session name or id")],
    ) -> None:
        """Make a session this repo's default without attaching to it."""
        self._run(ctx, lambda d: d.session_use(name))

    def end(
        self,
        ctx: typer.Context,
        name: Annotated[str, typer.Argument(help="Session name or id")],
    ) -> None:
        """End a session; its unread mail moves to your user mailbox."""
        self._run(ctx, lambda d: d.session_end(name))
