"""Convert diagnostics, hook records and independent host state into observations."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tools.installer_acceptance.native import HOSTS
from tools.installer_acceptance.proxy import PROFILE, Delivery, attributed, overlap
from tools.installer_acceptance.sandbox import Case, Sandbox

type Report = dict[str, object]


def names(output: str, label: str) -> list[str]:
    found = re.search(rf"(?im){label}: *([a-z,]+)", output)
    return [host for host in HOSTS if found and host in found[1].split(",")]


def reason(text: str, case: Case) -> str | None:
    lowered = text.lower()
    for category in (
        "proxy-too-old",
        "incompatible-schema",
        "missing-capability",
        "no-bridge",
        "invalid-override",
        "wrong-pi",
        "logged-out",
        "unsupported",
    ):
        if category in lowered:
            return category
    if "identity" in lowered and "pi:" in lowered:
        return "invalid-override" if "pi" in case.override else "wrong-pi"
    if "unauthenticated" in lowered:
        return "logged-out"
    if "managed scope" in lowered or "blocked" in lowered:
        return "blocked"
    if ": missing" in lowered:
        return "missing"
    return None


def skipped(output: str, case: Case) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in output.splitlines():
        host = line.partition(":")[0].lower()
        if host in HOSTS and (category := reason(line, case)):
            found[host] = category
    return found


def allowed(case: Case, argv: list[str], env: dict[str, str]) -> set[str]:
    selection = env.get("BIFF_PLUGINS")
    if "--plugins" in argv:
        selection = [*argv, ""][argv.index("--plugins") + 1]
    if "--no-plugin" in argv or env.get("BIFF_NO_PLUGIN") == "1":
        selection = "none"
    if selection is None:
        selected = set(case.path) | case.override.keys()
        selected -= {name for name, state in case.hosts.items() if state != "verified"}
    else:
        selected = set(selection.split(",")) & set(HOSTS)
    if (selected & {"claude", "devin", "opencode"}) - set(case.direct):
        selected.add("proxy")
    return selected


def deliveries(root: Path) -> list[Delivery]:
    log = root / "deliveries"
    return (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


def transport(box: Sandbox, output: str, selected: list[str]) -> Report:
    case, root = box.case, box.root
    rows = deliveries(root)
    claimed = names(output, "Verified bridges")
    session_ok = attributed(rows) and routed(root, claimed, rows)
    valid = True
    for host in claimed:
        name = "devin" if host == "devin" else "biff"
        profile = (box.home / PROFILE).with_name(f"{name}.toml")
        verified = root / f"validated-{name}"
        valid &= (
            profile.exists()
            and verified.exists()
            and profile.read_bytes() == verified.read_bytes()
        )
    bridges = [n for n in claimed if n in selected and valid and session_ok]
    result: Report = {"proxy": bool(bridges)}
    if isinstance(case.minimum, dict):
        binary = root / "version"
        result.update(
            bridges=bridges,
            proxyVersion=binary.read_text() if binary.exists() else None,
        )
    if isinstance(case.minimum, dict) or (
        len(selected) == 1 and "proxy" in allowed(case, case.argv, case.env)
    ):
        result["attributed"] = session_ok
    return result


def routed(root: Path, claimed: list[str], rows: list[Delivery]) -> bool:
    routes = root / "routes"
    if not routes.exists() or len(rows) != 2 * len(claimed):
        return False
    calls = {
        (s, a): host for host, s, a in map(json.loads, routes.read_text().splitlines())
    }
    hosts = [calls.get((s, a), "") for _, _, s, a, _, _ in sorted(rows)]
    return (
        len({row[2] for row in rows}) == len(rows)
        and hosts[::2] == hosts[1::2]
        and sorted(hosts[::2]) == sorted(claimed)
    )


def preview(box: Sandbox, output: str) -> Report:
    if box.case.hosts.get("devin") == "installed-disabled":
        result: Report = {"inventory": box.catalog.inventory()}
        for key in ("present", "installable", "installed", "active", "authenticated"):
            value = re.search(rf"(?m)^devin: .*?\b{key}=(true|false)\b", output)
            result[key] = value[1] == "true" if value else None
        return result
    return {"plan": names(output, "Selected plugins")}


def snapshot(home: Path) -> dict[str, tuple[int, bytes]]:
    return {
        str(p.relative_to(home.parent)): (p.lstat().st_mode, content(p))
        for base in (home, home.parent / "repo", home.parent / "runtime")
        for p in base.rglob("*")
        if not p.is_relative_to(home / ".punt-labs/biff/logs")
    }


def content(path: Path) -> bytes:
    if path.is_symlink():
        return bytes(path.readlink())
    return path.read_bytes() if path.is_file() else b""


def injected(root: Path, output: str, trace: str) -> str | None:
    killed = root / "killed"
    if killed.exists() and re.search(
        rf"(?m)^{killed.read_text()}\s+\+\+\+ killed by SIGKILL", trace
    ):
        return "interrupt-after-profile"
    if (
        (root / "invalid").exists()
        and "Plugin:" in output
        and "required check(s) failed" in output
    ):
        return (
            "edit-profile-before-doctor-failure"
            if (root / "edited").exists()
            else "doctor"
        )
    rows = sorted(deliveries(root))
    if "attribution" in output.lower() and overlap(rows):
        first, second = rows[:2]
        if first[2:4] == first[4:] == second[4:]:
            return "second-session-misattributed"
    return None


def recovery(
    box: Sandbox,
    output: str,
    trace: str,
    before: dict[str, tuple[int, bytes]],
    permitted: set[str],
) -> Report:
    root = box.root
    reached = injected(root, output, trace)
    recovered = True
    if (root / "killed").exists():
        recovered = box.run(["biff", "install", "--recover"]).returncode == 0
        box.audit.measure(root, (root / "trace").read_text(), permitted)
    restored = (
        recovered
        and before == snapshot(box.home)
        and box.run(["biff", "proxy-profile", "check"]).returncode == 0
        and box.run(["biff", "doctor"]).returncode == 0
    )
    result: Report = {
        "prior_mutation": "profile-replaced" if (root / "replaced").exists() else None,
        "fault_reached": reached,
        "restored": restored,
    }
    if box.case.fault == "edit-profile-before-doctor-failure":
        result["recovery"] = "biff.toml" in output and bool(
            re.search(
                r"inspect|compare|restore manually|biff install --recover", output, re.I
            )
        )
    return result
