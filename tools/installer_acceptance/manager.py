"""Entry point for private executables, including identity probes with a new HOME."""

from __future__ import annotations

import json
import os
import sys
from importlib.metadata import version
from pathlib import Path

from tools.installer_acceptance.native import REGISTRY, Catalog
from tools.installer_acceptance.proxy import PROFILE, proxy

VERSIONS = {
    "claude": "2.1.353 (Claude Code)",
    "devin": "devin 3000.17.20 (5f23852263c1)",
    "opencode": "opencode v2.6.4",
    "pi": "1.9.0",
}


def record(root: Path, event: str) -> None:
    with (root / "operations").open("a") as log:
        log.write(event + "\n")


def uv(root: Path, args: list[str], release: str) -> str:
    if args == ["tool", "dir", "--bin"]:
        return str(root / "bin")
    if args == ["tool", "list", "--show-version-specifiers"]:
        return f"punt-biff v{release} [required: =={release}]\n- biff\n- biffd"
    record(root, "uv")
    if args not in (
        ["tool", "install", "--force", f"punt-biff=={release}"],
        ["tool", "install", f"punt-biff=={release}"],
    ):
        raise ValueError("not a pinned wheel install")
    return ""


def doctor_fault(root: Path, home: Path) -> None:
    if not (root / "replaced").exists():
        return
    fault = (root / "fault").read_text()
    if fault == "edit-profile-before-doctor-failure":
        profile = home / PROFILE
        with profile.open("a") as stream:
            stream.write("# concurrent edit\n")
        (root / "edited").write_bytes(profile.read_bytes())
    if fault in ("doctor", "edit-profile-before-doctor-failure"):
        (home / REGISTRY).write_text('{"plugins":{}}')
        (root / "invalid").touch()


def query(catalog: Catalog, name: str, args: list[str], state: str) -> str | None:
    rows = catalog.rows(name)
    if name == "claude":
        if args == ["plugin", "marketplace", "list", "--json"]:
            market = catalog.market
            return json.dumps(
                [{"name": "punt-labs", "url": market.read_text()}]
                if market.exists()
                else []
            )
        if args == ["plugin", "list", "--json"]:
            if state == "blocked":
                return json.dumps(
                    [{"id": "biff@punt-labs", "scope": "managed", "enabled": False}]
                )
            return json.dumps([{"id": row["source"], **row} for row in rows])
    return other_query(catalog, name, args, state)


def other_query(catalog: Catalog, name: str, args: list[str], state: str) -> str | None:
    rows = catalog.rows(name)
    if name == "devin":
        if args == ["plugins", "install", "--help"]:
            return "devin plugins install SOURCE --local | --cloud --yes"
        if args == ["auth", "status"]:
            return "Not logged in" if state == "logged-out" else "Logged in"
        if args == ["plugins", "list"]:
            return "\n".join(
                (
                    f"biff unversioned {r['source']}"
                    if Path(r["source"]).is_absolute()
                    else f"biff ({r['scope']}) {r['source']}"
                )
                + ("" if r["enabled"] else " disabled")
                for r in rows
            )
    sources = [r["source"] for r in rows]
    if name == "opencode" and args == ["debug", "config", "--standalone"]:
        return json.dumps([{"info": {"plugins": sources}}])
    if (name, args) in (
        ("opencode", ["plugin", "list", "--standalone"]),
        ("pi", ["list", "--no-approve"]),
    ):
        return "\n".join(sources)
    return None


def run(root: Path, name: str, args: list[str], state: str, scope: str) -> str:
    if name == "mcp-proxy":
        return proxy(root, args, state)
    if name == "uv":
        return uv(root, args, version("punt-biff"))
    if args == ["--version"]:
        return "opencode v1.0.0" if state == "below-minimum" else VERSIONS[name]
    if name == "pi" and args[:1] == ["--help"]:
        return "pi calculator" if state == "calculator" else "pi - AI coding assistant"
    catalog = Catalog(
        root / "home", version("punt-biff"), version("punt-biff-claude-code"), scope
    )
    result = query(catalog, name, args, state)
    if result is not None:
        return result
    record(root, name)
    if (
        Path.cwd() != catalog.home
        or Path.home() != catalog.home
        or state in {"logged-out", "blocked", "calculator", "below-minimum"}
    ):
        raise ValueError("invalid host or project scope")
    change(catalog, name, args)
    return ""


def change(catalog: Catalog, name: str, args: list[str]) -> None:
    root = catalog.home.parent
    if name == "devin" and args == [
        "plugins",
        "install",
        "--local",
        str(catalog.home / "prior-plugin"),
    ]:
        if catalog.rows(name) or catalog.destination != "local":
            raise ValueError("expected an empty local slot")
        catalog.register(name)
        rows = catalog.rows(name)
        rows[0]["source"] = args[-1]
        catalog.store(name).write_text(json.dumps(rows))
    elif name == "claude" and args[:2] == ["plugin", "marketplace"]:
        catalog.marketplace(args[2:])
    else:
        catalog.change(name, args)
        if name == "devin" and "install" in args and (root / "fail-after-add").exists():
            (root / "fail-after-add").rename(root / "failed-add")
            raise ValueError("interrupted local installation")
        if name == "claude" and "install" in args:
            doctor_fault(root, catalog.home)


def main(state: str, scope: str) -> None:
    path = Path(sys.argv[0])
    root = path.parent.parent
    try:
        text = run(root, path.name, sys.argv[1:], state, scope)
    except ValueError:
        record(root, "rejected:" + path.name)
        raise SystemExit(1) from None
    if text:
        sys.stdout.write(text + os.linesep)
