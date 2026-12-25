"""Environment diagnostics for biff.

Each check function returns a :class:`CheckResult`.  The
:func:`check_environment` aggregator runs all checks, prints
results, and returns an exit code.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from biff.harness.contract import CheckResult
from biff.wire.config_failure import ConfigFailure
from biff.wire.fault import Fault
from biff.wire.git_root import find_git_root
from biff.wire.scrub import Scrub

if TYPE_CHECKING:
    from collections.abc import Iterator

    from biff.harness.contract import PluginRegistry
    from biff.harness.deployments_port import CheckoutDeployments

PLUGIN_ID = "biff@punt-labs"
COMMANDS_DIR = Path.home() / ".claude" / "commands"
BIFF_COMMANDS = (
    "finger.md",
    "last.md",
    "mesg.md",
    "plan.md",
    "read.md",
    "talk.md",
    "tty.md",
    "wall.md",
    "who.md",
    "write.md",
)


_REACHABILITY = {True: "reachable", False: "unreachable"}

# Individual checks ----------------------------------------------------------


def _check_gh_cli(deployments: CheckoutDeployments) -> CheckResult:
    """Check ``gh`` CLI is installed and authenticated."""
    gh = shutil.which("gh")
    if not gh:
        return CheckResult(
            "gh CLI",
            passed=False,
            message="not found (install: brew install gh)",
            required=False,
        )
    if not deployments.gh_authenticated(gh):
        return CheckResult(
            "gh CLI",
            passed=False,
            message="not authenticated (run: gh auth login)",
            required=False,
        )
    return CheckResult("gh CLI", passed=True, message="authenticated", required=False)


def _registry_path() -> Path:
    return Path.home() / ".claude" / "plugins" / "installed_plugins.json"


def _plugin_registry_entries() -> list[object] | None:
    """Return the biff plugin's registry entries, or ``None`` if unreadable.

    ``None`` means the registry could not be read as a plugin registry at all:
    a read/parse error, or a shape deviation (top-level not an object,
    ``plugins`` not an object, the plugin value present but not a list). A
    *well-formed* registry that simply has no biff entry returns ``[]`` — that
    is "not installed", a distinct outcome from "could not read". Never raises;
    the ``--version`` flag reads this and must never crash.
    """
    try:
        registry: object = json.loads(_registry_path().read_text())
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(registry, dict):
        return None
    registry_map = cast("dict[str, object]", registry)
    plugins = registry_map.get("plugins")
    if not isinstance(plugins, dict):
        return None
    plugins_map = cast("dict[str, object]", plugins)
    entries = plugins_map.get(PLUGIN_ID)
    if entries is None:
        return []  # well-formed registry, biff simply not installed
    if not isinstance(entries, list):
        return None
    return cast("list[object]", entries)


def installed_plugin_version() -> str | None:
    """Return the installed biff plugin version, or ``None`` if unresolvable.

    ``None`` is the contract for "no plugin install found": a CLI-only
    install, a missing, unreadable, or malformed registry, or an entry
    without a version.
    """
    entries = _plugin_registry_entries()
    if entries is None:
        return None
    versions: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        recorded = cast("dict[str, object]", entry).get("version")
        if isinstance(recorded, str):
            versions.append(recorded)
    return versions[-1] if versions else None


def _check_plugin_installed() -> CheckResult:
    """Check biff plugin is installed via marketplace."""
    if not _registry_path().exists():
        return CheckResult(
            "Plugin", passed=False, message="not installed (run: biff install)"
        )
    entries = _plugin_registry_entries()
    if entries is None:
        return CheckResult(
            "Plugin", passed=False, message="could not read plugin registry"
        )
    if entries:
        return CheckResult("Plugin", passed=True, message=f"{PLUGIN_ID} installed")
    return CheckResult(
        "Plugin", passed=False, message="not installed (run: biff install)"
    )


def _check_user_commands(commands_dir: Path | None = None) -> CheckResult:
    """Check top-level user commands are deployed (informational)."""
    target = commands_dir or COMMANDS_DIR
    missing = sorted(name for name in BIFF_COMMANDS if not (target / name).exists())
    if not missing:
        return CheckResult(
            "User commands",
            passed=True,
            message=f"{len(BIFF_COMMANDS)} commands in {target}",
            required=False,
        )
    return CheckResult(
        "User commands",
        passed=False,
        message=f"missing: {', '.join(missing)} (restart Claude Code to deploy)",
        required=False,
    )


def _check_relay(deployments: CheckoutDeployments) -> CheckResult:
    """Check the relay: the local one needs no network, a NATS one must connect.

    The relay is resolved through the CLI's file and environment chain, so
    doctor reports the relay commands actually connect to.
    """
    try:
        relay_url, relay_auth, tls = deployments.resolve_relay_config(find_git_root())
    except SystemExit as exc:
        # An unreadable config file or an invalid relay override: say so, and
        # let the checks after this one run.
        return CheckResult(
            "Relay", passed=False, message=ConfigFailure.of_exit(exc).replace("\n", " ")
        )
    if relay_url is None:
        return deployments.local_relay_check(find_git_root())
    # A NATS URL may embed user:pass@ -- doctor's success/failure messages
    # go straight to the operator's terminal, so they must never echo the
    # raw credential-bearing URL.
    host = Scrub.relay_url(relay_url)

    # The outermost boundary: whatever nats.py raises mid-handshake (a
    # credentials file with no seed is a TypeError) is a report, not a crash.
    fault = Fault.recording_exception()
    reachable = False
    with fault:
        reachable = asyncio.run(
            deployments.relay_reachable(relay_url, relay_auth, tls_handshake_first=tls)
        )
    if fault.exc is not None:
        detail = (
            f"{type(fault.exc).__name__}: {str(fault.exc).replace(relay_url, host)}"
        )
        return CheckResult(
            "NATS relay", passed=False, message=f"connection error ({host}): {detail}"
        )

    return CheckResult("NATS relay", reachable, f"{_REACHABILITY[reachable]} ({host})")


def _check_biff_file(deployments: CheckoutDeployments) -> CheckResult:
    """Check config.yaml or zero-config is available (informational)."""
    repo_root = find_git_root()
    if repo_root is None:
        return CheckResult(
            "Config",
            passed=False,
            message="not in a git repo (run 'biff enable' inside a project)",
            required=False,
        )
    return deployments.config_file_check(repo_root)


def _skipped_unless_project_scope(
    name: str, repo_root: Path, deployments: CheckoutDeployments
) -> CheckResult | None:
    """Return the skip result for a check that needs the project scope, or ``None``.

    A marker biff cannot read is a failure of the ``Enabled`` check; these say
    only that they could not tell, and why.
    """
    try:
        if deployments.project_scope_active(repo_root):
            return None
        reason = "project scope not active"
    except OSError as exc:
        reason = f"enablement unreadable: {exc.filename}"
    return CheckResult(name, passed=True, message=f"skipped ({reason})", required=False)


def _check_enabled(deployments: CheckoutDeployments) -> CheckResult:
    """Report effective checkout activation and the marker that decided it."""
    repo_root = find_git_root()
    if repo_root is None:
        return CheckResult(
            "Enabled", passed=False, message="not in a git repo", required=False
        )
    try:
        return CheckResult(
            "Enabled",
            deployments.marker_decision(repo_root)[0],
            deployments.activation_status(repo_root),
            required=False,
        )
    except OSError as exc:
        # Neither on nor off is known, so the doctor fails rather than shrugs.
        return CheckResult(
            "Enabled",
            passed=False,
            message=f"cannot read {exc.filename}: {exc.strerror}",
        )


def _check_git_hooks(deployments: CheckoutDeployments) -> CheckResult:
    """Check biff git hooks are deployed (informational)."""
    repo_root = find_git_root()
    if repo_root is None:
        return CheckResult(
            "Git hooks", passed=False, message="not in a git repo", required=False
        )
    if skipped := _skipped_unless_project_scope("Git hooks", repo_root, deployments):
        return skipped
    missing = deployments.missing_hooks(repo_root)
    if not missing:
        return CheckResult(
            "Git hooks", passed=True, message="all deployed", required=False
        )
    return CheckResult(
        "Git hooks",
        passed=False,
        message=(
            f"out of date: {', '.join(missing)} (run 'biff enable --scope project')"
        ),
        required=False,
    )


def _check_ci_workflow(deployments: CheckoutDeployments) -> CheckResult:
    """Check biff CI notification workflow is deployed (informational)."""
    repo_root = find_git_root()
    if repo_root is None:
        return CheckResult(
            "CI workflow",
            passed=False,
            message="not in a git repo",
            required=False,
        )
    if skipped := _skipped_unless_project_scope("CI workflow", repo_root, deployments):
        return skipped
    if deployments.workflow_current(repo_root):
        return deployments.ci_workflow_check(repo_root)
    return CheckResult(
        "CI workflow",
        passed=False,
        message="missing or outdated (run 'biff enable --scope project')",
        required=False,
    )


# Aggregator -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Diagnostics:
    """Run every diagnostic and report them: biff's, then each registered tool's."""

    _plugins: PluginRegistry
    _user_override: str | None = None  # ``--user``, for the tools' own checks
    _installation: tuple[str, ...] = ()

    def run(self) -> int:
        """Print all diagnostics.  Returns 0 if all required pass, 1 otherwise."""
        typer.echo(f"punt-biff-cli {version('punt-biff-cli')}\n")

        # Each line prints as it arrives, so a check that waits (a session that
        # never answers the channel check) holds back nothing before it.
        checks: list[CheckResult] = []
        for check in self._checks():
            self._print(check)
            checks.append(check)

        failed = sum(c.required and not c.passed for c in checks)
        typer.echo(
            f"\n{failed} required check(s) failed."
            if failed
            else "\nAll required checks passed."
        )
        return int(failed > 0)

    def _checks(self) -> Iterator[CheckResult]:
        for failure in self._installation:
            yield CheckResult("Plugin", passed=False, message=failure)
        deployments = self._plugins.deployments()
        yield _check_gh_cli(deployments)
        installers = self._plugins.installers()
        if installers:
            yield _check_plugin_installed()
            yield _check_user_commands()
        yield _check_relay(deployments)
        yield _check_biff_file(deployments)
        yield _check_enabled(deployments)
        yield _check_git_hooks(deployments)
        yield _check_ci_workflow(deployments)
        for installer in installers:
            yield from installer.check(self._user_override)

    @staticmethod
    def _print(check: CheckResult) -> None:
        """Print a single check result with the appropriate symbol."""
        if check.passed:
            symbol = "\u2713"  # ✓
        elif check.required:
            symbol = "\u2717"  # ✗
        else:
            symbol = "\u25cb"  # ○
        typer.echo(f"  {symbol} {check.name}: {check.message}")
