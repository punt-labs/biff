"""Retain privacy-safe diagnostics for hooks dispatched through the full CLI."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import typer
from typer.core import TyperGroup

from biff.plugins.claude_code._hook_foreground import ForegroundHook
from biff.plugins.claude_code.hook import hook_app

if TYPE_CHECKING:
    # TyperGroup.invoke takes typer's vendored click Context, which typer
    # exports under no public name; an override must accept that exact type.
    from typer._click.core import Context

logger = logging.getLogger(__name__)


class HookAwareCli(TyperGroup):
    """Build the CLI and retain unexpected hook failures without changing exits."""

    @classmethod
    def create_app(cls) -> typer.Typer:
        """Create the root CLI with its hook diagnostics boundary."""
        app = typer.Typer(
            help="Biff: the dog that barked when messages arrived.", cls=cls
        )
        app.add_typer(hook_app, name="hook")
        return app

    def invoke(self, ctx: Context) -> object:
        """Invoke a command, recording unexpected hook faults before re-raising."""
        try:
            return super().invoke(ctx)
        except (typer.TyperException, typer.Exit, typer.Abort):
            # Usage errors (TyperException is the base of BadParameter and the
            # other click-derived errors) and intentional exits are not faults.
            raise
        except Exception as exc:
            if ctx.invoked_subcommand == "hook":
                logger.error(
                    "hook_cli_failed error=%s at %s",
                    type(exc).__name__,
                    ForegroundHook.failure_location(exc),
                )
            raise
