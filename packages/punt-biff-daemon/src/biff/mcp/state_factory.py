"""Build a ``ServerState`` from configuration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from biff.client.config_files_port import ConfigFiles
from biff.client.repo_toggle_port import RepoToggle
from biff.mcp.checkout import Checkout
from biff.mcp.state import ServerState
from biff.wire.models import BiffConfig
from biff.wire.tty import generate_tty

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.client.status_display import StatusDisplay


@dataclass(frozen=True)
class StateBlueprint:
    """What a ``ServerState`` is built from; :meth:`build` creates it.

    biffd holds the session and its relay connection, so the state holds no
    relay.

    The runtime tty is auto-generated when not
    provided: each server instance gets a unique session key.
    """

    config: BiffConfig
    toggle: RepoToggle
    config_files: ConfigFiles
    display: StatusDisplay
    unread_path: Path | None = None
    unread_dir: Path | None = None
    tty: str | None = None
    dormant: bool = False
    # Reads the enablement markers now; None holds ``dormant`` fixed.  The two are
    # alternatives: a dormant flag beside markers would be silently ignored.
    markers: Callable[[], bool] | None = None
    repo_root: Path | None = None
    repo_common_root: Path | None = None

    def __post_init__(self) -> None:
        """Refuse a checkout that is both held fixed and following the markers."""
        if self.dormant and self.markers is not None:
            msg = "dormant and markers are alternatives: pass one, not both"
            raise ValueError(msg)

    def build(self) -> ServerState:
        """Create the ``ServerState`` this blueprint describes."""
        tty = self.tty or generate_tty()
        return ServerState(
            config=self.config,
            repo_common_root=self._common_root(),
            tty=tty,
            unread_path=self.unread_path,
            unread_dir=self.unread_dir,
            checkout=self._checkout(),
            toggle=self.toggle,
            config_files=self.config_files,
            display=self.display,
        )

    def _checkout(self) -> Checkout:
        if self.markers is not None:
            return Checkout.following(self.repo_root, self.markers)
        return Checkout.fixed(self.repo_root, dormant=self.dormant)

    def _common_root(self) -> Path:
        """Return the repo's common root, falling back as the loader does.

        Loader mirrors this fallback: ``get_repo_common_root == ""`` ->
        ``repo_root``.  A ``None`` from a test that never threaded the common
        root routes markers through the shared ``hints/default`` bucket via
        ``Path("")``, matching the fail-open contract in DES-054.
        """
        return self.repo_common_root or self.repo_root or Path()
