"""Relay configuration tool -- ``biff_relay(url, auth, relay_type, local)``.

Chooses the relay (``local``, ``demo`` or ``nats``) and writes it, with an
explicit ``type``, to ``.punt-labs/biff/config.yaml`` or ``config.local.yaml``.
Requires a Claude Code restart for the new relay to take effect.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.client.config_files_port import ConfigFiles
    from biff.mcp.state import ServerState


def _target(*, local: bool) -> str:
    """Return the config file the relay is written to."""
    return "config.local.yaml" if local else "config.yaml"


def _has_credentials(url: str, auth: str) -> bool:
    """Treat credentials embedded in a URL like a separate auth setting."""
    return bool(auth) or urlsplit(url).username is not None


@dataclass(frozen=True, slots=True)
class RelayTool:
    """Choose the relay for one checkout."""

    files: ConfigFiles
    repo_root: Path | None

    def register(self, mcp: FastMCP[ServerState]) -> None:
        """Register the biff relay configuration tool."""
        mcp.tool(
            name="biff_relay",
            description=(
                "Choose the relay for biff: local (this machine, the default), "
                "demo (the shared public relay) or nats (your own server, with a url). "
                "Writes config; restart Claude Code for the change to take effect. "
                "Use local=true to write to config.local.yaml instead."
            ),
        )(self.configure)

    def configure(
        self,
        url: str = "",
        auth: str = "",
        relay_type: str = "",
        *,
        local: bool = False,
    ) -> str:
        """Configure the relay for subsequent Claude Code sessions.

        Use this to switch relays; restart Claude Code after saving.
        Shared config is tracked, so authentication can only be saved locally.
        The relay is always written with an explicit ``type``.

        Args:
            url: A NATS URL starting tls://, nats://, ws://, or wss://.
            auth: Optional path to a credentials file; requires local=True.
            relay_type: local, demo or nats; a url alone means nats.
            local: Write config.local.yaml rather than the shared config.yaml.

        Returns:
            A save confirmation and restart reminder, or an error for an invalid
            type or scheme, shared credentials, or a missing repository.

        Raises:
            OSError: Configuration or gitignore cannot be written.
            ToolError: A config file cannot be read or is not a mapping; it names the
                file, and the server keeps serving.
        """
        files, repo_root = self.files, self.repo_root
        if repo_root is None:
            return "Error: not in a git repository."
        section = files.relay_section(url, auth, relay_type)
        if isinstance(section, str):
            return section
        if not local and _has_credentials(url, auth):
            return (
                "Error: auth credentials must go in config.local.yaml "
                "(pass local=true). Shared config.yaml is tracked in git."
            )
        # A new relay invalidates prior credentials in this file. A personal relay
        # overrides the complete shared section and must be cleared separately.
        shared, personal = files.shared(repo_root), files.personal(repo_root)
        existing = personal if local else shared
        existing["relay"] = section
        if problem := files.layers_error(shared, personal):
            return f"Error: that relay would leave the config unusable: {problem}"
        files.save(repo_root, existing, local=local)
        return (
            f"Relay set to {section['type']} in {_target(local=local)}. "
            "Restart Claude Code for the new relay to take effect."
        )
