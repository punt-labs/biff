"""Checkout operations for authenticated REST and MCP requests."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Literal

from biff.claude_code.registry import plugin_registry
from biff.commands.git_hooks import GIT_HOOKS, resolve_hooks_dir
from biff.commands.repo_toggle import EnablementToggle
from biff.commands.yaml_config_files import YamlConfigFiles
from biff.mcp.configuration import CheckoutConfig
from biff.wire._stdlib import biff_data_dir
from biff.wire.git_repo import git_query, yaml_config_dir
from biff.wire.marker_paths import Scope, scope_dir
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from biff.daemon.operations.relays import ResolvedSession
    from biff.wire.frame_client import Hello

__all__ = ["RepositorySettings"]

# Each update reads and replaces a whole file. Hold the lock in the worker so
# cancelling its HTTP request cannot let a second writer race the first one.
_WRITES = Lock()


def _check_path(path: Path) -> None:
    """Refuse redirected destinations, including links in parent directories."""
    if path.resolve() != path or path.is_symlink():
        msg = f"Refusing redirected settings path: {path}"
        raise ValueError(msg)
    if path.is_file() and path.stat().st_nlink != 1:
        msg = f"Refusing hard-linked settings file: {path}"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RepositorySettings:
    """Bind settings to a daemon-resolved checkout. No operation accepts a path."""

    hello: Hello
    resolved: ResolvedSession

    def _root(self) -> Path:
        root = self.resolved.repo_root
        if root is None:
            msg = "Error: not in a git repository."
            raise ValueError(msg)
        cwd = Path(self.hello.cwd)
        if not cwd.is_absolute() or not cwd.resolve(strict=True).is_relative_to(root):
            msg = "Refusing a checkout outside the caller's repository."
            raise ValueError(msg)
        top = git_query(cwd, "rev-parse", "--show-toplevel")
        if top.returncode or Path(os.fsdecode(top.stdout).removesuffix("\n")) != root:
            msg = "Refusing a checkout that does not match the caller's git root."
            raise ValueError(msg)
        if root in (Path.home(), Path(root.anchor)):
            msg = "Refusing to change settings in the home or filesystem root."
            raise ValueError(msg)
        _check_path(root / ".git")
        self._check_worktree(root)
        _check_path(yaml_config_dir(root))
        return root

    @staticmethod
    def _check_worktree(root: Path) -> None:
        """Require the checkout to appear in Git's own worktree registry."""
        worktrees = git_query(root, "worktree", "list", "--porcelain", "-z")
        expected = b"worktree " + os.fsencode(root)
        if worktrees.returncode or expected not in worktrees.stdout.split(b"\0"):
            msg = "Refusing a checkout not registered with its Git repository."
            raise ValueError(msg)

    @staticmethod
    def _check_toggle(root: Path, scope: Scope) -> None:
        _check_path(scope_dir(root, scope) / "CLAUDE.md")
        _check_path(scope_dir(root, scope) / "vendored-files")
        suffix = ".local" if scope == Scope.LOCAL else ""
        _check_path(root / f".claude/settings{suffix}.json")
        _check_path(root / f"CLAUDE{suffix}.md")
        _check_path(root / ".gitignore")
        RepositorySettings._check_git_targets(root, scope)

    @staticmethod
    def _check_git_targets(root: Path, scope: Scope) -> None:
        """Allow shared Git metadata only inside the registered common directory."""
        common = git_query(root, "rev-parse", "--git-common-dir")
        if common.returncode or not common.stdout:
            msg = "Refusing an unresolved Git directory."
            raise ValueError(msg)
        git_dir = root / os.fsdecode(common.stdout).removesuffix("\n")
        _check_path(git_dir)
        if scope == Scope.PROJECT:
            _check_path(root / ".github/workflows/biff-notify.yml")
            hooks = resolve_hooks_dir(root)
            if hooks is None or (
                hooks != git_dir / "hooks" and not hooks.resolve().is_relative_to(root)
            ):
                msg = "Refusing project hooks outside this checkout; use the CLI."
                raise ValueError(msg)
            _check_path(hooks)
            # Project enablement also removes obsolete post-checkout dispatchers.
            for name in (*GIT_HOOKS, "post-checkout"):
                _check_path(hooks / name)
        else:
            exclude = git_query(root, "rev-parse", "--git-path", "info/exclude")
            target = root / os.fsdecode(exclude.stdout).removesuffix("\n")
            if exclude.returncode or target != git_dir / "info/exclude":
                msg = "Refusing an unresolved Git exclude path."
                raise ValueError(msg)
            _check_path(target)

    @staticmethod
    def _check_yaml(root: Path, *, local: bool) -> None:
        directory = yaml_config_dir(root)
        for name in ("config.yaml", "config.local.yaml", ".gitignore"):
            _check_path(directory / name)
        target = "config.local.yaml" if local else "config.yaml"
        _check_path(directory / f"{target}.{os.getpid()}.tmp")
        if local:
            tracked = git_query(
                root, "ls-files", "--", ".punt-labs/biff/config.local.yaml"
            )
            if tracked.returncode or tracked.stdout:
                msg = "Refusing personal settings in a tracked or uncertain file."
                raise ValueError(msg)

    async def biff(
        self,
        action: Literal["enable", "disable"],
        scope: Literal["project", "local"] = "local",
        *,
        refresh: bool = False,
        opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> str:
        """Enable or disable Biff in this checkout. Local scope is private.

        Use project scope to change shared policy, CI and Git hooks. In project
        scope opt_out records an opt-out on disable and clears it on enable.
        """

        def change() -> str:
            with _WRITES:
                root = self._root()
                selected = Scope(scope)
                self._check_toggle(root, selected)
                toggle = EnablementToggle(plugin_registry())
                if action == "enable":
                    return toggle.enable(
                        root,
                        scope=selected,
                        refresh=refresh,
                        clear_opt_out=opt_out,
                        replace_workflow=replace_workflow,
                    )
                if action != "disable" or refresh or replace_workflow:
                    msg = "Error: refresh and replace_workflow require enable."
                    raise ValueError(msg)
                return toggle.disable(root, scope=selected, opt_out=opt_out)

        return await asyncio.to_thread(change)

    async def biff_relay(
        self,
        url: str = "",
        auth: str = "",
        relay_type: str = "",
        *,
        local: bool = False,
    ) -> str:
        """Choose local, demo or nats. Credentials require local=true.

        Restart the session after saving a new relay.
        """

        def change() -> str:
            with _WRITES:
                root = self._root()
                self._check_yaml(root, local=local)
                config = CheckoutConfig(YamlConfigFiles(), root)
                return config.relay(url, auth, relay_type, local=local)

        return await asyncio.to_thread(change)

    async def poll_interval(self) -> float:
        """Read the local override even on a socket opened before the edit."""
        root = self.resolved.repo_root
        default = self.resolved.config.poll_interval
        if root is None:
            return default
        config = CheckoutConfig(YamlConfigFiles(), root)
        return await asyncio.to_thread(config.poll_interval, default)

    async def set_poll_interval(self, interval: str) -> str:
        """Set the local polling cadence (2s, 5m, 1h) or use n to turn it off."""

        def change() -> str:
            with _WRITES:
                root = self._root()
                self._check_yaml(root, local=True)
                unread = SessionRouting(self.hello.session_id).unread_path(
                    biff_data_dir() / "unread"
                )
                _check_path(unread.with_suffix(".polling"))
                unread.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                config = CheckoutConfig(YamlConfigFiles(), root)
                return config.set_poll_interval(unread, interval)

        return await asyncio.to_thread(change)
