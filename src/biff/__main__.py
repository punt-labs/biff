"""Biff CLI entry point.

Two modes, one session lifecycle::

    biff              # Interactive REPL (like python3)
    biff who          # Inline command (like python3 -c "...")

Product commands (``biff who``, ``biff finger``, ``biff write``,
``biff read``, ``biff plan``, ``biff last``, ``biff wall``, ``biff mesg``,
``biff tty``, ``biff status``, ``biff talk``), admin commands
(``biff enable``, ``biff disable``, ``biff install``,
``biff doctor``, ``biff uninstall``), and status line management.

Every product command is also available as an MCP tool — the CLI is the
complete product, MCP tools are projections of CLI functionality.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import warnings
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated

import typer

from biff.cli.admin import AdminCommands
from biff.cli.app import build_app
from biff.cli.daemon import Answer, DaemonCommand, Delivery, ResultPrinter
from biff.cli.global_options import GlobalOptions
from biff.cli.install import MachineScope
from biff.cli.key import KeyCli
from biff.cli.repl import ReplSession
from biff.cli.runtime import CliInvocation
from biff.cli.talk import TalkConversation
from biff.cli.watch import WatchCommand
from biff.client.environment import ClientEnvironment
from biff.commands.safe_lines import SafeLines
from biff.daemon.app.cli_direct_wall import DirectWall
from biff.wire.marker_paths import Scope

logger = logging.getLogger(__name__)


def _print_json(data: object) -> None:
    """Print JSON to stdout."""
    typer.echo(json.dumps(data, indent=2, default=str))


# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------


class _EofReceivedFilter(logging.Filter):
    """Drop asyncio's 'eof_received' warning from NATS SSL disconnect."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.msg if isinstance(record.msg, str) else record.getMessage()
        return "eof_received" not in msg


# One shared instance: ``Logger.addFilter`` skips a filter it already holds.
_EOF_FILTER = _EofReceivedFilter()


def _suppress_nats_noise() -> None:
    """Suppress upstream deprecation and known disconnect warnings."""
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="nats")
    logging.getLogger("asyncio").addFilter(_EOF_FILTER)


app = build_app()
session_app = typer.Typer(help="Create, list, select and end named CLI sessions.")
app.add_typer(session_app, name="session")


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context, **values: object) -> None:
    """Biff: team communication for software engineers."""
    options = GlobalOptions.from_values(values)
    options.store(ctx)

    # Install must validate selection before logging or telemetry creates files.
    if ctx.invoked_subcommand not in ("install", "uninstall"):
        CliInvocation(options.verbose, options.no_telemetry).configure(ctx)
    _suppress_nats_noise()

    if ctx.invoked_subcommand is None:
        CliInvocation.validate_repl_output(
            json_output=options.json_output, quiet_output=options.quiet
        )
        asyncio.run(_repl(options))


# Typer reads the root flags from this signature, not from ``main``'s own.
main.__dict__["__signature__"] = GlobalOptions.signature(
    AdminCommands.print_version_and_exit
)


# ---------------------------------------------------------------------------
# REPL and talk — clients of biffd
# ---------------------------------------------------------------------------


async def _repl(options: GlobalOptions) -> None:
    """Run the interactive prompt as a client of biffd."""
    try:
        command = DaemonCommand.for_this_process(options.user, options.session)
        await ReplSession.interactive(command)
    except KeyboardInterrupt:
        typer.echo()
    except DaemonCommand.FAILURES as exc:
        SafeLines.failed(exc)
        raise typer.Exit(code=1) from None


# Product commands: each asks biffd to run the command by name; ``_run()``
# prints the text or JSON and sets the exit code.


def _run(
    ctx: typer.Context,
    call: Callable[[DaemonCommand], Awaitable[Answer]],
    *,
    user: str | None = None,
    repo: Path | None = None,
) -> None:
    """Run one command as a client of biffd; print its text or JSON.

    It runs as *user* and in *repo* when given, else as the invocation's own.
    """

    def make(invocation_user: str | None, session: str | None) -> DaemonCommand:
        return DaemonCommand.for_this_process(user or invocation_user, session, repo)

    _drive(ctx, call, make)


def _drive[C](
    ctx: typer.Context,
    call: Callable[[C], Awaitable[Delivery]],
    make: Callable[[str | None, str | None], C],
) -> None:
    """Build the command with *make*, run *call* on it, and print the result."""
    options = GlobalOptions.from_context(ctx)

    async def _inner() -> None:
        try:
            answer = await call(make(options.user, options.session))
            await answer.deliver(
                ResultPrinter(json_output=options.json_output, quiet=options.quiet)
            )
        except DaemonCommand.FAILURES as exc:
            if options.json_output:
                _print_json({"error": str(exc)})
            else:
                SafeLines.failed(exc)
            raise typer.Exit(code=1) from None
        if answer.result.error:
            raise typer.Exit(code=1)

    asyncio.run(_inner())


@app.command()
def who(ctx: typer.Context) -> None:
    """List active team members and what they're working on."""
    _run(ctx, lambda d: d.call("who"))


@app.command()
def finger(
    ctx: typer.Context,
    user: Annotated[str, typer.Argument(help="User to query, e.g. kai or kai:tty1")],
) -> None:
    """Check what a user is working on and their availability."""
    _run(ctx, lambda d: d.call("finger", user=user))


@app.command("write")
def write_cmd(
    ctx: typer.Context,
    to: Annotated[str, typer.Argument(help="Recipient, e.g. kai or kai:tty1")],
    message: Annotated[str, typer.Argument(help="Message to send (auto-splits)")],
) -> None:
    """Send a message to a teammate's inbox."""
    _run(ctx, lambda d: d.call("write", to=to, message=message))


@app.command("read")
def read_cmd(ctx: typer.Context) -> None:
    """Check inbox for new messages. Marks all as read."""
    _run(ctx, lambda d: d.call("read"))


@app.command()
def plan(
    ctx: typer.Context,
    message: Annotated[str, typer.Argument(help="What you're working on")] = "",
    *,
    clear: Annotated[bool, typer.Option("--clear", help="Clear plan")] = False,
) -> None:
    """Set what you're currently working on."""
    if clear:
        _run(ctx, lambda d: d.plan(""))
    elif not message:
        typer.echo("Usage: biff plan <message> | biff plan --clear", err=True)
        raise typer.Exit(code=1)
    else:
        _run(ctx, lambda d: d.plan(message))


@app.command("last")
def last_cmd(
    ctx: typer.Context,
    user: Annotated[str, typer.Argument(help="Filter by user (optional)")] = "",
    count: Annotated[int, typer.Option(help="Number of entries")] = 25,
) -> None:
    """Show session login/logout history."""
    _run(ctx, lambda d: d.call("last", user=user, count=count))


@app.command("wall")
def wall_cmd(
    ctx: typer.Context,
    message: Annotated[str, typer.Argument(help="Broadcast message")] = "",
    duration: Annotated[str, typer.Option(help="Duration (e.g. 30m, 2h, 1d)")] = "",
    *,
    clear: Annotated[bool, typer.Option("--clear", help="Remove active wall")] = False,
) -> None:
    """Post, read, or clear a team broadcast."""
    if ClientEnvironment.carries_relay_settings(os.environ):
        # A CI runner: no session, no inbox, no daemon, relay handed in explicitly.
        _drive(
            ctx,
            lambda d: d.wall(message, duration, clear=clear),
            DirectWall.for_this_process,
        )
    else:
        _run(
            ctx,
            lambda d: d.call("wall", message=message, duration=duration, clear=clear),
        )


@app.command()
def mesg(
    ctx: typer.Context,
    enabled: Annotated[
        str,
        typer.Argument(help="on/off (or y/n) to accept or block messages"),
    ],
) -> None:
    """Control message reception (on/off/y/n)."""
    _run(ctx, lambda d: d.call("mesg", value=enabled))


@app.command("tty")
def tty_cmd(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Session name (optional)")] = "",
) -> None:
    """Name the current CLI session."""
    _run(ctx, lambda d: d.tty(name))


@app.command()
def status(ctx: typer.Context) -> None:
    """Show connection state, session info, and pending messages."""
    _run(ctx, lambda d: d.call("status"))


@app.command()
def watch(ctx: typer.Context) -> None:
    """Print one JSON line per arrival summary (mail, wall) until interrupted."""
    options = GlobalOptions.from_context(ctx)
    raise typer.Exit(
        code=asyncio.run(WatchCommand.watch_this_process(options.user, options.session))
    )


app.add_typer(KeyCli.on_this_machine().typer_app(), name="key")


# ---------------------------------------------------------------------------
# Session verbs
# ---------------------------------------------------------------------------


@session_app.command("new")
def session_new(
    ctx: typer.Context,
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
) -> None:
    """Create a session and make it this repo's default."""
    _run(ctx, lambda d: d.session_new(tty or ""), user=as_user, repo=repo)


@session_app.command("ls")
def session_ls(
    ctx: typer.Context,
    *,
    all_flag: Annotated[
        bool,
        typer.Option("--all", help="Include ended sessions still retained."),
    ] = False,
) -> None:
    """List this host's sessions."""
    _run(ctx, lambda d: d.session_ls(include_ended=all_flag))


@session_app.command("use")
def session_use(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Session name or id")],
) -> None:
    """Make a session this repo's default without attaching to it."""
    _run(ctx, lambda d: d.session_use(name))


@session_app.command("end")
def session_end(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Session name or id")],
) -> None:
    """End a session; its unread mail moves to your user mailbox."""
    _run(ctx, lambda d: d.session_end(name))


# ---------------------------------------------------------------------------
# Admin commands
# ---------------------------------------------------------------------------


@app.command("version")
def version(ctx: typer.Context) -> None:
    """Print the biff version."""
    if GlobalOptions.from_context(ctx).json_output:
        _print_json(AdminCommands.version_payload())
        return
    typer.echo(AdminCommands.version_line())


@app.command("install-statusline")
def install_statusline() -> None:
    """Install biff into Claude Code's status bar."""
    AdminCommands.install_statusline()


@app.command("uninstall-statusline")
def uninstall_statusline() -> None:
    """Remove biff from Claude Code's status bar."""
    AdminCommands.uninstall_statusline()


@app.command()
def enable(
    start: Annotated[
        Path | None,
        typer.Option(help="Repo root (default: auto-detect)."),
    ] = None,
    scope: Annotated[
        Scope, typer.Option(help="Project or local checkout.")
    ] = Scope.LOCAL,
    *,
    refresh: Annotated[bool, typer.Option(help="Refresh the deposited guide.")] = False,
    clear_opt_out: Annotated[
        bool, typer.Option(help="Lift a project opt-out.")
    ] = False,
    replace_workflow: Annotated[
        bool, typer.Option(help="Replace an existing notify workflow.")
    ] = False,
) -> None:
    """Enable Biff for the project or just this checkout.

    Bare enable changes only ignored checkout files. Use --scope project
    to write shared settings and deploy CI and Git hooks.
    """
    AdminCommands.enable(
        start,
        scope,
        refresh=refresh,
        clear_opt_out=clear_opt_out,
        replace_workflow=replace_workflow,
    )


@app.command()
def disable(
    start: Annotated[
        Path | None,
        typer.Option(help="Repo root (default: auto-detect)."),
    ] = None,
    scope: Annotated[
        Scope, typer.Option(help="Project or local checkout.")
    ] = Scope.LOCAL,
    *,
    opt_out: Annotated[bool, typer.Option(help="Record a project opt-out.")] = False,
) -> None:
    """Disable Biff for the project or just this checkout.

    Bare disable affects only this checkout, leaving project settings,
    hooks, and CI workflow intact. Use --scope project to remove shared activation.
    """
    AdminCommands.disable(start, scope, opt_out=opt_out)


@app.command("proxy-profile")
def _proxy_profile(
    action: str,
    worktree: Annotated[Path | None, typer.Option(file_okay=False)] = None,
) -> None:
    """Install, check, rollback or remove a machine or worktree proxy profile."""
    if action == "check":
        MachineScope.profile(action, worktree)
        return
    try:
        with MachineScope.transaction():
            MachineScope.profile(action, worktree)
    except (OSError, RuntimeError) as exc:
        typer.echo(f"Biff proxy profile: {exc}", err=True)
        raise typer.Exit(code=1) from exc


_NonInteractive = Annotated[
    bool,
    typer.Option(
        "--non-interactive",
        help="Skip changes requiring consent and disable Git prompts.",
    ),
]
_Recover = Annotated[
    bool, typer.Option("--recover", help="Restore interrupted install files and exit.")
]
_DevinScope = Annotated[
    str, typer.Option(help="Devin scope: local or explicitly permitted cloud.")
]
_Plugins = Annotated[
    list[str] | None,
    typer.Option(help="Comma-separated claude,devin,pi,opencode or none."),
]
_Preview = Annotated[bool, typer.Option("--dry-run", help="Only show the plan.")]
_NoPlugin = Annotated[bool, typer.Option("--no-plugin", help="Legacy: --plugins none.")]


@app.command("install")
def install_cmd(
    *,
    devin_scope: _DevinScope = "local",
    plugins: _Plugins = None,
    dry_run: _Preview = False,
    recover: _Recover = False,
    no_plugin: _NoPlugin = False,
    **options: bool,
) -> None:
    """Install Biff for all detected hosts. Use --plugins to limit this run."""
    choices = (["none"] if no_plugin else []) + (plugins or [])
    if recover:
        _check_recovery(choices, dry_run=dry_run)
        AdminCommands.recover_install()
        return
    _install_selected(choices, devin_scope, dry_run=dry_run, **options)


def _install_selected(
    choices: list[str], devin_scope: str, *, dry_run: bool, non_interactive: bool
) -> None:
    previous = os.environ.get("GIT_TERMINAL_PROMPT")
    if non_interactive:
        os.environ["GIT_TERMINAL_PROMPT"] = "0"
    try:
        AdminCommands.install_plugin(
            _plugin_list(choices, os.getenv("BIFF_PLUGINS")),
            dry_run=dry_run,
            devin_scope=devin_scope,
            interactive=not non_interactive,
        )
    finally:
        if non_interactive:
            _restore_prompt(previous)


def _restore_prompt(previous: str | None) -> None:
    if previous is None:
        os.environ.pop("GIT_TERMINAL_PROMPT", None)
    else:
        os.environ["GIT_TERMINAL_PROMPT"] = previous


# Like the root flags, expose the additional option to Typer by name.
_install_args = inspect.signature(install_cmd, eval_str=True)
install_cmd.__dict__["__signature__"] = _install_args.replace(
    parameters=[
        *list(_install_args.parameters.values())[:-1],
        inspect.Parameter(
            "non_interactive",
            inspect.Parameter.KEYWORD_ONLY,
            default=False,
            annotation=_NonInteractive,
        ),
    ]
)


def _check_recovery(choices: list[str], *, dry_run: bool) -> None:
    if dry_run or choices:
        raise typer.BadParameter("Use --recover without --dry-run or plugin options.")


def _plugin_list(choices: list[str], fallback: str | None = None) -> str | None:
    if len(choices) > 1:
        raise typer.BadParameter("Supply one --plugins list or --no-plugin.")
    return next(iter(choices), fallback)


_Detail = Annotated[bool, typer.Option("--verbose", "-v", help="Show all checks.")]


@app.command()
def doctor(ctx: typer.Context, *, verbose: _Detail = False) -> None:
    """Check Biff health and show what needs attention."""
    options = GlobalOptions.from_context(ctx)
    AdminCommands.doctor(options.user, verbose=verbose or options.verbose)


@app.command("uninstall")
def uninstall_cmd(
    plugins: Annotated[
        list[str] | None,
        typer.Option(help="Remove only these comma-separated plugins."),
    ] = None,
) -> None:
    """Uninstall Biff or remove selected plugins while keeping shared services."""
    AdminCommands.uninstall_plugin(_plugin_list(plugins or []))


@app.command()
def statusline() -> None:
    """Output status bar text (called by Claude Code)."""
    AdminCommands.statusline()


@app.command()
def talk(
    ctx: typer.Context,
    to: Annotated[
        str,
        typer.Argument(help="User to talk to, e.g. jmf-pobox:tty2"),
    ],
    message: Annotated[
        str,
        typer.Argument(help="Opening message (optional)."),
    ] = "",
) -> None:
    """Start an interactive talk with a teammate or agent.

    Invites the session, or accepts its invite, then opens a real-time
    conversation: type a line and press Enter to send, ``end`` or Ctrl+C to hang
    up.  biffd holds the conversation, so it survives this process.
    """
    options = GlobalOptions.from_context(ctx)
    talked = True  # a Ctrl+C before the talk is refused is a normal end
    try:
        command = DaemonCommand.for_this_process(options.user, options.session)
        talked = asyncio.run(TalkConversation.alone(command, to, message))
    except KeyboardInterrupt:
        typer.echo("\nTalk session ended.")
    except DaemonCommand.FAILURES as exc:
        SafeLines.failed(exc)
        raise typer.Exit(code=1) from None
    if not talked:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
