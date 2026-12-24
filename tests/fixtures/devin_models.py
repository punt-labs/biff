"""Check that ProB detects each lost guard and explores stale alias routing."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from biff.commands.prob_gate import check_output
from biff.wire.process_run import ProcessRun

_SPECS = Path("docs/specs")
_GUARDS = (
    ("account-admission", "ReadMail", "evidence = proxyProof"),
    ("account-admission", "FinishEnd", "active = original"),
    ("proxy-registration", "Confirm", "phase = running"),
    ("proxy-registration", "Attach", "phase = running"),
)


def _weaken(model: str, operation: str, guard: str) -> str:
    """Remove one guard, retaining the independent unsafe decision counter."""
    before, marker, rest = model.partition(r"\begin{schema}{" + operation + "}")
    body, end, after = rest.partition(r"\end{schema}")
    line = f"  {guard} " + r"\\" + "\n"
    if not marker or not end or body.count(line) != 1:
        msg = f"Expected exactly one {guard} guard in {operation}"
        raise ValueError(msg)
    return before + marker + body.replace(line, "") + end + after


def _check(probcli: str, directory: Path, spec: Path, *, aliases: bool) -> None:
    """Keep each checker transcript, including failures, for inspection."""
    command = [probcli, str(spec), "-strict", "-model_check", "-coverage"]
    if aliases:
        command.extend(["-card", "ALIAS", "2", "-p", "DEFAULT_SETSIZE", "1"])
    result = ProcessRun(command, timeout=180).capture_merged_text()
    log = directory / f"{spec.stem}-control.log"
    log.write_text(result.stdout)
    if aliases:
        proof = "No counter example found. ALL states visited."
        covered = re.search(r"\bDeliverAliasMis:[1-9]", result.stdout) is not None
        valid = check_output(result.stdout, result.returncode, proof) and covered
    else:
        valid = (
            result.returncode == 1
            and "invariant_violation" in result.stdout
            and f": {spec.stem}(" in result.stdout
            and "unsafe=1" in result.stdout
        )
    if not valid:
        sys.exit(f"Unexpected ProB result: {log}")
    outcome = "recycled alias covered" if aliases else "violation detected"
    sys.stdout.write(f"{spec.stem}: {outcome} ({log})\n")


def main(probcli: str, directory: Path) -> None:
    """Check scratch copies only; never change a tracked specification."""
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as scratch:
        for model, operation, guard in _GUARDS:
            spec = Path(scratch) / f"{operation}.tex"
            original = (_SPECS / f"{model}.tex").read_text()
            spec.write_text(_weaken(original, operation, guard))
            _check(probcli, directory, spec, aliases=False)
        session = Path(scratch) / "session-model.tex"
        session.write_text((_SPECS / session.name).read_text())
        _check(probcli, directory, session, aliases=True)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
