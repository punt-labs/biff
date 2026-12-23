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
import shutil
import sys
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
# GNU timeout is `timeout` on Linux and `gtimeout` on macOS with coreutils; a clean
# macOS has neither, and the coverage step cannot run there. None means absent.
TIMEOUT = shutil.which("timeout") or shutil.which("gtimeout")
needs_gnu_timeout = pytest.mark.skipif(
    TIMEOUT is None,
    reason="GNU timeout is not installed (macOS: brew install coreutils)",
)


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


def test_coverage_and_cancellation_share_the_job_budget() -> None:
    job = WORKFLOW.read_text().split("\n  pytest:\n", 1)[1].split("\n  # Run", 1)[0]
    assert "    timeout-minutes: 30\n" in job
    coverage = Step.with_id("coverage").literal_env
    report = Step.when("${{ cancelled() }}").literal_env
    assert coverage["JOB_LIMIT_MIN"] == report["JOB_LIMIT_MIN"] == "30"
    assert coverage["RESERVE_S"] == "120"


class ClockMisuseError(AssertionError):
    """A step called `date` some way other than `date +%s`, the form the test serves."""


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
    # The steps read the clock with `date +%s`; the test owns it, so the elapsed
    # time a step prints is exact and cannot change when a real second ticks over.
    # It serves exactly that form: any other call is a misuse the harness reports,
    # because real `date` output would break the step's arithmetic on a runner.
    clock = tmp_path / "date"
    clock.write_text(
        "#!/bin/sh\n"
        'if [ "$#" -eq 1 ] && [ "$1" = "+%s" ]; then\n'
        '  printf "%s\\n" "$FAKE_NOW"\n'
        "else\n"
        '  echo "fake date: only +%s is served, got: $*" >&2\n'
        "  exit 2\n"
        "fi\n"
    )
    clock.chmod(0o755)
    if TIMEOUT is not None and not (tmp_path / "timeout").exists():
        (tmp_path / "timeout").symlink_to(TIMEOUT)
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
        "FAKE_NOW": str(NOW),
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
    if "fake date: only +%s is served" in stderr.decode():
        raise ClockMisuseError(stderr.decode())
    return Outcome(
        code=process.returncode or 0,
        stdout=stdout.decode() + stderr.decode(),
        summary=summary.read_text(),
        seconds=time.monotonic() - started,
    )


TIME_BIN = shutil.which("date") or "/bin/date"
# The fixed epoch every step sees as "now" (2027-01-15), so elapsed times are exact.
NOW = 1_800_000_000


def job_started(seconds_ago: int) -> str:
    return str(NOW - seconds_ago)


def every_message(outcome: Outcome) -> str:
    return outcome.stdout + outcome.summary


@pytest.mark.asyncio
@needs_gnu_timeout
async def test_a_failing_suite_late_in_the_window_is_not_called_a_timeout(
    tmp_path: Path,
) -> None:
    """Failed tests near the deadline are failures; only the deadline says timeout."""
    coverage = Step.with_id("coverage")
    # 1670s used leaves the suite a 10s budget: late in the 30-minute window,
    # but long enough that a loaded machine still starts the fake make in time.
    failed = await run_step(
        coverage,
        tmp_path,
        {"JOB_START": job_started(1670)},
        fake_make="echo 'FAILED tests/test_x.py::test_y'; exit 1",
    )
    assert failed.code == 1
    # Whatever runs after a failed step sees the outcome and the clock GitHub gives.
    after_failure = [
        await run_step(
            after,
            tmp_path,
            {
                "JOB_START": job_started(1700),
                "COVERAGE_START": job_started(1700),
                "COVERAGE_OUTCOME": "failure",
                "JOB_STATUS": "failure",
            },
        )
        for after in _steps_run_after_failure()
    ]
    reports = [every_message(o) for o in [failed, *after_failure]]
    assert "TIMEOUT" not in "\n".join(reports)


def _steps_run_after_failure() -> list[Step]:
    return [Step(s) for s in _pytest_steps() if "failure()" in s and "run: |" in s]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suite",
    ["sleep 30", "echo 'FAILED tests/test_x.py::test_y'; sleep 30"],
    ids=["slow", "failed-tests-then-slow"],
)
@needs_gnu_timeout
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
    assert "stopped at its 3s deadline" in message
    assert "0s used before it started" in message


@pytest.mark.asyncio
@needs_gnu_timeout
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
    message = every_message(outcome)
    assert "TIMEOUT" in message
    assert "stopped at its 1s deadline" in message
    assert "1080s used before it started" in message


@pytest.mark.asyncio
@needs_gnu_timeout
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
@pytest.mark.parametrize("elapsed", [30 * 60 - 5, 30 * 60 + 9], ids=["at", "past"])
async def test_a_cancel_near_the_limit_names_both_causes_and_asserts_neither(
    tmp_path: Path, elapsed: int
) -> None:
    """Elapsed time cannot tell a limit kill from a manual cancel, so it says so."""
    outcome = await run_step(
        Step.when("${{ cancelled() }}"),
        tmp_path,
        {"JOB_START": job_started(elapsed), "JOB_STATUS": "cancelled"},
    )
    assert outcome.code == 0
    message = every_message(outcome)
    assert "TIMEOUT" not in message
    assert "CANCELLED" not in message
    assert f"stopped at {elapsed}s" in message
    assert "30 minutes" in message
    assert "a time-limit stop is likely" in message
    assert "a manual cancel looks identical" in message
    assert "a time-limit stop is likely" in outcome.summary


@pytest.mark.asyncio
async def test_an_early_cancel_is_cancelled_and_not_a_time_limit(
    tmp_path: Path,
) -> None:
    outcome = await run_step(
        Step.when("${{ cancelled() }}"),
        tmp_path,
        {"JOB_START": job_started(200), "JOB_STATUS": "cancelled"},
    )
    assert outcome.code == 0
    message = every_message(outcome)
    assert "CANCELLED" in message
    assert "TIMEOUT" not in message
    assert "cancelled at 200s" in message
    assert "30 minute" in message
    assert "CANCELLED" in outcome.summary


def test_linux_runs_the_coverage_tests_instead_of_skipping_them() -> None:
    """CI is Linux and has GNU timeout: the skip must never hide the tests there."""
    if sys.platform == "linux":
        assert TIMEOUT is not None, "GNU timeout is missing on Linux"
    else:
        pytest.skip("only Linux is required to run the coverage-step tests")


@pytest.mark.asyncio
async def test_the_coverage_tests_skip_with_a_reason_when_gnu_timeout_is_absent(
    tmp_path: Path,
) -> None:
    """On a host without timeout (clean macOS) the tests skip; they do not fail."""
    bare = tmp_path / "bin"
    bare.mkdir()
    for tool in ("sleep", "date"):
        found = shutil.which(tool)
        assert found is not None
        (bare / tool).symlink_to(found)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pytest",
        "tests/test_pytest_job_timeout_report.py",
        "-k",
        "not linux_runs and not skip_with_a_reason and not clock_is",
        "-rs",
        "-q",
        "-p",
        "no:cacheprovider",
        cwd=ROOT,
        env={**os.environ, "PATH": str(bare)},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    report = stdout.decode()
    assert process.returncode == 0, report
    assert "GNU timeout" in report
    # Seven coverage-step runs: five tests, two of them run twice (suites, clock calls).
    skipped = sum(int(n) for n in re.findall(r"^SKIPPED \[(\d+)\]", report, re.M))
    assert skipped == 7, report
    assert "F" not in report.split("\n")[0], report


@pytest.mark.asyncio
async def test_the_report_clock_is_the_tests_not_the_hosts(tmp_path: Path) -> None:
    """A host `date` that is one second ahead, as at a second rollover, changes nothing.

    The steps read the clock through the PATH, so the harness must supply its own
    `date` or the elapsed times it asserts depend on when the second ticks over.
    """
    hostile = tmp_path / "hostile"
    hostile.mkdir()
    clock = hostile / "date"
    clock.write_text(f'#!/bin/sh\necho $(( $("{TIME_BIN}" +%s) + 1 ))\n')
    clock.chmod(0o755)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pytest",
        "tests/test_pytest_job_timeout_report.py",
        "-k",
        "cancel",
        "-q",
        "-p",
        "no:cacheprovider",
        cwd=ROOT,
        env={**os.environ, "PATH": f"{hostile}:{os.environ['PATH']}"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    assert process.returncode == 0, stdout.decode()


@pytest.mark.asyncio
@needs_gnu_timeout
@pytest.mark.parametrize("call", ["date", "date -u"], ids=["plain", "utc"])
async def test_a_step_that_reads_the_clock_any_other_way_is_reported(
    tmp_path: Path, call: str
) -> None:
    """Real `date` output would break the runner's arithmetic; do not hide that.

    The coverage step is copied with its `date +%s` replaced, and running it must
    be reported as a misuse of the clock, not pass with the fixed epoch.
    """
    coverage = Step.with_id("coverage")
    assert "date +%s" in coverage.text
    changed = Step(coverage.text.replace("date +%s", call))
    with pytest.raises(ClockMisuseError):
        await run_step(changed, tmp_path, {"JOB_START": job_started(60)})
