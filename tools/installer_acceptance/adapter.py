"""Consume a single Punt Kit input on stdin; emit only observations on stdout."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    checkout = Path(__file__).resolve().parents[2]
    interpreter = checkout / ".tmp/installer-acceptance/bin/python"
    if not interpreter.exists():
        raise SystemExit("Run make installer-wheels before invoking this adapter")
    (site,) = (interpreter.parents[1] / "lib").glob("python*/site-packages")
    sys.path.insert(0, str(site))
    sys.path.insert(0, str(checkout))

    from biff.wire.process_run import ProcessRun

    if Path(sys.executable) != interpreter or not sys.flags.isolated:
        command = [str(interpreter), "-I", "-B", __file__]
        raise SystemExit(ProcessRun(command, timeout=119).exit_status())

from tools.installer_acceptance.native import ROOT
from tools.installer_acceptance.observe import (
    Report,
    allowed,
    names,
    preview,
    reason,
    recovery,
    skipped,
    snapshot,
    transport,
)
from tools.installer_acceptance.sandbox import Case, Sandbox


def reset_logs(root: Path) -> None:
    for name in ("trace", "operations", "deliveries", "routes", "version", "validated"):
        (root / name).unlink(missing_ok=True)
    if (root / "pending").exists():
        shutil.rmtree(root / "pending")


def measure(
    box: Sandbox,
    argv: list[str],
    env: dict[str, str],
    saved: set[str],
    *,
    repeat: bool = False,
) -> Report:
    reset_logs(box.root)
    before = snapshot(box.home)
    permitted = allowed(box.case, argv, env, saved)
    proc = box.install(argv, env)
    output = proc.stdout
    trace = (box.root / "trace").read_text()
    writes = box.audit.measure(box.root, trace, permitted)
    report: Report = {"exit": proc.returncode}
    if box.case.fault:
        report.update(recovery(box, output, trace, before, permitted))
        return report
    inventory = box.catalog.inventory()
    if repeat or proc.returncode or "--dry-run" in argv or "--help" in argv:
        report["writes"] = writes
    if proc.returncode == 1:
        report["reason"] = reason(output, box.case)
    if proc.returncode or "--help" in argv:
        return report
    if "--dry-run" in argv:
        report.update(preview(box, output))
        return report
    selected = [
        n
        for n in names(output, "Selected plugins")
        if n in inventory and box.catalog.rows(n)[0]["enabled"]
    ]
    report.update(
        core="All required checks passed." in output,
        plugins=selected,
        inventory=inventory,
    )
    report.update(transport(box, output, selected))
    if box.case.hosts:
        report["skipped"] = skipped(output, box.case)
    return report


def execute(case: Case) -> Report:
    with TemporaryDirectory(dir=ROOT / ".tmp") as directory:
        box = Sandbox(Path(directory), case)
        box.prepare()
        argv = case.argv.copy()
        if "devin" in case.scope:
            argv.extend(["--devin-scope", case.scope["devin"]])
        saved = set(case.excluded)
        report = measure(box, argv, case.env, saved)
        if case.next_argv is not None:
            selected = allowed(case, argv, case.env, saved)
            report["next"] = measure(box, case.next_argv, {}, set(case.path) - selected)
        if case.repeat:
            report["repeats"] = [
                measure(box, argv, case.env, saved, repeat=True)
                for _ in range(case.repeat)
            ]
        report.update(
            protected_changes=box.audit.protected,
            unexpected_mutations=box.audit.unexpected,
        )
        return report


if __name__ == "__main__":
    data = json.load(sys.stdin)
    if "proxyVersion" in data:
        data["proxy_version"] = data.pop("proxyVersion")
    json.dump(execute(Case(**data)), sys.stdout)
    sys.stdout.write("\n")
