"""Whose sessions doctor's channel check asks."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.wire.config import load_cli_config
from biff.wire.git_root import find_git_root
from biff.wire.identity import resolve_mcp_identity

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["CheckHandles"]


@final
class CheckHandles:
    """The handles a biff server in this repo would register sessions under."""

    __slots__ = ()

    @staticmethod
    def from_environment(user_override: str | None) -> tuple[str, ...]:
        """Resolve the handles for this directory the way the CLI and server do.

        *user_override* is ``--user``.  Without a repository or an identity there
        is no handle to check, and the result is empty.
        """
        try:
            resolved = load_cli_config(user_override=user_override)
        except SystemExit:
            return ()
        root = resolved.repo_root or find_git_root() or resolved.data_dir
        return CheckHandles.resolve(resolved.config.user, root, user_override)

    @staticmethod
    def resolve(
        human: str, repo_root: Path, user_override: str | None
    ) -> tuple[str, ...]:
        """Return the server's handle (agent first), then *human* if it differs.

        Claude Code starts the MCP server, which registers under the agent
        identity chain (override or ``BIFF_USER``, the repo's agent, GitHub,
        OS user), not under the shell's human handle, so both are looked up.
        """
        try:
            server = resolve_mcp_identity(repo_root, user_override)[0]
        except SystemExit:  # no identity source: only the human handle remains
            server = ""
        return tuple(dict.fromkeys(h for h in (server, human) if h))
