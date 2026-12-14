"""Resolve a hello's session configuration from the repository on disk."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, final

from biff.config import load_cli_config, load_mcp_config
from biff.config_failure import ConfigFailure
from biff.daemon.refusal import RefusalError
from biff.daemon.relays import ResolvedSession
from biff.daemon.resolver import ResolveError

if TYPE_CHECKING:
    from biff.frame_client import Hello

__all__ = ["DiskResolver"]

logger = logging.getLogger(__name__)


@final
class DiskResolver:
    """Reads the repository configuration under the hello's working directory.

    Every client of an agent harness (``mcp``, ``plugin`` and the harness's
    ``hook``) identifies as the agent, so the hook and the server of one session
    name the same user.  Only a shell (``cli``) identifies as the human.
    """

    async def resolve(self, hello: Hello) -> ResolvedSession:
        """Load the configuration for *hello* off the event loop.

        Raises:
            ResolveError: The directory is not a configured biff repository, or
                its configuration cannot be read or parsed.
        """
        agent_side = hello.client in ("mcp", "plugin", "hook")
        load = load_mcp_config if agent_side else load_cli_config
        try:
            resolved = await asyncio.to_thread(
                load, user_override=hello.user or None, start=Path(hello.cwd)
            )
        except BaseException as exc:
            # Whatever loading raises (a conversion error, a recursion limit, a
            # missing key) is reported by its kind alone, never by its text.
            if isinstance(
                exc, KeyboardInterrupt | asyncio.CancelledError | MemoryError
            ):
                raise
            if ConfigFailure.is_bug(exc):
                self._log(exc)
            msg = f"cannot resolve biff configuration for {hello.cwd}: "
            msg += ConfigFailure.describe(exc)
            raise ResolveError(msg) from None
        return ResolvedSession(
            config=resolved.config,
            data_dir=resolved.data_dir,
            repo_root=resolved.repo_root,
        )

    @staticmethod
    def _log(exc: BaseException) -> None:
        """Say which kind of failure happened and where, never what it said."""
        logger.error("resolving a configuration failed: %s", RefusalError.place_of(exc))
