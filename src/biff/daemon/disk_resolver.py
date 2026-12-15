"""Resolve a hello's session configuration from the repository on disk."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from biff.config import load_cli_config, load_mcp_config
from biff.config_failure import ConfigFailure
from biff.daemon.refusal import RefusalError
from biff.daemon.relays import ResolvedSession
from biff.daemon.resolver import ResolveError
from biff.ethos_team import EthosTeams

if TYPE_CHECKING:
    from biff.frame_client import Hello
    from biff.role_entry import RoleEntry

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
            roles=_RepoRoles(resolved.repo_root),
        )

    @staticmethod
    def _log(exc: BaseException) -> None:
        """Say which kind of failure happened and where, never what it said."""
        logger.error("resolving a configuration failed: %s", RefusalError.place_of(exc))


@final
class _RepoRoles:
    """Reads the ethos teams of one repository each time a role is asked for.

    Teams are read on every call so an edit to a team file shows in the next
    finger without restarting the session.
    """

    __slots__ = ("_repo_root",)

    _repo_root: Path | None

    def __new__(cls, repo_root: Path | None) -> Self:
        """Read the teams of the repository at *repo_root*, none when it is unknown."""
        self = super().__new__(cls)
        self._repo_root = repo_root
        return self

    def roles_of(self, handle: str) -> tuple[RoleEntry, ...]:
        """Return the roles *handle* holds in this repository's teams."""
        return EthosTeams.for_repo_root(self._repo_root).roles_of(handle)
