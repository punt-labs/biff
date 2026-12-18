"""Tests for git hook deployment (DES-017).

Unit tests for deploy/remove/check operations on the resolved git hooks
directory.  Uses a real ``git init`` under ``tmp_path`` so the hooks-dir
resolver (``git rev-parse --git-path hooks``) sees a genuine repository --
the same lookup git itself performs, which honors linked worktrees,
submodules, and ``core.hooksPath``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.commands.doctor import _check_git_hooks
from biff.commands.git_hooks import (
    _MARKER_END,
    _MARKER_START,
    _RETIRED_GIT_HOOKS,
    GIT_HOOKS,
    _has_biff_block,
    _remove_biff_block,
    _UneditableHookError,
    check_git_hooks,
    deploy_git_hooks,
    remove_git_hooks,
    resolve_hooks_dir,
)
from biff.wire._stdlib import ensure_real_dir

# Git-walk confinement (so the resolver never climbs into the real repo) is
# provided suite-wide by the autouse ``_confine_git_walk`` fixture in conftest.


def _git(repo: Path, *args: str) -> None:
    """Run a git command in *repo*, raising on failure."""
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )


def _make_repo(tmp_path: Path) -> Path:
    """Initialise a real git repo with one commit under tmp_path.

    A commit is required so ``git worktree add`` (used by the worktree
    tests) has a HEAD to check out.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "init")
    return tmp_path


_BEADS_POST_CHECKOUT = "#!/bin/sh\n# beads post-checkout\nbd import\n"

# The dispatcher older biff releases deployed into post-checkout.
_RETIRED_POST_CHECKOUT_BLOCK = (
    f"{_MARKER_START}\n"
    'biff hook git post-checkout "$1" "$2" "$3" 2>/dev/null || true\n'
    f"{_MARKER_END}\n"
)


def _hooks_dir(repo: Path) -> Path:
    """The resolved hooks dir for a plain (non-worktree) repo."""
    return repo / ".git" / "hooks"


# ── resolve_hooks_dir ──────────────────────────────────────────────


class TestResolveHooksDir:
    """The resolver asks git, so it honors worktrees and core.hooksPath."""

    def test_plain_repo(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        assert resolve_hooks_dir(repo) == _hooks_dir(repo)

    def test_not_a_git_repo(self, tmp_path: Path) -> None:
        assert resolve_hooks_dir(tmp_path) is None

    def test_nonexistent_path(self) -> None:
        assert resolve_hooks_dir(Path("/nonexistent")) is None

    def test_a_stalled_git_is_an_error_not_no_hooks(self, tmp_path: Path) -> None:
        stalled = subprocess.TimeoutExpired(cmd="git", timeout=5)
        with (
            patch("biff.wire.git_repo.subprocess.run", side_effect=stalled),
            pytest.raises(subprocess.TimeoutExpired),
        ):
            resolve_hooks_dir(tmp_path)

    def test_core_hooks_path_relative(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _git(repo, "config", "core.hooksPath", "myhooks")
        assert resolve_hooks_dir(repo) == repo / "myhooks"

    def test_core_hooks_path_absolute(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        abs_hooks = tmp_path / "shared-hooks"
        _git(repo, "config", "core.hooksPath", str(abs_hooks))
        assert resolve_hooks_dir(repo) == abs_hooks

    def test_linked_worktree_resolves_to_common_dir(self, tmp_path: Path) -> None:
        """In a linked worktree ``.git`` is a file; hooks live in the main repo."""
        main = _make_repo(tmp_path / "main")
        wt = tmp_path / "wt"
        _git(main, "worktree", "add", "--detach", "-q", str(wt))

        # The linked worktree's ``.git`` is a FILE, not a directory.
        assert (wt / ".git").is_file()

        resolved = resolve_hooks_dir(wt)
        assert resolved is not None
        # Compare resolved forms: git records an absolute path that may use a
        # different symlink spelling than tmp_path (e.g. /private on macOS).
        assert resolved.resolve() == (main / ".git" / "hooks").resolve()


# ── deploy_git_hooks ───────────────────────────────────────────────


class TestDeployGitHooks:
    """Git hook deployment — create, append, idempotent update."""

    def test_creates_new_hooks(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        updated = deploy_git_hooks(repo)

        assert set(updated) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            hook = _hooks_dir(repo) / name
            assert hook.exists()
            content = hook.read_text()
            assert "#!/usr/bin/env bash" in content
            assert _MARKER_START in content
            assert _MARKER_END in content
            assert hook.stat().st_mode & 0o111  # executable

    def test_appends_to_existing_hook(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        existing = _hooks_dir(repo) / "post-commit"
        existing.write_text("#!/bin/sh\necho 'existing hook'\n")

        deploy_git_hooks(repo)

        content = existing.read_text()
        assert "existing hook" in content
        assert _MARKER_START in content

    def test_ensures_executable_on_existing(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-commit"
        hook.write_text("#!/bin/sh\necho 'hello'\n")
        hook.chmod(0o644)  # Not executable

        deploy_git_hooks(repo)

        assert hook.stat().st_mode & 0o111  # Now executable

    def test_preserves_existing_content(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        beads_hook = _hooks_dir(repo) / "post-commit"
        beads_content = "#!/bin/sh\n# beads post-commit\nbd import\n"
        beads_hook.write_text(beads_content)

        deploy_git_hooks(repo)

        content = beads_hook.read_text()
        assert "beads post-commit" in content
        assert "bd import" in content
        assert _MARKER_START in content

    def test_does_not_deploy_post_checkout(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)

        deploy_git_hooks(repo)

        assert not (_hooks_dir(repo) / "post-checkout").exists()

    def test_leaves_a_foreign_post_checkout_untouched(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        hook.write_text(_BEADS_POST_CHECKOUT)

        updated = deploy_git_hooks(repo)

        assert "post-checkout" not in updated
        assert hook.read_text() == _BEADS_POST_CHECKOUT

    def test_removes_the_retired_post_checkout_dispatcher(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        hook.write_text(f"#!/usr/bin/env bash\n{_RETIRED_POST_CHECKOUT_BLOCK}")

        updated = deploy_git_hooks(repo)

        # Enable prints this list as the hooks it changed; a removed hook must
        # not read as one it installed.
        assert updated == ["post-commit", "pre-push", "post-checkout (removed)"]
        assert not hook.exists()

    def test_removes_the_retired_dispatcher_and_keeps_other_content(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        hook.write_text(f"{_BEADS_POST_CHECKOUT}\n{_RETIRED_POST_CHECKOUT_BLOCK}")

        deploy_git_hooks(repo)

        content = hook.read_text()
        assert "bd import" in content
        assert "post-checkout" in content  # the beads comment survives
        assert "biff hook git post-checkout" not in content
        assert _MARKER_START not in content

    def test_idempotent(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        deploy_git_hooks(repo)
        first = {name: (_hooks_dir(repo) / name).read_text() for name in GIT_HOOKS}

        updated = deploy_git_hooks(repo)
        assert updated == []  # Nothing changed

        for name in GIT_HOOKS:
            assert (_hooks_dir(repo) / name).read_text() == first[name]

    def test_no_git_dir_returns_empty(self, tmp_path: Path) -> None:
        assert deploy_git_hooks(tmp_path) == []

    def test_no_repo_root_returns_empty(self) -> None:
        assert deploy_git_hooks(Path("/nonexistent")) == []

    def test_deploys_into_worktree_common_dir(self, tmp_path: Path) -> None:
        """A linked worktree deploys hooks to the main repo, never <wt>/.git/hooks."""
        main = _make_repo(tmp_path / "main")
        wt = tmp_path / "wt"
        _git(main, "worktree", "add", "--detach", "-q", str(wt))

        updated = deploy_git_hooks(wt)

        assert set(updated) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            assert (main / ".git" / "hooks" / name).exists()
        # Nothing must be written to the worktree's literal .git/hooks path.
        assert (wt / ".git").is_file()
        assert not (wt / ".git" / "hooks").exists()

    def test_deploys_into_core_hooks_path(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _git(repo, "config", "core.hooksPath", "custom")

        updated = deploy_git_hooks(repo)

        assert set(updated) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            assert (repo / "custom" / name).exists()
        # The default .git/hooks must not receive the biff block.
        for name in GIT_HOOKS:
            default_hook = repo / ".git" / "hooks" / name
            assert not default_hook.exists() or _MARKER_START not in (
                default_hook.read_text()
            )

    def test_symlinked_hooks_dir_cannot_escape(self, tmp_path: Path) -> None:
        """A symlinked hooks dir is replaced, so writes can't land outside it.

        Parity with the ci_workflow parent-dir guard: even when the resolved
        hooks directory is a symlink (here via a symlinked ``core.hooksPath``
        target), deploy replaces it with a real directory rather than following
        it into the link's target.
        """
        repo = _make_repo(tmp_path / "repo")
        outside = tmp_path / "outside"
        outside.mkdir()
        (repo / "linkhooks").symlink_to(outside, target_is_directory=True)
        _git(repo, "config", "core.hooksPath", "linkhooks")

        updated = deploy_git_hooks(repo)

        assert set(updated) == set(GIT_HOOKS)
        assert not (repo / "linkhooks").is_symlink()
        for name in GIT_HOOKS:
            assert (repo / "linkhooks" / name).is_file()
        # Nothing escaped into the symlink target.
        for name in GIT_HOOKS:
            assert not (outside / name).exists()

    def test_leaves_a_retired_hook_whose_block_has_no_end_marker(
        self, tmp_path: Path
    ) -> None:
        # Without the end marker there is no telling where biff's lines stop,
        # so everything after the start marker could be the user's.
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        original = (
            f"#!/bin/sh\n{_MARKER_START}\n"
            "biff hook git post-checkout\nmy-own-tool --sync\n"
        )
        hook.write_text(original)

        updated = deploy_git_hooks(repo)

        assert hook.read_text() == original
        assert "post-checkout (left: biff block has no end marker)" in updated

    def test_leaves_a_current_hook_whose_block_has_no_end_marker(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "pre-push"
        original = f"#!/bin/sh\n{_MARKER_START}\nbiff hook git pre-push\nmy-check\n"
        hook.write_text(original)

        updated = deploy_git_hooks(repo)

        assert hook.read_text() == original
        assert "pre-push (left: biff block has no end marker)" in updated
        assert "post-commit" in updated

    def test_an_unwritable_hook_does_not_stop_enable(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hooks = _hooks_dir(repo)
        post_commit = hooks / "post-commit"
        post_commit.write_text("#!/bin/sh\necho mine\n")
        post_commit.chmod(0o555)
        (hooks / "post-checkout").write_text(
            f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}"
        )

        updated = deploy_git_hooks(repo)

        assert updated == [
            "post-commit (left: Permission denied)",
            "pre-push",
            "post-checkout (removed)",
        ]
        assert post_commit.read_text() == "#!/bin/sh\necho mine\n"

    def test_an_unreadable_retired_hook_does_not_stop_enable(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        binary = b"\x7fELF\x02\x01\x01\x00\xff\xfe"
        hook.write_bytes(binary)

        updated = deploy_git_hooks(repo)

        assert hook.read_bytes() == binary
        assert updated == [
            "post-commit",
            "pre-push",
            "post-checkout (left: not UTF-8 text)",
        ]


# ── remove_git_hooks ──────────────────────────────────────────────


class TestRemoveGitHooks:
    """Git hook removal — clean up biff blocks."""

    def test_removes_biff_only_hooks(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        deploy_git_hooks(repo)

        removed = remove_git_hooks(repo)
        assert set(removed) == set(GIT_HOOKS)

        for name in GIT_HOOKS:
            assert not (_hooks_dir(repo) / name).exists()

    def test_preserves_other_content(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-commit"
        hook.write_text("#!/bin/sh\necho 'keep me'\n")

        deploy_git_hooks(repo)
        remove_git_hooks(repo)

        assert hook.exists()
        content = hook.read_text()
        assert "keep me" in content
        assert _MARKER_START not in content

    def test_removes_the_retired_post_checkout_dispatcher(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        hook.write_text(f"{_BEADS_POST_CHECKOUT}\n{_RETIRED_POST_CHECKOUT_BLOCK}")

        removed = remove_git_hooks(repo)

        assert removed == ["post-checkout"]
        assert "bd import" in hook.read_text()
        assert _MARKER_START not in hook.read_text()

    def test_leaves_a_hook_whose_block_has_no_end_marker(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        hook = _hooks_dir(repo) / "post-checkout"
        original = f"#!/bin/sh\n{_MARKER_START}\nbiff hook git post-checkout\nmine\n"
        hook.write_text(original)

        removed = remove_git_hooks(repo)

        assert hook.read_text() == original
        assert removed == ["post-checkout (left: biff block has no end marker)"]

    def test_no_hooks_returns_empty(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        assert remove_git_hooks(repo) == []

    def test_no_git_dir_returns_empty(self, tmp_path: Path) -> None:
        assert remove_git_hooks(tmp_path) == []

    def test_removes_from_worktree_common_dir(self, tmp_path: Path) -> None:
        main = _make_repo(tmp_path / "main")
        wt = tmp_path / "wt"
        _git(main, "worktree", "add", "--detach", "-q", str(wt))
        deploy_git_hooks(wt)

        removed = remove_git_hooks(wt)
        assert set(removed) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            assert not (main / ".git" / "hooks" / name).exists()

    def test_symlinked_hook_is_not_followed(self, tmp_path: Path) -> None:
        """A symlinked hook path is not ours — never followed, read, or removed."""
        repo = _make_repo(tmp_path / "repo")
        outside = tmp_path / "secret.txt"
        outside.write_text("do not touch")
        link = _hooks_dir(repo) / "post-commit"
        link.symlink_to(outside)

        removed = remove_git_hooks(repo)

        assert "post-commit" not in removed
        assert link.is_symlink()  # left as-is; not ours to remove
        assert outside.read_text() == "do not touch"  # target untouched


# ── check_git_hooks ───────────────────────────────────────────────


class TestCheckGitHooks:
    """Check for missing biff git hooks."""

    def test_all_missing(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        missing = check_git_hooks(repo)
        assert set(missing) == set(GIT_HOOKS)

    def test_none_missing(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        deploy_git_hooks(repo)
        assert check_git_hooks(repo) == []

    def test_partial_missing(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        deploy_git_hooks(repo)
        (_hooks_dir(repo) / "pre-push").unlink()
        missing = check_git_hooks(repo)
        assert missing == ["pre-push"]

    def test_symlinked_hook_reported_missing(self, tmp_path: Path) -> None:
        """A symlinked hook path is not ours — reported missing, never followed.

        The link's target even contains our marker, yet check must not follow
        the symlink to read it; it treats the symlinked path as not deployed.
        """
        repo = _make_repo(tmp_path / "repo")
        outside = tmp_path / "evil"
        outside.write_text(f"{_MARKER_START}\ncmd\n{_MARKER_END}\n")
        (_hooks_dir(repo) / "post-commit").symlink_to(outside)

        assert "post-commit" in check_git_hooks(repo)

    def test_reads_worktree_common_dir(self, tmp_path: Path) -> None:
        """check() reads the same resolved dir deploy() wrote to."""
        main = _make_repo(tmp_path / "main")
        wt = tmp_path / "wt"
        _git(main, "worktree", "add", "--detach", "-q", str(wt))
        deploy_git_hooks(wt)

        assert check_git_hooks(wt) == []


class TestCheckRetiredGitHooks:
    """Doctor's view of retired hooks that still call biff."""

    def test_reports_a_retired_dispatcher(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        (_hooks_dir(repo) / "post-checkout").write_text(
            f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}"
        )
        assert check_git_hooks(repo) == [*GIT_HOOKS, "post-checkout (retired)"]

    def test_clean_after_enable(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        (_hooks_dir(repo) / "post-checkout").write_text(
            f"{_BEADS_POST_CHECKOUT}\n{_RETIRED_POST_CHECKOUT_BLOCK}"
        )
        deploy_git_hooks(repo)
        assert check_git_hooks(repo) == []

    def test_foreign_post_checkout_is_not_stale(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        (_hooks_dir(repo) / "post-checkout").write_text(_BEADS_POST_CHECKOUT)
        assert "post-checkout (retired)" not in check_git_hooks(repo)

    def test_unterminated_retired_block_asks_for_a_hand_edit(
        self, tmp_path: Path
    ) -> None:
        # Enable leaves this hook alone, so advising enable alone would repeat
        # forever; the finding must say enable cannot fix it.
        repo = _make_repo(tmp_path)
        (_hooks_dir(repo) / "post-checkout").write_text(
            f"#!/bin/sh\n{_MARKER_START}\nbiff hook git post-checkout\nmine\n"
        )
        (retired,) = [h for h in check_git_hooks(repo) if "post-checkout" in h]
        assert "no end marker" in retired
        assert "by hand" in retired

    def test_symlinked_retired_dispatcher_is_reported(self, tmp_path: Path) -> None:
        # Git follows the link and runs biff's dead dispatcher; biff never
        # rewrites through a link, so it must at least say so.
        repo = _make_repo(tmp_path)
        target = tmp_path / "shared-post-checkout"
        target.write_text(f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}")
        (_hooks_dir(repo) / "post-checkout").symlink_to(target)

        updated = deploy_git_hooks(repo)

        assert any(e.startswith("post-checkout (left: a symlink") for e in updated)
        assert target.read_text() == f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}"
        (retired,) = [h for h in check_git_hooks(repo) if "post-checkout" in h]
        assert "symlink" in retired
        assert "by hand" in retired

    def test_undecodable_retired_dispatcher_is_reported(self, tmp_path: Path) -> None:
        # Enable leaves a hook it cannot decode; doctor must still name it,
        # since git keeps running the dispatcher inside it.
        repo = _make_repo(tmp_path)
        (_hooks_dir(repo) / "post-checkout").write_bytes(
            f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}# \xff\n".encode("latin-1")
        )
        (retired,) = [h for h in check_git_hooks(repo) if "post-checkout" in h]
        assert "not UTF-8 text" in retired
        assert "by hand" in retired

    def test_symlink_to_a_foreign_hook_is_not_reported(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        target = tmp_path / "lefthook-post-checkout"
        target.write_text(_BEADS_POST_CHECKOUT)
        (_hooks_dir(repo) / "post-checkout").symlink_to(target)

        assert deploy_git_hooks(repo) == ["post-commit", "pre-push"]
        assert check_git_hooks(repo) == []


def test_doctor_reports_a_retired_dispatcher(tmp_path: Path) -> None:
    # A repo enabled before post-checkout was retired still runs biff's old
    # dispatcher on every checkout; the call fails silently, so only doctor can
    # tell the user, and it must name the hook and the command that fixes it.
    repo = _make_repo(tmp_path)
    deploy_git_hooks(repo)
    (_hooks_dir(repo) / "post-checkout").write_text(
        f"#!/bin/sh\n{_RETIRED_POST_CHECKOUT_BLOCK}"
    )
    with (
        patch("biff.commands.doctor.find_git_root", return_value=repo),
        patch("biff.commands.enablement_artifacts.is_enabled", return_value=True),
    ):
        result = _check_git_hooks(GitCheckoutDeployments())
    assert result.passed is False
    assert "post-checkout (retired)" in result.message
    assert "biff enable --scope project" in result.message


def test_current_and_retired_hooks_share_no_name() -> None:
    # A name in both lists would be deployed and then stripped by one enable,
    # and doctor would call it both missing and retired.
    assert not set(GIT_HOOKS) & set(_RETIRED_GIT_HOOKS)


# ── _has_biff_block / _remove_biff_block ──────────────────────────


class TestBlockHelpers:
    """Block detection and removal helpers."""

    def test_has_biff_block_true(self) -> None:
        content = f"#!/bin/sh\n{_MARKER_START}\ncmd\n{_MARKER_END}\n"
        assert _has_biff_block(content) is True

    def test_has_biff_block_false(self) -> None:
        assert _has_biff_block("#!/bin/sh\necho hello\n") is False

    def test_remove_biff_block(self) -> None:
        content = (
            f"#!/bin/sh\necho before\n{_MARKER_START}\ncmd\n{_MARKER_END}\necho after\n"
        )
        result = _remove_biff_block(content)
        assert "echo before" in result
        assert "echo after" in result
        assert _MARKER_START not in result
        assert "cmd" not in result

    def test_remove_unterminated_block_refuses(self) -> None:
        content = f"#!/bin/sh\n{_MARKER_START}\ncmd\nmine\n"
        with pytest.raises(_UneditableHookError, match="no end marker"):
            _remove_biff_block(content)

    def test_remove_no_block(self) -> None:
        content = "#!/bin/sh\necho hello\n"
        assert _remove_biff_block(content) == content


# ── ensure_real_dir (shared parent-symlink guard) ─────────────────


class TestEnsureRealDir:
    """The shared guard that stops symlinked parents redirecting writes.

    Takes a trusted ``base`` (existing, possibly symlink-traversing — outside
    our control) and only validates/creates components strictly below it.
    """

    def test_creates_nested_dirs(self, tmp_path: Path) -> None:

        target = tmp_path / "a" / "b" / "c"
        ensure_real_dir(tmp_path, target)
        assert target.is_dir()

    def test_idempotent_on_existing_dir(self, tmp_path: Path) -> None:

        # base == target: no components below base, so a no-op.
        ensure_real_dir(tmp_path, tmp_path)
        assert tmp_path.is_dir()

    def test_replaces_symlinked_component_no_escape(self, tmp_path: Path) -> None:

        outside = tmp_path / "outside"
        outside.mkdir()
        base = tmp_path / "base"
        base.mkdir()
        (base / "link").symlink_to(outside, target_is_directory=True)

        ensure_real_dir(base, base / "link" / "inner")

        assert not (base / "link").is_symlink()
        assert (base / "link" / "inner").is_dir()
        # The symlink target never received the new child.
        assert not (outside / "inner").exists()

    def test_no_fail_open_when_symlinked_path_already_resolves(
        self, tmp_path: Path
    ) -> None:
        """The fail-open regression: an intermediate symlink whose target
        ALREADY contains the remaining path must still be replaced.

        An ``exists()`` short-circuit would follow the symlink (the full nested
        path resolves) and never inspect it, letting a later write escape. The
        guard walks every component below base with a real parent chain, so it
        catches and replaces the symlinked component regardless.
        """

        base = tmp_path / "base"
        base.mkdir()
        outside = tmp_path / "outside"
        (outside / "inner").mkdir(parents=True)  # target already has the child
        (base / "link").symlink_to(outside, target_is_directory=True)

        # base/link/inner resolves (through the symlink) to an existing dir.
        assert (base / "link" / "inner").is_dir()

        ensure_real_dir(base, base / "link" / "inner")

        # The symlink was replaced with a real, empty dir chain inside base.
        assert not (base / "link").is_symlink()
        assert (base / "link" / "inner").is_dir()
        # The escape target is untouched (its pre-existing child stays put,
        # and nothing new was written through the link).
        assert (outside / "inner").is_dir()
        assert not (base / "link" / "inner").is_symlink()

    def test_raises_on_non_directory_component(self, tmp_path: Path) -> None:

        (tmp_path / "afile").write_text("x")
        with pytest.raises((NotADirectoryError, FileExistsError)):
            ensure_real_dir(tmp_path, tmp_path / "afile" / "child")
