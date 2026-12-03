"""Tests for ``ProjectPermissions``: biff's allow rules, repo-level only."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from biff.plugins.claude_code.claude_permissions import BIFF_RULES, ProjectPermissions
from biff.plugins.claude_code.permission_change import PermissionChange


def _settings(root: Path) -> Path:
    return root / ".claude" / "settings.json"


def _write(root: Path, data: object) -> None:
    path = _settings(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _tier(root: Path, tier: str) -> list[str]:
    data = json.loads(_settings(root).read_text())
    rules: list[str] = data["permissions"][tier]
    return rules


def _allow(root: Path) -> list[str]:
    return _tier(root, "allow")


_ALLOW = BIFF_RULES["allow"]
_ASK = BIFF_RULES["ask"]
_ALL = (*_ALLOW, *_ASK)
_VERBS = (
    "install",
    "uninstall",
    "install-statusline",
    "uninstall-statusline",
    "enable",
    "disable",
    "mcp",
    "hook",
)


def _asks(command: str) -> bool:
    """Mirror Claude Code's Bash glob: ``*`` is any text, ``:*`` is `` *``.

    A trailing wildcard that is the rule's only ``*`` also matches the bare
    command, so ``biff V:*`` matches ``biff V``.
    """
    for rule in _ASK:
        pattern = rule.removeprefix("Bash(").removesuffix(")")
        if pattern.endswith(":*"):
            pattern = pattern.removesuffix(":*") + " *"
            if pattern.count("*") == 1 and command == pattern.removesuffix(" *"):
                return True
        if re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), command):
            return True
    return False


class TestGrant:
    def test_creates_settings_with_every_rule(self, tmp_path: Path) -> None:
        change = ProjectPermissions(tmp_path).grant()
        assert change == PermissionChange(changed=_ALL)
        assert _allow(tmp_path) == sorted(_ALLOW)
        assert _tier(tmp_path, "ask") == sorted(_ASK)

    def test_keeps_other_settings_and_rules(self, tmp_path: Path) -> None:
        _write(tmp_path, {"env": {"A": "1"}, "permissions": {"allow": ["Read"]}})
        ProjectPermissions(tmp_path).grant()
        data = json.loads(_settings(tmp_path).read_text())
        assert data["env"] == {"A": "1"}
        assert data["permissions"]["allow"] == [
            "Bash(biff:*)",
            "Read",
            *sorted(_ALLOW[1:]),
        ]

    def test_adds_only_missing_rules(self, tmp_path: Path) -> None:
        _write(tmp_path, {"permissions": {"allow": [_ALLOW[0]], "ask": [_ASK[0]]}})
        change = ProjectPermissions(tmp_path).grant()
        assert change.changed == (*_ALLOW[1:], *_ASK[1:])

    def test_noop_does_not_rewrite(self, tmp_path: Path) -> None:
        ProjectPermissions(tmp_path).grant()
        before = _settings(tmp_path).stat().st_mtime_ns
        assert ProjectPermissions(tmp_path).grant() == PermissionChange()
        assert _settings(tmp_path).stat().st_mtime_ns == before

    def test_never_grants_dev_rules(self, tmp_path: Path) -> None:
        ProjectPermissions(tmp_path).grant()
        assert not [rule for rule in _ALL if "biff-dev" in rule]

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            ("{not json", "not valid JSON"),
            ("[]", "not a JSON object"),
            ('{"permissions": []}', "'permissions' is not an object"),
            ('{"permissions": {"allow": "x"}}', "'permissions.allow' is not a list"),
        ],
    )
    def test_refuses_malformed_settings(
        self, tmp_path: Path, content: str, reason: str
    ) -> None:
        _settings(tmp_path).parent.mkdir()
        _settings(tmp_path).write_text(content)
        change = ProjectPermissions(tmp_path).grant()
        assert reason in change.error
        assert _settings(tmp_path).read_text() == content

    def test_refuses_symlinked_settings_file(self, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere.json"
        target.write_text("{}")
        (tmp_path / ".claude").mkdir()
        _settings(tmp_path).symlink_to(target)
        change = ProjectPermissions(tmp_path).grant()
        assert "symlink" in change.error
        assert target.read_text() == "{}"

    def test_refuses_symlinked_claude_dir(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".claude").symlink_to(outside)
        change = ProjectPermissions(repo).grant()
        assert "symlink" in change.error
        assert list(outside.iterdir()) == []

    def test_refuses_home_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        change = ProjectPermissions(tmp_path).grant()
        assert "home directory" in change.error
        assert not (tmp_path / ".claude").exists()

    def test_lines_report_each_rule(self, tmp_path: Path) -> None:
        lines = ProjectPermissions(tmp_path).grant().lines("added to")
        assert lines == [
            f"Permission added to .claude/settings.json: {rule}" for rule in _ALL
        ]

    def test_refusal_carries_its_fix(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text("not json{{")
        change = ProjectPermissions(tmp_path).grant()
        assert change.fix == "Fix .claude/settings.json"

    def test_each_surface_is_allowed_broadly(self) -> None:
        assert _ALLOW == ("Bash(biff:*)", "mcp__plugin_biff_tty__*", "Skill(biff:*)")

    def test_mutating_verbs_are_ask_carve_outs(self) -> None:
        for verb in ("install", "uninstall", "install-statusline", "enable", "disable"):
            assert f"Bash(biff {verb}:*)" in _ASK
        assert "Bash(biff who:*)" not in _ASK
        assert all(rule.startswith("Bash(biff ") for rule in _ASK)

    @pytest.mark.parametrize("verb", _VERBS)
    @pytest.mark.parametrize("form", ["biff {v}", "biff {v} x"])
    def test_mutating_verb_asks_bare_and_with_args(self, verb: str, form: str) -> None:
        assert _asks(form.format(v=verb))

    @pytest.mark.parametrize("verb", _VERBS)
    @pytest.mark.parametrize("form", ["biff --quiet {v}", "biff --quiet {v} x"])
    def test_global_flag_before_the_verb_does_not_ask(
        self, verb: str, form: str
    ) -> None:
        # No glob can tell a flag from a subcommand whose message names a verb.
        assert not _asks(form.format(v=verb))

    def test_no_ask_rule_has_a_wildcard_before_the_verb(self) -> None:
        assert not [r for r in _ASK if "*" in r.removesuffix(":*)")]

    def test_flagged_message_naming_a_verb_does_not_ask(self) -> None:
        assert not _asks("biff --quiet wall enable")

    @pytest.mark.parametrize(
        "command",
        [
            "biff --version",
            "biff --help",
            "biff --install-completion",
            "biff --show-completion",
        ],
    )
    def test_read_only_flag_commands_do_not_ask(self, command: str) -> None:
        assert not _asks(command)

    @pytest.mark.parametrize(
        "command",
        [
            "biff wall enable",
            "biff plan hook",
            "biff write user:tty disable",
            'biff wall "please enable it"',
        ],
    )
    def test_message_text_naming_a_verb_does_not_ask(self, command: str) -> None:
        assert not _asks(command)

    def test_no_catch_all_flag_rule(self) -> None:
        assert "Bash(biff -*)" not in _ASK


class TestLegacyAskRule:
    """A repo enabled by an older biff holds ``Bash(biff -*)``, which we own."""

    def _seed(self, root: Path) -> None:
        _write(
            root,
            {"permissions": {"ask": ["Bash(ls:*)", "Bash(biff -*)", *_ASK]}},
        )

    def test_grant_removes_it(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).grant()
        assert "Bash(biff -*)" not in _tier(tmp_path, "ask")

    def test_grant_keeps_unrelated_rules(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).grant()
        assert "Bash(ls:*)" in _tier(tmp_path, "ask")

    def test_revoke_removes_it(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).revoke()
        assert _tier(tmp_path, "ask") == ["Bash(ls:*)"]

    def test_revoke_reports_it(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        assert "Bash(biff -*)" in ProjectPermissions(tmp_path).revoke().changed

    def test_revoke_of_a_subset_leaves_it(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).revoke((_ASK[0],))
        assert "Bash(biff -*)" in _tier(tmp_path, "ask")


class TestStaleServeRules:
    """A repo enabled when ``biff serve`` existed holds its ask rules, which we own."""

    _STALE = ("Bash(biff serve)", "Bash(biff serve:*)")

    def _seed(self, root: Path) -> None:
        _write(
            root,
            {"permissions": {"ask": ["Bash(ls:*)", *self._STALE, *_ASK]}},
        )

    def test_grant_removes_them(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).grant()
        assert not set(self._STALE) & set(_tier(tmp_path, "ask"))

    def test_grant_keeps_unrelated_rules(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).grant()
        assert "Bash(ls:*)" in _tier(tmp_path, "ask")

    def test_revoke_removes_them(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        ProjectPermissions(tmp_path).revoke()
        assert _tier(tmp_path, "ask") == ["Bash(ls:*)"]

    def test_grant_reports_each_rule_it_removed(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        change = ProjectPermissions(tmp_path).grant()
        assert change.stripped == tuple(("settings.json", r) for r in self._STALE)

    def test_grant_keeps_and_does_not_report_a_user_serve_rule(
        self, tmp_path: Path
    ) -> None:
        mine = "Bash(biff serve --port 9000)"
        _write(tmp_path, {"permissions": {"ask": [mine, *self._STALE]}})
        change = ProjectPermissions(tmp_path).grant()
        assert mine in _tier(tmp_path, "ask")
        assert mine not in [rule for _, rule in change.stripped]

    def test_removal_only_upgrade_rewrites_the_file(self, tmp_path: Path) -> None:
        # Every current rule is present, so the stale rules are the only change.
        _write(
            tmp_path,
            {
                "permissions": {
                    "allow": [*_ALLOW],
                    "ask": ["Bash(ls:*)", *self._STALE, *_ASK],
                }
            },
        )
        change = ProjectPermissions(tmp_path).grant()
        assert change.changed == ()
        assert _tier(tmp_path, "ask") == ["Bash(ls:*)", *_ASK]

    def test_second_grant_after_a_removal_only_upgrade_is_a_noop(
        self, tmp_path: Path
    ) -> None:
        _write(
            tmp_path,
            {"permissions": {"allow": [*_ALLOW], "ask": [*self._STALE, *_ASK]}},
        )
        ProjectPermissions(tmp_path).grant()
        before = _settings(tmp_path).read_bytes()
        again = ProjectPermissions(tmp_path).grant()
        assert (again, _settings(tmp_path).read_bytes()) == (PermissionChange(), before)

    def test_a_duplicated_stale_rule_is_reported_once(self, tmp_path: Path) -> None:
        _write(tmp_path, {"permissions": {"ask": [*self._STALE, self._STALE[0]]}})
        change = ProjectPermissions(tmp_path).grant()
        assert [r for _, r in change.stripped].count(self._STALE[0]) == 1
        assert not set(self._STALE) & set(_tier(tmp_path, "ask"))

    def test_strip_legacy_adds_nothing_and_creates_nothing(
        self, tmp_path: Path
    ) -> None:
        change = ProjectPermissions(tmp_path, local=True).strip_legacy()
        assert (change.changed, change.stripped, change.error) == ((), (), "")
        assert not (tmp_path / ".claude").exists()

    def test_legacy_rules_reads_without_writing(self, tmp_path: Path) -> None:
        self._seed(tmp_path)
        before = _settings(tmp_path).read_bytes()
        found = ProjectPermissions(tmp_path).legacy_rules()
        assert (found, _settings(tmp_path).read_bytes()) == (self._STALE, before)

    def test_the_rule_set_no_longer_asks_for_serve(self) -> None:
        assert not set(self._STALE) & set(_ASK)


class TestRevoke:
    def test_removes_exactly_biff_rules(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                "permissions": {
                    "allow": ["Read", *_ALLOW, "Bash(x)"],
                    "ask": [*_ASK, "Z"],
                }
            },
        )
        change = ProjectPermissions(tmp_path).revoke()
        assert change.changed == _ALL
        assert _allow(tmp_path) == ["Read", "Bash(x)"]
        assert _tier(tmp_path, "ask") == ["Z"]

    def test_adds_no_tier_the_file_lacks(self, tmp_path: Path) -> None:
        _write(tmp_path, {"permissions": {"allow": ["Read", *_ALLOW]}})
        assert ProjectPermissions(tmp_path).revoke().changed == _ALLOW
        data = json.loads(_settings(tmp_path).read_text())
        assert data == {"permissions": {"allow": ["Read"]}}

    def test_absent_settings_creates_nothing(self, tmp_path: Path) -> None:
        assert ProjectPermissions(tmp_path).revoke() == PermissionChange()
        assert not (tmp_path / ".claude").exists()

    def test_lines_empty_when_unchanged(self, tmp_path: Path) -> None:
        assert ProjectPermissions(tmp_path).revoke().lines("removed from") == []

    def test_revoke_subset_leaves_other_rules(self, tmp_path: Path) -> None:
        _write(tmp_path, {"permissions": {"allow": list(_ALLOW), "ask": list(_ASK)}})
        change = ProjectPermissions(tmp_path).revoke((_ALLOW[0], _ASK[0]))
        assert change.changed == (_ALLOW[0], _ASK[0])
        assert _allow(tmp_path) == list(_ALLOW[1:])
        assert _tier(tmp_path, "ask") == list(_ASK[1:])

    def test_revoke_accepts_an_iterator(self, tmp_path: Path) -> None:
        _write(tmp_path, {"permissions": {"allow": list(_ALLOW)}})
        change = ProjectPermissions(tmp_path).revoke(iter(_ALLOW[:2]))
        assert change.changed == _ALLOW[:2]
        assert _allow(tmp_path) == list(_ALLOW[2:])

    def test_revoke_nothing_writes_nothing(self, tmp_path: Path) -> None:
        assert ProjectPermissions(tmp_path).revoke(()) == PermissionChange()
        assert not (tmp_path / ".claude").exists()


class TestHardening:
    def test_refuses_invalid_utf8(self, tmp_path: Path) -> None:
        _settings(tmp_path).parent.mkdir()
        _settings(tmp_path).write_bytes(b"\xff\xfe{}")
        change = ProjectPermissions(tmp_path).grant()
        assert "not valid UTF-8" in change.error

    def test_does_not_follow_symlinked_lock(self, tmp_path: Path) -> None:
        victim = tmp_path / "victim.txt"
        victim.write_text("keep me")
        (tmp_path / ".claude").mkdir()
        lock = tmp_path / ".claude" / ".settings.json.punt-import.lock"
        lock.symlink_to(victim)
        change = ProjectPermissions(tmp_path).grant()
        assert change.error
        assert victim.read_text() == "keep me"

    def test_refuses_non_regular_settings(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        os.mkfifo(_settings(tmp_path))
        change = ProjectPermissions(tmp_path).grant()
        assert "not a regular file" in change.error

    def test_refusal_creates_no_lock(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        _settings(tmp_path).write_text("{not json")
        assert ProjectPermissions(tmp_path).grant().error
        assert sorted(p.name for p in (tmp_path / ".claude").iterdir()) == [
            "settings.json"
        ]

    def test_lock_is_not_truncated(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        lock = tmp_path / ".claude" / ".settings.json.punt-import.lock"
        lock.write_text("held by another tool")
        assert not ProjectPermissions(tmp_path).grant().error
        assert lock.read_text() == "held by another tool"

    def test_swapped_claude_dir_cannot_redirect_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``.claude`` swapped for a symlink after it is opened: the write stays put.

        Every step is relative to the pinned directory descriptor, so the
        settings land in the directory that was opened, never the link target.
        """
        repo = tmp_path / "repo"
        (repo / ".claude").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        moved = tmp_path / "moved"
        real_read = ProjectPermissions._read

        def swap_then_read(dir_fd: int, settings: str) -> tuple[dict[str, object], int]:
            if not moved.exists():
                (repo / ".claude").rename(moved)
                (repo / ".claude").symlink_to(outside, target_is_directory=True)
            return real_read(dir_fd, settings)

        monkeypatch.setattr(ProjectPermissions, "_read", staticmethod(swap_then_read))
        change = ProjectPermissions(repo).grant()
        assert change.changed == _ALL
        assert list(outside.iterdir()) == []
        allow = json.loads((moved / "settings.json").read_text())["permissions"]
        assert allow["allow"] == sorted(_ALLOW)


def _open_fds() -> int:
    # Linux exposes the table at /proc/self/fd; macOS has no /proc, only /dev/fd.
    fd_dir = Path("/proc/self/fd")
    if not fd_dir.is_dir():
        fd_dir = Path("/dev/fd")
    return sum(1 for _ in fd_dir.iterdir())


class TestLegacyRulesLookup:
    @pytest.mark.parametrize("has_claude_dir", [False, True])
    def test_repeated_lookups_leak_no_descriptor(
        self, tmp_path: Path, has_claude_dir: bool
    ) -> None:
        # No settings file, with and without a .claude directory.
        if has_claude_dir:
            (tmp_path / ".claude").mkdir()
        permissions = ProjectPermissions(tmp_path)
        permissions.legacy_rules()
        before = _open_fds()
        for _ in range(50):
            assert permissions.legacy_rules() == ()
        assert _open_fds() == before

    def test_a_malformed_tier_is_an_error_not_an_empty_answer(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path, {"permissions": {"ask": "not a list"}})
        with pytest.raises(ValueError, match="not a list"):
            ProjectPermissions(tmp_path).legacy_rules()
