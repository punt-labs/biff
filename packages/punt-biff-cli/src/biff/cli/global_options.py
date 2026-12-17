"""Own the flags that go before the subcommand: ``biff --json who``."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, ClassVar, final

import typer


@final
@dataclass(frozen=True, slots=True)
class GlobalOptions:
    """The root flags of one invocation, read by every subcommand.

    Typer builds one click option per callback parameter, so a callback that
    declares every flag overruns the parameter cap.  The root callback instead
    takes ``**values`` and presents :meth:`signature` to Typer, which makes the
    flags and their help text live here, next to the class that reads them.
    """

    json_output: bool
    verbose: bool
    quiet: bool
    user: str | None
    session: str | None
    no_telemetry: bool

    _META_KEY: ClassVar[str] = "biff.global_options"

    @classmethod
    def signature(cls, on_version: Callable[..., None]) -> inspect.Signature:
        """Return the callback signature Typer reads the root flags from.

        *on_version* is the eager ``--version`` callback: it prints and exits.
        """
        options: dict[str, object] = {
            "json_flag": Annotated[
                bool,
                typer.Option(
                    "--json", help="Output JSON instead of human-readable text."
                ),
            ],
            "verbose": Annotated[
                bool, typer.Option("--verbose", "-v", help="Debug logging to stderr.")
            ],
            "quiet": Annotated[
                bool,
                typer.Option("--quiet", "-q", help="Suppress product command output."),
            ],
            "user": Annotated[
                str | None, typer.Option("--user", help="Run as this user.")
            ],
            "session": Annotated[
                str | None,
                typer.Option(
                    "--session",
                    "-s",
                    envvar="BIFF_SESSION",
                    help="Run as this session (name or id). Never creates one.",
                ),
            ],
            "no_telemetry": Annotated[
                bool,
                typer.Option(
                    "--no-telemetry", help="Disable usage capture for this process."
                ),
            ],
            "version_flag": Annotated[
                bool,
                typer.Option(
                    "--version",
                    help="Print the package and plugin versions and exit.",
                    callback=on_version,
                    is_eager=True,
                ),
            ],
        }
        defaults: dict[str, object] = {
            "user": None,
            "session": None,
        }
        flags = [
            inspect.Parameter(
                name,
                inspect.Parameter.KEYWORD_ONLY,
                default=defaults.get(name, False),
                annotation=annotation,
            )
            for name, annotation in options.items()
        ]
        context = inspect.Parameter(
            "ctx",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            annotation=typer.Context,
        )
        return inspect.Signature([context, *flags], return_annotation=None)

    @classmethod
    def from_values(cls, values: Mapping[str, object]) -> GlobalOptions:
        """Build the options from what Typer passed the root callback.

        Raises:
            typer.BadParameter: ``--verbose`` and ``--quiet`` were both given.
        """
        verbose = bool(values["verbose"])
        quiet = bool(values["quiet"])
        if verbose and quiet:
            raise typer.BadParameter("--verbose and --quiet are mutually exclusive.")
        user = values["user"]
        session = values["session"]
        return cls(
            json_output=bool(values["json_flag"]),
            verbose=verbose,
            quiet=quiet,
            user=user if isinstance(user, str) else None,
            # An empty BIFF_SESSION means no session, not a session named "".
            session=session if isinstance(session, str) and session else None,
            no_telemetry=bool(values["no_telemetry"]),
        )

    @classmethod
    def from_context(cls, ctx: typer.Context) -> GlobalOptions:
        """Return the options the root callback stored for this invocation."""
        stored = ctx.find_root().meta.get(cls._META_KEY)
        if not isinstance(stored, cls):
            msg = "the root callback has not run: no global options stored"
            raise TypeError(msg)
        return stored

    def store(self, ctx: typer.Context) -> None:
        """Make these options available to every subcommand of *ctx*."""
        ctx.find_root().meta[self._META_KEY] = self
