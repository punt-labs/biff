"""Exercise the enforced design gate: make target, CI step, flags and status."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lint.yml"
STEP = "Design ratchet (PR, enforced)"


def _makefile() -> str:
    return (ROOT / "Makefile").read_text()


def _recipe(target: str) -> str:
    return _makefile().split(f"\n{target}:", 1)[1].split("\n\n", 1)[0]


def test_full_report_includes_non_gating_design_scan() -> None:
    report = _makefile().split("\nreport:", 1)[1].split("\nformat:", 1)[0]
    assert '\t-uv run oo-ratchet design list "$(SRC)"\n' in report


def test_check_runs_the_enforced_design_gate() -> None:
    check = next(line for line in _makefile().splitlines() if line.startswith("check:"))
    assert "check-design" in check.split()
    recipe = _recipe("check-design")
    assert (
        "\tuv run oo-ratchet design $(DESIGN_VERB) "
        '"$(SRC)" --base-ref "$${DESIGN_BASE}"' in recipe
    )
    assert "DESIGN_BASE ?= origin/main" in _makefile()
    assert "\nDESIGN_VERB = check\n" in _makefile()


def _mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _workflow() -> dict[str, object]:
    return _mapping(yaml.safe_load(WORKFLOW.read_text()))


def _lint_job() -> dict[str, object]:
    return _mapping(_mapping(_workflow()["jobs"])["lint"])


def gate_step() -> dict[str, object]:
    """The design step as GitHub Actions reads it, comments inside ``run`` kept."""
    steps = _lint_job()["steps"]
    assert isinstance(steps, list)
    named = [_mapping(item) for item in cast("list[object]", steps)]
    (step,) = (item for item in named if item.get("name") == STEP)
    return step


def gate_script() -> str:
    """The step's ``run`` text, byte for byte what the runner writes to disk."""
    script = gate_step()["run"]
    assert isinstance(script, str)
    return script


def test_design_step_gates_the_pull_request() -> None:
    source = WORKFLOW.read_text()
    assert "shadow" not in source
    assert source.index("- name: Ratchets (PR") < source.index(f"- name: {STEP}")
    step = gate_step()
    assert step["if"] == "${{ !cancelled() && github.event_name == 'pull_request' }}"
    assert step["env"] == {
        "DESIGN_BASE": "origin/${{ github.base_ref }}",
        "LAYERS_POLICY_CHANGE": (
            "${{ contains(github.event.pull_request.labels.*.name, "
            "'layers-policy-change') }}"
        ),
    }
    assert "make check-design" in gate_script()
    assert "|| true" not in gate_script()


def test_expressions_never_reach_the_script() -> None:
    """Actions expands ``${{ }}`` before bash runs, in comments too."""
    assert "${{" not in gate_script()


@pytest.mark.parametrize("scope", ["step", "job", "workflow"])
def test_nothing_overrides_the_default_shell_or_softens_failure(scope: str) -> None:
    """The default shell is ``bash -e {0}``; each override below changes it.

    ``continue-on-error`` on the job turns a failed step into a green check.
    """
    holders = {
        "step": gate_step(),
        "job": _lint_job(),
        "workflow": _workflow(),
    }
    holder = holders[scope]
    assert "continue-on-error" not in holder
    assert "shell" not in holder
    assert "shell" not in _mapping(_mapping(holder.get("defaults", {})).get("run", {}))
    if scope != "step":
        assert "if" not in holder


@pytest.mark.parametrize(
    ("status", "output"),
    [(0, "neutral\n"), (0, ""), (1, "added: size-cap\n"), (2, "FAIL: bad ref\n")],
)
@pytest.mark.parametrize(
    "base",
    [
        "origin/other-base",
        "origin/`printf${IFS}injected`",
        "origin/$(printf${IFS}injected)",
    ],
)
@pytest.mark.asyncio
async def test_gate_reports_and_keeps_the_status(
    tmp_path: Path, status: int, output: str, base: str
) -> None:
    uv = tmp_path / "uv"
    uv.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" > "$ARGV_LOG"\n'
        'printf "%s" "$GATE_OUTPUT"\nexit "$GATE_STATUS"\n'
    )
    uv.chmod(0o755)
    summary = tmp_path / "summary.md"
    summary.write_text("Earlier step\n")
    argv_log = tmp_path / "argv.txt"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(summary),
        "DESIGN_BASE": base,
        "ARGV_LOG": str(argv_log),
        "GATE_OUTPUT": output,
        "GATE_STATUS": str(status),
    }
    # Actions' default shell, with no ``shell:`` set anywhere: ``bash -e {0}``,
    # so no pipefail unless the script sets it itself.
    script_file = tmp_path / "step.sh"
    script_file.write_text(gate_script())
    process = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "-e",
        str(script_file),
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    assert (process.returncode == 0) == (status == 0), stderr.decode()
    assert argv_log.read_text().strip() == (
        f"run oo-ratchet design check src/biff/ --base-ref {base}"
    )
    report = summary.read_text()
    assert report.startswith(f"Earlier step\n### {STEP}")
    assert report == "Earlier step\n" + stdout.decode()
    assert report.endswith("```\n")
    assert output in report


@pytest.mark.parametrize(("label", "verb"), [("true", "diff"), ("false", "check")])
@pytest.mark.asyncio
async def test_the_policy_label_makes_the_step_report(
    tmp_path: Path, label: str, verb: str
) -> None:
    """A reviewed relabel runs ``design diff``; any other pull request ``check``."""
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$ARGV_LOG"\n')
    uv.chmod(0o755)
    argv_log = tmp_path / "argv.txt"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "DESIGN_BASE": "origin/main",
        "LAYERS_POLICY_CHANGE": label,
        "ARGV_LOG": str(argv_log),
    }
    script_file = tmp_path / "step.sh"
    script_file.write_text(gate_script())
    process = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "-e",
        str(script_file),
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    assert argv_log.read_text().strip() == (
        f"run oo-ratchet design {verb} src/biff/ --base-ref origin/main"
    )


@pytest.mark.parametrize(
    "inherited", [{}, {"MAKEFLAGS": "DESIGN_VERB=diff", "MAKELEVEL": "1"}]
)
@pytest.mark.asyncio
async def test_local_gate_defaults_to_origin_main(
    tmp_path: Path, inherited: dict[str, str]
) -> None:
    """``make check`` runs the gate locally, where no CI step sets the base.

    The test may itself run under a ``make`` given ``DESIGN_VERB=diff``; make
    hands that to a child make through ``MAKEFLAGS``, so the child's default
    is only seen once the parent's settings are dropped.
    """
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$ARGV_LOG"\n')
    uv.chmod(0o755)
    argv_log = tmp_path / "argv.txt"
    parent = {**os.environ, **inherited}
    dropped = {"DESIGN_BASE", "DESIGN_VERB", "MAKEFLAGS", "MFLAGS", "MAKELEVEL"}
    env = {key: value for key, value in parent.items() if key not in dropped}
    env |= {"PATH": f"{tmp_path}:{os.environ['PATH']}", "ARGV_LOG": str(argv_log)}
    process = await asyncio.create_subprocess_exec(
        "make",
        "-s",
        "check-design",
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    assert argv_log.read_text().strip() == (
        "run oo-ratchet design check src/biff/ --base-ref origin/main"
    )


@pytest.mark.parametrize(
    ("argument", "exported", "verb"),
    [([], "diff", "check"), (["DESIGN_VERB=diff"], None, "diff")],
)
@pytest.mark.asyncio
async def test_only_a_make_argument_selects_the_report_mode(
    tmp_path: Path, argument: list[str], exported: str | None, verb: str
) -> None:
    """An exported ``DESIGN_VERB`` must not turn the local gate into a report."""
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$ARGV_LOG"\n')
    uv.chmod(0o755)
    argv_log = tmp_path / "argv.txt"
    dropped = {"DESIGN_BASE", "DESIGN_VERB", "MAKEFLAGS", "MFLAGS", "MAKELEVEL"}
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env |= {"PATH": f"{tmp_path}:{os.environ['PATH']}", "ARGV_LOG": str(argv_log)}
    if exported is not None:
        env["DESIGN_VERB"] = exported
    process = await asyncio.create_subprocess_exec(
        "make",
        "-s",
        "check-design",
        *argument,
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    assert argv_log.read_text().strip() == (
        f"run oo-ratchet design {verb} src/biff/ --base-ref origin/main"
    )


@pytest.mark.parametrize("verb", ["check", "diff"])
@pytest.mark.asyncio
async def test_gate_flags_exist_in_the_installed_oo_ratchet(verb: str) -> None:
    """The workflow test stubs ``uv``, so only the real CLI can reject a flag."""
    flags = {word for word in _recipe("check-design").split() if word.startswith("--")}
    assert "--base-ref" in flags
    process = await asyncio.create_subprocess_exec(
        str(Path(sys.executable).with_name("oo-ratchet")),
        "design",
        verb,
        "--help",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    accepted = set(stdout.decode().replace("[", " ").replace("]", " ").split())
    assert flags <= accepted


@pytest.mark.asyncio
async def test_bare_make_still_lists_targets() -> None:
    process = await asyncio.create_subprocess_exec(
        "make",
        "-n",
        cwd=ROOT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    assert "oo-ratchet design" not in stdout.decode()
    assert "grep -E" in stdout.decode()
