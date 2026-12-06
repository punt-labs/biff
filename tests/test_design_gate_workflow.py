"""Exercise the enforced design gate: make target, CI step, flags and status."""

from __future__ import annotations

import asyncio
import os
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lint.yml"
STEP = "Design ratchet (PR, enforced)"


def _makefile() -> str:
    return (ROOT / "Makefile").read_text()


def _recipe(target: str) -> str:
    return _makefile().split(f"\n{target}:", 1)[1].split("\n\n", 1)[0]


def test_full_report_includes_non_gating_design_scan() -> None:
    report = _makefile().split("\nreport:", 1)[1].split("\nformat:", 1)[0]
    assert '\t-uv run oo-ratchet design "$(SRC)"\n' in report


def test_check_runs_the_enforced_design_gate() -> None:
    check = next(line for line in _makefile().splitlines() if line.startswith("check:"))
    assert "check-design" in check.split()
    recipe = _recipe("check-design")
    assert (
        '\tuv run oo-ratchet design "$(SRC)" --base-ref "$${DESIGN_BASE}" --enforce'
        in recipe
    )
    assert "DESIGN_BASE ?= origin/main" in _makefile()


def gate_step() -> str:
    """Extract the design step, excluding YAML comments and later steps."""
    source = "\n".join(
        line
        for line in WORKFLOW.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )
    return source.split(f"      - name: {STEP}\n", 1)[1].split("\n      - ", 1)[0]


def test_design_step_gates_the_pull_request() -> None:
    source = WORKFLOW.read_text()
    assert "shadow" not in source
    assert source.index("- name: Ratchets (PR") < source.index(f"- name: {STEP}")
    step = gate_step()
    assert "github.event_name == 'pull_request'" in step
    assert "continue-on-error" not in step
    assert "|| true" not in step
    assert "DESIGN_BASE: origin/${{ github.base_ref }}" in step
    assert "${{" not in step.split("run: |\n", 1)[1]
    assert "make check-design" in step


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
    script = textwrap.dedent(gate_step().split("run: |\n", 1)[1])
    process = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "--noprofile",
        "--norc",
        "-e",
        "-o",
        "pipefail",
        "-c",
        script,
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    assert (process.returncode == 0) == (status == 0), stderr.decode()
    assert argv_log.read_text().strip() == (
        f"run oo-ratchet design src/biff/ --base-ref {base} --enforce"
    )
    report = summary.read_text()
    assert report.startswith(f"Earlier step\n### {STEP}")
    assert report == "Earlier step\n" + stdout.decode()
    assert report.endswith("```\n")
    assert output in report


@pytest.mark.asyncio
async def test_local_gate_defaults_to_origin_main(tmp_path: Path) -> None:
    """``make check`` runs the gate locally, where no CI step sets the base."""
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$ARGV_LOG"\n')
    uv.chmod(0o755)
    argv_log = tmp_path / "argv.txt"
    env = {key: value for key, value in os.environ.items() if key != "DESIGN_BASE"}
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
        "run oo-ratchet design src/biff/ --base-ref origin/main --enforce"
    )


@pytest.mark.asyncio
async def test_gate_flags_exist_in_the_installed_oo_ratchet() -> None:
    """The workflow test stubs ``uv``, so only the real CLI can reject a flag."""
    flags = {word for word in _recipe("check-design").split() if word.startswith("--")}
    assert "--enforce" in flags
    process = await asyncio.create_subprocess_exec(
        str(Path(sys.executable).with_name("oo-ratchet")),
        "design",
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
