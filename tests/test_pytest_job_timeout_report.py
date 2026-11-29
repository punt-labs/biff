"""Run the pytest job's coverage and report steps with controlled inputs.

The steps are read out of ``.github/workflows/test.yml`` and executed with a fake
``make``, a chosen job start time and the job status GitHub would hand them, so the
test proves what the job tells a reader after an ordinary failure, a deadline stop
and a cancellation.
"""

from __future__ import annotations

import asyncio
import os
import re
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"


@dataclass(frozen=True)
class Step:
    """One step of the pytest job, as written in the workflow."""

    text: str

    @classmethod
    def with_id(cls, step_id: str) -> Step:
        return cls(next(s for s in _pytest_steps() if f"id: {step_id}\n" in s))

    @classmethod
    def when(cls, condition: str) -> Step:
        return cls(next(s for s in _pytest_steps() if f"if: {condition}\n" in s))

    @property
    def script(self) -> str:
        return textwrap.dedent(self.text.split("run: |\n", 1)[1])

    @property
    def literal_env(self) -> dict[str, str]:
        """The step's ``env:`` entries that are plain strings, not expressions."""
        return dict(re.findall(r'^ +([A-Z_]+): "([^"$]*)"$', self.text, re.MULTILINE))


def _pytest_steps() -> list[str]:
    job = WORKFLOW.read_text().split("\n  pytest:\n", 1)[1].split("\n  # Run", 1)[0]
    return ["- " + chunk for chunk in job.split("\n      - ")[1:]]


@dataclass(frozen=True)
class Outcome:
    """What one step printed, wrote to the summary, and exited with."""

    code: int
    stdout: str
    summary: str
    seconds: float


async def run_step(
    step: Step, tmp_path: Path, env: dict[str, str], fake_make: str = "exit 0"
) -> Outcome:
    make = tmp_path / "make"
    make.write_text('#!/bin/sh\nexec sh -c "$FAKE_MAKE"\n')
    make.chmod(0o755)
    summary = tmp_path / "summary.md"
    summary.write_text("")
    github_env = tmp_path / "github_env"
    github_env.write_text("")
    full_env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_ENV": str(github_env),
        "FAKE_MAKE": fake_make,
        **step.literal_env,
        **env,
    }
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "--noprofile",
        "--norc",
        "-e",
        "-o",
        "pipefail",
        "-c",
        step.script,
        cwd=tmp_path,
        env=full_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return Outcome(
        code=process.returncode or 0,
        stdout=stdout.decode() + stderr.decode(),
        summary=summary.read_text(),
        seconds=time.monotonic() - started,
    )


def job_started(seconds_ago: int) -> str:
    return str(int(time.time()) - seconds_ago)


def every_message(outcome: Outcome) -> str:
    return outcome.stdout + outcome.summary


@pytest.mark.asyncio
async def test_a_failing_suite_late_in_the_window_is_not_called_a_timeout(
    tmp_path: Path,
) -> None:
    """Failed tests near the deadline are failures; only the deadline says timeout."""
    coverage = Step.with_id("coverage")
    failed = await run_step(
        coverage,
        tmp_path,
        {"JOB_START": job_started(1100)},
        fake_make="echo 'FAILED tests/test_x.py::test_y'; exit 1",
    )
    assert failed.code == 1
    reports = [every_message(failed)]
    # Whatever runs after a failed step sees the outcome and the clock GitHub gives.
    for after in _steps_run_after_failure():
        reports.append(
            every_message(
                await run_step(
                    after,
                    tmp_path,
                    {
                        "JOB_START": job_started(1100),
                        "COVERAGE_START": job_started(1100),
                        "COVERAGE_OUTCOME": "failure",
                        "JOB_STATUS": "failure",
                    },
                )
            )
        )
    assert "TIMEOUT" not in "\n".join(reports)


def _steps_run_after_failure() -> list[Step]:
    return [Step(s) for s in _pytest_steps() if "failure()" in s and "run: |" in s]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suite",
    ["sleep 30", "echo 'FAILED tests/test_x.py::test_y'; sleep 30"],
    ids=["slow", "failed-tests-then-slow"],
)
async def test_the_coverage_deadline_stops_the_suite_and_says_timeout(
    tmp_path: Path, suite: str
) -> None:
    outcome = await run_step(
        Step.with_id("coverage"),
        tmp_path,
        # A 1 minute job with 57 s reserved leaves the suite 3 s.
        {"JOB_START": job_started(0), "JOB_LIMIT_MIN": "1", "RESERVE_S": "57"},
        fake_make=suite,
    )
    assert outcome.code != 0
    assert outcome.seconds < 20
    message = every_message(outcome)
    assert "TIMEOUT" in message
    assert "make coverage-ci" in message
    assert "::error" in outcome.stdout
    assert "TIMEOUT" in outcome.summary


@pytest.mark.asyncio
async def test_the_coverage_deadline_precedes_the_job_deadline_after_a_slow_setup(
    tmp_path: Path,
) -> None:
    """Setup that used 18 of 20 minutes leaves the suite no time, so it stops at once.

    The deadline is the job limit less the time used and the reserve for the
    report, so the job limit never arrives while the suite is still running.
    """
    outcome = await run_step(
        Step.with_id("coverage"),
        tmp_path,
        {"JOB_START": job_started(18 * 60), "JOB_LIMIT_MIN": "20"},
        fake_make="sleep 30",
    )
    assert outcome.code != 0
    assert outcome.seconds < 20
    assert "TIMEOUT" in every_message(outcome)


@pytest.mark.asyncio
async def test_a_passing_suite_exits_zero_and_reports_nothing(tmp_path: Path) -> None:
    outcome = await run_step(
        Step.with_id("coverage"),
        tmp_path,
        {"JOB_START": job_started(60)},
        fake_make="exit 0",
    )
    assert outcome.code == 0
    assert "TIMEOUT" not in every_message(outcome)
    assert outcome.summary == ""


def test_the_report_step_runs_only_for_a_cancelled_job() -> None:
    report = Step.when("${{ cancelled() }}")
    assert "failure()" not in report.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("elapsed", "label", "forbidden"),
    [
        (20 * 60 - 5, "TIMEOUT", "CANCELLED"),
        (20 * 60 + 9, "TIMEOUT", "CANCELLED"),
        (200, "CANCELLED", "TIMEOUT"),
    ],
    ids=["at-the-limit", "past-the-limit", "long-before-the-limit"],
)
async def test_a_cancelled_job_is_a_timeout_only_at_its_limit(
    tmp_path: Path, elapsed: int, label: str, forbidden: str
) -> None:
    outcome = await run_step(
        Step.when("${{ cancelled() }}"),
        tmp_path,
        {"JOB_START": job_started(elapsed), "JOB_STATUS": "cancelled"},
    )
    assert outcome.code == 0
    message = every_message(outcome)
    assert label in message
    assert forbidden not in message
    assert "20 minute" in message
    assert label in outcome.summary
