"""Tests for biff doctor diagnostics."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from biff.checkout_deployments import GitCheckoutDeployments
from biff.doctor import (
    BIFF_COMMANDS,
    Diagnostics,
    _check_biff_file,
    _check_gh_cli,
    _check_git_hooks,
    _check_plugin_installed,
    _check_relay,
    _check_user_commands,
    _test_nats_connection,
)
from biff.models import RelayAuth
from biff.plugins.contract import CheckResult
from tests._deployed_registry import deployed_registry

_ON = True
_OFF = False

_S3_BEARER = "s3cret-token"
_ENV_BEARER = "env-token"


def _relay_dir(repo: Path) -> Path:
    """Return the local relay directory inside *repo*'s private zone."""
    return repo.resolve() / ".punt-labs" / "local" / "biff" / "relay"


# -- Individual checks -------------------------------------------------------


class TestCheckGhCli:
    @patch("biff.doctor.shutil.which", return_value=None)
    def test_not_installed(self, _mock: object) -> None:
        result = _check_gh_cli()
        assert not result.passed
        assert not result.required
        assert "not found" in result.message

    @patch("biff.doctor.subprocess.run")
    @patch("biff.doctor.shutil.which", return_value="/usr/bin/gh")
    def test_not_authenticated(self, _which: object, mock_run: object) -> None:
        mock_run.return_value.returncode = 1  # type: ignore[attr-defined]
        result = _check_gh_cli()
        assert not result.passed
        assert not result.required
        assert "not authenticated" in result.message

    @patch("biff.doctor.subprocess.run")
    @patch("biff.doctor.shutil.which", return_value="/usr/bin/gh")
    def test_authenticated(self, _which: object, mock_run: object) -> None:
        mock_run.return_value.returncode = 0  # type: ignore[attr-defined]
        result = _check_gh_cli()
        assert result.passed


class TestCheckPluginInstalled:
    def test_installed(self, tmp_path: Path) -> None:
        plugins_dir = tmp_path / ".claude" / "plugins"
        plugins_dir.mkdir(parents=True)
        (plugins_dir / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"biff@punt-labs": [{"scope": "user"}]}})
        )
        with patch("biff.doctor.Path.home", return_value=tmp_path):
            result = _check_plugin_installed()
        assert result.passed

    def test_not_installed_no_file(self, tmp_path: Path) -> None:
        with patch("biff.doctor.Path.home", return_value=tmp_path):
            result = _check_plugin_installed()
        assert not result.passed

    def test_not_installed_missing_entry(self, tmp_path: Path) -> None:
        plugins_dir = tmp_path / ".claude" / "plugins"
        plugins_dir.mkdir(parents=True)
        (plugins_dir / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"other@local": [{}]}})
        )
        with patch("biff.doctor.Path.home", return_value=tmp_path):
            result = _check_plugin_installed()
        assert not result.passed
        # a well-formed registry without biff is "not installed", not unreadable
        assert "not installed" in result.message

    def test_malformed_registry_reports_unreadable(self, tmp_path: Path) -> None:
        plugins_dir = tmp_path / ".claude" / "plugins"
        plugins_dir.mkdir(parents=True)
        # valid JSON, wrong shape: plugins is a list, not an object
        (plugins_dir / "installed_plugins.json").write_text(json.dumps({"plugins": []}))
        with patch("biff.doctor.Path.home", return_value=tmp_path):
            result = _check_plugin_installed()
        assert not result.passed
        assert "could not read" in result.message

    def test_empty_entry_list_is_not_installed(self, tmp_path: Path) -> None:
        plugins_dir = tmp_path / ".claude" / "plugins"
        plugins_dir.mkdir(parents=True)
        (plugins_dir / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"biff@punt-labs": []}})
        )
        with patch("biff.doctor.Path.home", return_value=tmp_path):
            result = _check_plugin_installed()
        assert not result.passed
        assert "not installed" in result.message


class TestCheckUserCommands:
    def test_all_deployed(self, tmp_path: Path) -> None:
        for name in BIFF_COMMANDS:
            (tmp_path / name).write_text("test")
        result = _check_user_commands(tmp_path)
        assert result.passed
        assert not result.required

    def test_missing_when_absent(self, tmp_path: Path) -> None:
        result = _check_user_commands(tmp_path)
        assert not result.passed
        assert not result.required
        assert "missing" in result.message


class TestCheckBiffFile:
    @patch("biff.doctor.find_git_root", return_value=None)
    def test_no_git_repo(self, _mock: object) -> None:
        result = _check_biff_file(GitCheckoutDeployments())
        assert not result.passed
        assert not result.required

    def test_config_yaml_exists(self, tmp_path: Path) -> None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.yaml").write_text("relay:\n  url: tls://example\n")
        with patch("biff.doctor.find_git_root", return_value=tmp_path):
            result = _check_biff_file(GitCheckoutDeployments())
        assert result.passed

    def test_zero_config_passes(self, tmp_path: Path) -> None:
        """No config.yaml still passes -- zero-config is valid."""
        with patch("biff.doctor.find_git_root", return_value=tmp_path):
            result = _check_biff_file(GitCheckoutDeployments())
        assert result.passed
        assert "zero-config" in result.message


class TestCheckGitHooks:
    """Doctor's git-hooks guidance points at ``biff enable`` — the verb that
    deploys this clone's hooks (a repo-level action; ``install`` is machine
    scope only)."""

    def test_missing_hooks_directs_to_enable(self, tmp_path: Path) -> None:
        # Enabled repo (marker present) but no hooks deployed for this clone.
        with (
            patch("biff.doctor.find_git_root", return_value=tmp_path),
            patch("biff.checkout_deployments.is_enabled", return_value=True),
        ):
            result = _check_git_hooks(GitCheckoutDeployments())
        assert result.passed is False
        assert "biff enable --scope project" in result.message
        # Hooks come from enable, the repo-level verb — not from machine-scope install.
        assert "biff install" not in result.message

    def test_skipped_when_not_enabled(self, tmp_path: Path) -> None:
        with (
            patch("biff.doctor.find_git_root", return_value=tmp_path),
            patch("biff.checkout_deployments.is_enabled", return_value=False),
        ):
            result = _check_git_hooks(GitCheckoutDeployments())
        assert result.passed is True
        assert "skipped" in result.message


class TestResolveRelayConfig:
    def test_defaults_to_local_relay(self) -> None:
        url, auth, tls_handshake_first = GitCheckoutDeployments().resolve_relay_config(
            None
        )
        assert url is None
        assert auth is None
        assert tls_handshake_first is False

    def test_uses_yaml_config(self, tmp_path: Path) -> None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.yaml").write_text(
            "relay:\n  url: nats://custom:4222\n  auth:\n    token: s3cret\n"
        )
        url, auth, tls_handshake_first = GitCheckoutDeployments().resolve_relay_config(
            tmp_path
        )
        assert url == "nats://custom:4222"
        assert auth is not None
        expected = "s3cret"
        assert auth.token == expected
        assert tls_handshake_first is False

    def test_reads_tls_handshake_first(self, tmp_path: Path) -> None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.yaml").write_text(
            "relay:\n"
            "  url: tls://relay.example.com:4222\n"
            "  auth:\n    token: s3cret\n"
            "  tls_handshake_first: true\n"
        )
        _url, _auth, tls_handshake_first = (
            GitCheckoutDeployments().resolve_relay_config(tmp_path)
        )
        assert tls_handshake_first is True

    def test_env_var_reaches_doctor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`biff doctor` must report the same relay env overrides send `wall` to.

        Regression coverage for the "second, independent relay-config
        reader" failure class docs/design/relay-env-overrides.md Sec 1 flags --
        The checkout deployments delegate to `biff.config.resolve_relay_config`,
        the same chain `_load_base_config` uses.
        """
        (tmp_path / ".git").mkdir()
        monkeypatch.setenv("BIFF_RELAY_URL", "tls://from-env:4222")
        monkeypatch.setenv("BIFF_RELAY_TOKEN", "env-token")
        url, auth, _tls_handshake_first = GitCheckoutDeployments().resolve_relay_config(
            tmp_path
        )
        assert url == "tls://from-env:4222"
        assert auth == RelayAuth(token=_ENV_BEARER)


class TestCheckRelay:
    @pytest.fixture
    def local_repo(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        return repo

    def test_local_relay_reports_its_directory_and_why(self, local_repo: Path) -> None:
        with patch("biff.doctor.find_git_root", return_value=local_repo):
            result = _check_relay(GitCheckoutDeployments())
        assert result.passed
        assert "local filesystem relay" in result.message
        assert str(_relay_dir(local_repo)) in result.message
        assert "main checkout" in result.message

    def test_local_relay_directory_is_probed_and_left_clean(
        self, local_repo: Path
    ) -> None:
        with patch("biff.doctor.find_git_root", return_value=local_repo):
            _check_relay(GitCheckoutDeployments())
        assert list(_relay_dir(local_repo).iterdir()) == []

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
    def test_unwritable_local_relay_directory_fails_naming_path_and_error(
        self, local_repo: Path
    ) -> None:
        punt_labs = local_repo / ".punt-labs"
        punt_labs.mkdir()
        punt_labs.chmod(0o500)
        try:
            with patch("biff.doctor.find_git_root", return_value=local_repo):
                result = _check_relay(GitCheckoutDeployments())
        finally:
            punt_labs.chmod(0o700)
        assert not result.passed
        assert str(_relay_dir(local_repo)) in result.message
        assert "Permission denied" in result.message

    def test_outside_a_repo_the_local_relay_has_no_directory(self) -> None:
        with patch("biff.doctor.find_git_root", return_value=None):
            result = _check_relay(GitCheckoutDeployments())
        assert result.passed
        assert "not in a repo" in result.message

    @patch("biff.doctor._test_nats_connection", return_value=True)
    @patch("biff.checkout_deployments.resolve_relay_config")
    def test_reachable(self, mock_config: object, _mock_conn: object) -> None:
        mock_config.return_value = ("nats://localhost:4222", None, False)  # type: ignore[attr-defined]
        result = _check_relay(GitCheckoutDeployments())
        assert result.passed

    @patch("biff.doctor._test_nats_connection", return_value=False)
    @patch("biff.checkout_deployments.resolve_relay_config")
    def test_unreachable(self, mock_config: object, _mock_conn: object) -> None:
        mock_config.return_value = ("nats://localhost:4222", None, False)  # type: ignore[attr-defined]
        result = _check_relay(GitCheckoutDeployments())
        assert not result.passed

    @patch("biff.doctor.asyncio.run", side_effect=Exception("boom"))
    @patch("biff.checkout_deployments.resolve_relay_config")
    def test_connection_error(self, mock_config: object, _mock_run: object) -> None:
        mock_config.return_value = ("nats://localhost:4222", None, False)  # type: ignore[attr-defined]
        result = _check_relay(GitCheckoutDeployments())
        assert not result.passed
        assert "connection error" in result.message
        assert "Exception: boom" in result.message

    @patch("biff.doctor._test_nats_connection", return_value=True)
    @patch("biff.checkout_deployments.resolve_relay_config")
    def test_messages_never_embed_userinfo(
        self, mock_config: object, _mock_conn: object
    ) -> None:
        """Keep credential-bearing relay URLs out of operator-facing diagnostics."""
        mock_config.return_value = (  # type: ignore[attr-defined]
            "tls://opuser:opsecret@relay.example.com:4222",
            None,
            False,
        )
        result = _check_relay(GitCheckoutDeployments())
        assert result.passed
        assert "opsecret" not in result.message
        assert "relay.example.com:4222" in result.message


class TestNatsConnectionAuthRedaction:
    """`_test_nats_connection` must never let a connect failure surface raw auth."""

    @pytest.mark.anyio()
    async def test_connect_failure_reports_unreachable_not_a_crash(self) -> None:
        auth = RelayAuth(token=_S3_BEARER)
        connect = AsyncMock(side_effect=TimeoutError("nats: timeout"))
        with (
            patch("nats.connect", connect),
            patch("biff.doctor.asyncio.sleep", AsyncMock()),
        ):
            reachable = await _test_nats_connection(
                "tls://relay.example.com:4222", auth, tls_handshake_first=False
            )
        assert reachable is False

    @pytest.mark.anyio()
    async def test_retry_attempt_still_carries_auth_kwargs(self) -> None:
        """Clearing auth_kwargs after attempt 0 must not starve the retry."""
        auth = RelayAuth(token=_S3_BEARER)
        seen_tokens: list[object] = []

        async def _fake_connect(*_args: object, **kwargs: object) -> object:
            seen_tokens.append(kwargs.get("token"))
            raise TimeoutError("nats: timeout")

        with (
            patch("nats.connect", _fake_connect),
            patch("biff.doctor.asyncio.sleep", AsyncMock()),
        ):
            reachable = await _test_nats_connection(
                "tls://relay.example.com:4222", auth, tls_handshake_first=False
            )
        assert reachable is False
        assert seen_tokens == ["s3cret-token", "s3cret-token"]


# -- Output ------------------------------------------------------------------


class TestPrintCheck:
    def test_passed_symbol(self, capsys: object) -> None:
        Diagnostics._print(CheckResult("test", _ON, "ok"))
        assert "\u2713" in capsys.readouterr().out  # type: ignore[attr-defined]

    def test_failed_required_symbol(self, capsys: object) -> None:
        Diagnostics._print(CheckResult("test", _OFF, "bad", required=True))
        assert "\u2717" in capsys.readouterr().out  # type: ignore[attr-defined]

    def test_failed_optional_symbol(self, capsys: object) -> None:
        Diagnostics._print(CheckResult("test", _OFF, "skip", required=False))
        assert "\u25cb" in capsys.readouterr().out  # type: ignore[attr-defined]


# -- Aggregator --------------------------------------------------------------


class TestCheckEnvironment:
    @patch("biff.doctor._check_biff_file")
    @patch("biff.doctor._check_relay")
    @patch("biff.doctor._check_user_commands")
    @patch("biff.doctor._check_plugin_installed")
    @patch("biff.doctor._check_gh_cli")
    def test_all_pass_returns_zero(
        self,
        mock_gh: object,
        mock_plugin: object,
        mock_ucmds: object,
        mock_relay: object,
        mock_biff: object,
    ) -> None:
        for mock in [mock_plugin, mock_relay]:
            mock.return_value = CheckResult("test", _ON, "ok")  # type: ignore[attr-defined]
        for mock in [mock_gh, mock_ucmds, mock_biff]:
            mock.return_value = CheckResult("test", _ON, "ok", required=False)  # type: ignore[attr-defined]

        assert Diagnostics(deployed_registry()).run() == 0

    @patch("biff.doctor._check_biff_file")
    @patch("biff.doctor._check_relay")
    @patch("biff.doctor._check_user_commands")
    @patch("biff.doctor._check_plugin_installed")
    @patch("biff.doctor._check_gh_cli")
    def test_required_failure_returns_one(
        self,
        mock_gh: object,
        mock_plugin: object,
        mock_ucmds: object,
        mock_relay: object,
        mock_biff: object,
    ) -> None:
        mock_plugin.return_value = CheckResult("plugin", _OFF, "missing")  # type: ignore[attr-defined]
        mock_relay.return_value = CheckResult("test", _ON, "ok")  # type: ignore[attr-defined]
        for mock in [mock_gh, mock_ucmds, mock_biff]:
            mock.return_value = CheckResult("test", _ON, "ok", required=False)  # type: ignore[attr-defined]

        assert Diagnostics(deployed_registry()).run() == 1

    @patch("biff.doctor._check_biff_file")
    @patch("biff.doctor._check_relay")
    @patch("biff.doctor._check_user_commands")
    @patch("biff.doctor._check_plugin_installed")
    @patch("biff.doctor._check_gh_cli")
    def test_optional_failure_still_passes(
        self,
        mock_gh: object,
        mock_plugin: object,
        mock_ucmds: object,
        mock_relay: object,
        mock_biff: object,
    ) -> None:
        for mock in [mock_plugin, mock_relay]:
            mock.return_value = CheckResult("test", _ON, "ok")  # type: ignore[attr-defined]
        for mock in [mock_gh, mock_ucmds, mock_biff]:
            mock.return_value = CheckResult("test", _OFF, "missing", required=False)  # type: ignore[attr-defined]

        assert Diagnostics(deployed_registry()).run() == 0


class TestDiagnosticsReport:
    """``Diagnostics.run`` prints one line per check, then a summary."""

    @staticmethod
    def _report(
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        results: tuple[CheckResult, ...],
    ) -> tuple[int, str]:

        def checks(_self: Diagnostics) -> Iterator[CheckResult]:
            return iter(results)

        monkeypatch.setattr(Diagnostics, "_checks", checks)
        code = Diagnostics(deployed_registry()).run()
        return code, capsys.readouterr().out

    def test_a_failed_required_check_is_counted_in_the_summary(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, out = self._report(
            monkeypatch,
            capsys,
            (CheckResult("a", _OFF, "bad"), CheckResult("b", _OFF, "worse")),
        )
        lines = out.splitlines()
        assert (code, lines[-1], "  ✗ a: bad" in lines) == (
            1,
            "2 required check(s) failed.",
            True,
        )

    def test_a_clean_run_says_so(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, out = self._report(monkeypatch, capsys, (CheckResult("a", _ON, "fine"),))
        assert (code, out.splitlines()[-1]) == (0, "All required checks passed.")
