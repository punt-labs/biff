"""Structural checks on ``plugin/hooks/hooks.json``.

Not behavioral coverage of any handler -- just the wiring contract: every
hook event's ``command`` names a script that actually exists in
``plugin/hooks/`` and is executable, so a missing or non-executable
dispatcher fails loudly here rather than silently no-op'ing under Claude
Code.

``${CLAUDE_PLUGIN_ROOT}`` is the ``plugin/`` directory -- the subtree the
marketplace's ``git-subdir`` source checks out -- so the prefix below stays
plugin-root-relative while the repo-relative directory gains ``plugin/``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import cast

_HOOKS_DIR = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
_HOOKS_JSON = _HOOKS_DIR / "hooks.json"

_PREFIX = "${CLAUDE_PLUGIN_ROOT}/hooks/"


def _load_events() -> dict[str, list[dict[str, object]]]:
    """Parse ``hooks.json`` and return its top-level ``hooks`` mapping."""
    data = cast("dict[str, object]", json.loads(_HOOKS_JSON.read_text()))
    events = data["hooks"]
    assert isinstance(events, dict)
    return cast("dict[str, list[dict[str, object]]]", events)


def _commands_for(events: dict[str, list[dict[str, object]]], event: str) -> list[str]:
    """Every ``command`` string registered for one hook *event*."""
    commands: list[str] = []
    for matcher_entry in events[event]:
        hooks = cast("list[dict[str, object]]", matcher_entry["hooks"])
        for hook in hooks:
            command = hook["command"]
            assert isinstance(command, str)
            commands.append(command)
    return commands


def _all_commands(events: dict[str, list[dict[str, object]]]) -> list[str]:
    """Every ``command`` string across every registered event."""
    return [cmd for event in events for cmd in _commands_for(events, event)]


class TestHooksJsonWiring:
    """Every dispatcher hooks.json names must exist and be executable."""

    def test_valid_json(self) -> None:
        _load_events()  # raises on parse failure

    def test_every_referenced_script_exists_and_is_executable(self) -> None:
        events = _load_events()
        for command in _all_commands(events):
            script = _HOOKS_DIR / command.replace(_PREFIX, "")
            assert script.is_file(), f"hooks.json references missing script: {script}"
            assert os.access(script, os.X_OK), f"script is not executable: {script}"

    def test_sessionstart_bootstraps_commands_silently_while_off(
        self, tmp_path: Path
    ) -> None:
        plugin = tmp_path / "plugin"
        shutil.copytree(_HOOKS_DIR.parent, plugin)
        manifest = plugin / ".claude-plugin" / "plugin.json"
        data = json.loads(manifest.read_text())
        data["name"] = "biff"
        manifest.write_text(json.dumps(data))
        result = subprocess.run(
            [str(plugin / "hooks" / "session-start.sh")],
            cwd=tmp_path,
            env={**os.environ, "HOME": str(tmp_path)},
            capture_output=True,
            check=True,
        )
        assert result.stdout == b""
        assert (tmp_path / ".claude" / "commands" / "biff.md").is_file()


# Scripts that open the engine session (``cc_session_start`` /
# ``cc_session_resume``). The no-matcher ``session-start.sh`` only does
# first-run setup and never opens a session, so it does not count.
_SESSION_OPEN_SCRIPTS = frozenset({"session-init.sh", "session-resume.sh"})


def _sessionstart_matcher_scripts() -> list[tuple[str, list[str]]]:
    """Return ``(matcher, [script basename, ...])`` for each SessionStart entry.

    A missing ``matcher`` key is the catch-all entry; it is reported as the
    empty string so the caller can tell it apart from a named matcher.
    """
    events = _load_events()
    out: list[tuple[str, list[str]]] = []
    for entry in events["SessionStart"]:
        matcher = entry.get("matcher", "")
        assert isinstance(matcher, str)
        hooks = cast("list[dict[str, object]]", entry["hooks"])
        scripts: list[str] = []
        for hook in hooks:
            command = hook["command"]
            assert isinstance(command, str)
            scripts.append(command.rsplit("/", maxsplit=1)[-1])
        out.append((matcher, scripts))
    return out


class TestSessionStartClearReopens:
    """``/clear`` must re-open the engine session.

    After ``/clear`` Claude Code emits ``SessionStart`` with
    ``source=clear`` and a *new* ``session_id``.  Unless a matcher routes
    ``clear`` to a session-opening dispatcher, the relay row, unread file
    and handle stay keyed by the old ``session_id`` while every tool call
    arrives under the new one.
    """

    def test_clear_routed_to_a_session_opening_script(self) -> None:
        routed = [
            script
            for matcher, scripts in _sessionstart_matcher_scripts()
            if "clear" in matcher.split("|")
            for script in scripts
        ]
        assert routed, (
            "no SessionStart matcher routes source=clear; the session is "
            "never re-opened after /clear"
        )
        assert _SESSION_OPEN_SCRIPTS.intersection(routed), (
            "source=clear is matched but not by a session-opening dispatcher "
            f"(need one of {sorted(_SESSION_OPEN_SCRIPTS)}; got {routed})"
        )


class TestCallerStampingHook:
    """The PreToolUse stamping hook is registered for biff's own tools."""

    def test_registered_with_the_documented_matcher(self) -> None:
        from biff.caller_stamp import BIFF_TOOL_RE

        events = _load_events()["PreToolUse"]
        entries = [e for e in events if e.get("matcher") == BIFF_TOOL_RE.pattern]
        assert len(entries) == 1
        hooks = cast("list[dict[str, object]]", entries[0]["hooks"])
        assert [h["command"] for h in hooks] == [f"{_PREFIX}pre-tool-stamp.sh"]

    def test_matcher_covers_every_registration_name(self) -> None:
        from biff.caller_stamp import BIFF_TOOL_RE

        for name in (
            "mcp__plugin_biff_tty__who",
            "mcp__plugin_biff-dev_tty__who",
            "mcp__tty__who",
        ):
            assert BIFF_TOOL_RE.fullmatch(name)

    def test_script_honors_the_org_kill_switch(self) -> None:
        text = (_HOOKS_DIR / "pre-tool-stamp.sh").read_text()
        assert '[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0' in text.splitlines()[1]

    def test_script_dispatches_to_the_stamping_event(self) -> None:
        text = (_HOOKS_DIR / "pre-tool-stamp.sh").read_text()
        assert "biff-hook claude-code pre-tool-stamp" in text

    def test_script_does_not_swallow_a_hook_failure(self) -> None:
        text = (_HOOKS_DIR / "pre-tool-stamp.sh").read_text()
        assert "|| true" not in text

    def test_script_leaves_durable_logging_to_the_hook(self) -> None:
        text = (_HOOKS_DIR / "pre-tool-stamp.sh").read_text()
        assert "hook-errors.log" not in text


_DENY = '{"hookSpecificOutput": {"permissionDecision": "deny"}}'


class TestEditGateKillSwitch:
    """The edit gate honors ``~/.punt-hooks-kill`` like every other punt hook.

    Runs the real ``pre-tool-gate.sh`` in an enabled repo with an active biff
    session, against a stub ``biff-hook`` that always denies, so the only thing
    that can silence the deny is the kill file.
    """

    def _run_gate(self, tmp_path: Path, *, killed: bool) -> str:
        home = tmp_path / "home"
        (home / ".punt-labs" / "biff" / "active").mkdir(parents=True)
        (home / ".punt-labs" / "biff" / "active" / "session").write_text("")
        if killed:
            (home / ".punt-hooks-kill").write_text("")
        repo = tmp_path / "repo"
        (repo / ".punt-labs" / "biff").mkdir(parents=True)
        (repo / ".punt-labs" / "biff" / "enabled").write_text("")
        git = shutil.which("git")
        assert git is not None
        subprocess.run([git, "init", "-q", str(repo)], check=True)
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "biff-hook"
        stub.write_text(f"#!/usr/bin/env bash\necho '{_DENY}'\n")
        stub.chmod(0o755)
        env = {
            "HOME": str(home),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        }
        bash = shutil.which("bash")
        assert bash is not None
        result = subprocess.run(
            [bash, str(_HOOKS_DIR / "pre-tool-gate.sh")],
            cwd=repo,
            env=env,
            input="{}",
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout

    def test_gate_denies_without_the_kill_file(self, tmp_path: Path) -> None:
        assert _DENY in self._run_gate(tmp_path, killed=False)

    def test_kill_file_silences_the_gate(self, tmp_path: Path) -> None:
        assert self._run_gate(tmp_path, killed=True) == ""
