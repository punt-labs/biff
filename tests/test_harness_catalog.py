"""Check standalone artifacts from the same tracked roots consumers install."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest
import yaml

from biff.wire.session_routing import SessionRouting
from tests.test_devin_plugin import stub_attachment

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "directory", ["plugins/pi", "plugins/opencode", "tools/plugin-quality"]
)
@pytest.mark.parametrize("filename", ["package.json", "package-lock.json"])
def test_handoff_build_tracks_npm_inputs(directory: str, filename: str) -> None:
    workflow = ROOT / ".github/workflows/handoff-runtime.yml"
    config = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    patterns = config["on"]["pull_request"]["paths"]
    path = Path(directory) / filename
    assert any(path.full_match(pattern) for pattern in patterns)


@pytest.mark.parametrize("host", ["opencode", "pi"])
def test_lint_includes_plugin_docs_only(host: str) -> None:
    patterns = json.loads((ROOT / ".markdownlint-cli2.jsonc").read_text())["ignores"]
    plugin = Path("plugins") / host
    vendor = plugin / "node_modules/@example/package/README.md"
    assert any(vendor.full_match(pattern) for pattern in patterns)
    assert not any((plugin / "README.md").full_match(pattern) for pattern in patterns)


ROOTS = {
    "claude": "plugin",
    "devin": "devin-plugin",
    "pi": "plugins/pi",
    "opencode": "plugins/opencode",
}
PROFILE = "packages/punt-biff-cli/src/biff/cli/biff.toml"
COMMANDS = [
    "biff",
    "finger",
    "last",
    "mesg",
    "plan",
    "read",
    "talk",
    "tty",
    "wall",
    "who",
    "write",
]
SCRIPTS = [
    "post-bash",
    "post-claim",
    "pr-announce",
    "pre-compact",
    "pre-tool-gate",
    "pre-tool-stamp",
    "session-end",
    "session-init",
    "session-resume",
    "session-start",
    "suppress-output",
    "unread-nudge",
]
SECRET = re.compile(
    r"(?i)-----BEGIN .*?(?:PRIVATE KEY|NKEY SEED|NATS USER JWT)|"
    r"\bBearer\s+[a-z0-9._~-]+|://[^/\s]+@|\b(?:ghp_|github_pat_|sk-)[\w-]{12,}|"
    r"(?:token|password|secret|api[_-]?key|credentials?|seed|authorization)"
    r"[\"']?\s*[:=]\s*(?!string\b|tokens\[sessionID\]|z\.uuidv4\(\))"
    r"[\"']?(?!Bearer '\+ticket)[^\s\"'$(]"
)


def _text(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if not text.strip() or SECRET.search(text):
        pytest.fail(f"empty file or possible credential: {path.name}")
    return text


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    assert len(dict(pairs)) == len(pairs), "duplicate JSON key"
    return dict(pairs)


def _version(value: object) -> None:
    assert isinstance(value, str)
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", value)


def _inside(root: Path, relative: str) -> Path:
    assert re.fullmatch(r"[a-zA-Z0-9_.@/-]+", relative)
    assert not {"", ".", ".."}.intersection(relative.split("/"))
    path = root / relative
    assert path.resolve(strict=True) == path
    return path


@pytest.mark.parametrize("host", ["claude", "devin", "pi", "opencode"])
def test_catalog(host: str) -> None:
    catalog = json.loads(
        _text(ROOT / "plugins/catalog.json"), object_pairs_hook=_unique
    )
    assert type(catalog["schema_version"]) is int and catalog["schema_version"] == 1
    assert catalog["repository"] == "https://github.com/punt-labs/biff.git"
    assert catalog["product"] == "punt-biff"
    assert catalog["auth"] == "challenge-response"
    assert set(catalog) == {
        "schema_version",
        "repository",
        "product",
        "auth",
        "profiles",
        "required_capabilities",
        "harnesses",
    }
    assert catalog["harnesses"].keys() == ROOTS.keys()
    entry = catalog["harnesses"][host]
    assert entry["published_root"] == ROOTS[host]
    assert entry["source"] == ("plugin" if host == "claude" else f"plugins/{host}")
    native = host in {"pi", "opencode"}
    assert set(entry) == {
        *(["host_target", "node_minimum"] if native else []),
        *(["optional_runtimes"] if host == "devin" else []),
        "source",
        "published_root",
        "install",
        "version_source",
        "host_minimum",
        "dependencies",
        "profile",
        "transport",
        "features",
        "target_tier",
        "verified_tier",
        "artifact_check",
        "tested_capabilities",
    }
    for key in ("host_minimum", "dependencies", "features", "tested_capabilities"):
        assert isinstance(entry[key], list)
        assert all(
            re.fullmatch(r"(?:@opencode/)?[A-Za-z0-9-]+", item) for item in entry[key]
        )
    assert entry["host_minimum"] and "punt-biff" in entry["dependencies"]
    assert entry["target_tier"] == (2 if host == "devin" else 3)
    assert entry["verified_tier"] is None
    assert type(entry["artifact_check"]) is bool
    if host in {"claude", "devin"}:
        assert entry["artifact_check"] and entry["install"] == "git-subdir"
        assert entry["version_source"] == "pyproject.toml#project.version"
        assert entry["profile"] == ("biff" if host == "claude" else "devin")
        assert entry["transport"] == "stdio-websocket"
        assert entry["features"] and entry["tested_capabilities"] == (
            ["release-archive", "proxy-launch"]
            if host == "claude"
            else [
                "release-archive",
                "session-bootstrap",
                "session-attribution",
                "lifecycle-hooks",
                "output-carry",
                "simulated-wake-consent",
            ]
        )
        assert (ROOT / entry["published_root"] / "LICENSE").read_bytes() == (
            ROOT / "LICENSE"
        ).read_bytes()
    else:
        assert entry["install"] == ("pi-package" if host == "pi" else "npm")
        assert entry["version_source"] == "package.json#version"
        assert entry["artifact_check"]
        assert entry["profile"] is None
        assert entry["transport"] == ("native-cli" if host == "pi" else "native-mcp")
        if host == "opencode":
            assert "per-call-session" in catalog["required_capabilities"]["native-mcp"]
            assert "agent-tools" in entry["features"]
        assert entry["tested_capabilities"] == ["npm-pack", "entry-points"]
        assert entry["node_minimum"] == ("22.19.0" if host == "pi" else "22.23.0")
        assert set(catalog["required_capabilities"]["native-cli"]) == {
            "biff-on-path",
            "session-new",
            "explicit-session",
            "cwd",
        }
    if entry["artifact_check"]:
        assert _inside(ROOT, ROOTS[host]).is_dir()


def test_product_profile() -> None:
    catalog = json.loads(_text(ROOT / "plugins/catalog.json"))
    assert catalog["profiles"] == {
        "biff": {
            "distribution": "punt-biff-cli",
            "resource": PROFILE,
            "schema_versions": [1],
            "minimum_proxy_version": "0.7.0",
        },
        "devin": {
            "distribution": "devin-plugin",
            "resource": "devin-plugin/profile/devin.toml",
            "schema_versions": [1],
            "minimum_proxy_version": "0.7.0",
        },
    }
    for transport, extra in [
        ("stdio-websocket", {"run-directory", "http-hooks"}),
        ("streamable-http", {"loopback"}),
    ]:
        assert set(catalog["required_capabilities"][transport]) == extra | {
            "daemon-proof",
            "one-use-binding",
            "session",
            "cwd",
        }
    assert tomllib.loads(_text(_inside(ROOT, PROFILE))) == {
        "biff": {
            "version": 1,
            "auth": catalog["auth"],
            "discovery": "run-directory",
            "run_directory": ".punt-labs/biff/run",
            "token_file": "serve.token",
            "port_file": "serve.port",
            "proof_namespace": "biffd",
            "challenge_path": "/auth/challenge",
            "bind_path": "/auth/bind",
            "health_path": "/health",
            "transport": "websocket",
            "url": "/mcp",
            "harness": "claude",
            "session_header": "X-Biff-Session",
            "run_header": "X-Biff-Run",
            "cwd_header": "X-Biff-Cwd",
            "plugin_root_header": "X-Biff-Plugin-Root",
            "channel_flags_header": "X-Biff-Channel-Flags",
            "hooks": "http",
            "hook_path": "/hooks/{event}",
            "hook_mode": "wait",
        }
    }
    devin_profile = tomllib.loads(
        _text(_inside(ROOT, catalog["profiles"]["devin"]["resource"]))
    )
    assert devin_profile["devin"]["transport"] == "websocket"
    assert devin_profile["devin"]["url"] == "/mcp"


def _run(cwd: Path, *args: str, **env: str) -> bytes:
    return subprocess.run(  # noqa: S603
        args,
        cwd=cwd,
        check=True,
        timeout=30,
        stdout=subprocess.PIPE,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(cwd),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            **env,
        },
    ).stdout


def _extract(data: bytes, destination: Path) -> None:
    destination.mkdir()
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            assert member.isfile() or member.isdir(), "no links or special files"
            assert not {"", ".", ".."}.intersection(member.name.split("/"))
        archive.extractall(destination, filter="data")


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Run the real release script in a disposable checkout of tracked inputs."""
    repo = tmp_path_factory.mktemp("staging") / "repo"
    inputs = [
        "plugin",
        "devin-plugin",
        "plugins",
        "scripts/release-plugin.sh",
        "scripts/sync-devin.sh",
        "scripts/restore-dev-plugin.sh",
        "pyproject.toml",
    ]
    _run(ROOT, "git", "diff", "--exit-code", "--quiet", "--", *inputs)
    tree = _run(ROOT, "git", "write-tree").decode().strip()
    _extract(
        _run(
            ROOT,
            "git",
            "archive",
            tree,
            *inputs,
        ),
        repo,
    )
    _run(repo, "git", "init", "-q")
    _run(repo, "git", "config", "user.name", "Packaging Test")
    _run(repo, "git", "config", "user.email", "test@example.org")
    _run(repo, "git", "add", ".")
    _run(repo, "git", "commit", "-qm", "snapshot")
    manifest = repo / "plugin/.claude-plugin/plugin.json"
    plugin = json.loads(_text(manifest), object_pairs_hook=_unique)
    _version(plugin["version"])
    if plugin["name"] == "biff-dev":
        _commands(repo / "plugin", dev=True)
        _run(repo, "scripts/release-plugin.sh")
        _run(repo, "scripts/restore-dev-plugin.sh", "HEAD")
        assert json.loads(_text(manifest))["name"] == "biff-dev"
        _commands(repo / "plugin", dev=True)
    return repo


def _commands(root: Path, *, dev: bool) -> None:
    suffixes = ["", "-dev"] if dev else [""]
    commands = {f"{cmd}{suffix}" for cmd in COMMANDS for suffix in suffixes}
    assert {p.stem for p in (root / "commands").glob("*.md")} == commands
    for name in commands:
        text = _text(root / f"commands/{name}.md")
        prefix, meta, body = text.split("---", 2)
        assert not prefix and body.strip()
        namespace = "biff-dev" if name.endswith("-dev") else "biff"
        assert any(
            tool.startswith(f"mcp__plugin_{namespace}_tty__")
            for tool in yaml.safe_load(meta)["allowed-tools"]
        )


def _inventory(root: Path, expected: set[str]) -> None:
    files = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    assert files == expected | {"LICENSE"}
    assert (root / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    for name in files:
        path = _inside(root, name)
        text = _text(path)
        if path.suffix == ".json":
            assert json.loads(text, object_pairs_hook=_unique)
        if path.suffix == ".sh":
            _run(root, "bash", "-n", name)
        if path.suffix != ".jsonc":
            assert "../" not in text


def _claude(root: Path, version: str) -> None:
    manifest = ".claude-plugin/plugin.json"
    _inventory(
        root,
        {
            manifest,
            ".claude-plugin/agents/.markdownlint.jsonc",
            ".claude-plugin/agents/distributed-test-engineer.md",
            ".claude-plugin/agents/leak-hunter.md",
            "hooks/hooks.json",
            "hooks/repo-enabled.sh",
            "hooks/proxy-launch.sh",
            *(f"commands/{name}.md" for name in COMMANDS),
            *(f"hooks/{name}.sh" for name in SCRIPTS),
        },
    )
    _commands(root, dev=False)
    plugin = json.loads(_text(root / manifest))
    assert set(plugin) == {"name", "description", "version", "author", "mcpServers"}
    assert plugin["name"] == "biff" and plugin["version"] == version
    launcher = "${CLAUDE_PLUGIN_ROOT}/hooks/proxy-launch.sh"
    assert plugin["mcpServers"] == {
        "tty": {
            "command": launcher,
            "type": "stdio",
            "env": {"BIFF_CHANNEL_MODE": "1"},
            "args": [
                "--config",
                "${BIFF_PROXY_PROFILE:-biff}",
                "--profile-version",
                "1",
            ],
        }
    }
    events = json.loads(_text(root / "hooks/hooks.json"))["hooks"]
    commands = [
        hook["command"]
        for groups in events.values()
        for group in groups
        for hook in group["hooks"]
    ]
    assert set(commands) == {f"${{CLAUDE_PLUGIN_ROOT}}/hooks/{s}.sh" for s in SCRIPTS}
    for command in [launcher, *commands]:
        path = _inside(root, command.removeprefix("${CLAUDE_PLUGIN_ROOT}/"))
        assert os.access(path, os.X_OK), path.name
    proxy = root.parent / "mcp-proxy"
    proxy.write_text('#!/bin/sh\necho "$@"\n')
    proxy.chmod(0o700)
    output = _run(
        root,
        "hooks/proxy-launch.sh",
        "--config",
        "biff-dev-test",
        "--profile-version",
        "1",
        PATH=str(proxy.parent),
    )
    assert output.strip() == b"--config biff-dev-test --profile-version 1"


def test_devin_wake_runtime() -> None:
    entry = json.loads(_text(ROOT / "plugins/catalog.json"))["harnesses"]["devin"]
    assert "node" not in entry["dependencies"]
    runtime = entry["optional_runtimes"]["experimental-wake"]
    _version(runtime["node_minimum"])
    assert runtime["flags"] == ["--experimental-strip-types"]
    assert "biff-wake" not in _text(ROOT / "devin-plugin/hooks.json")
    assert "biff-wake" not in _text(ROOT / "devin-plugin/scripts/biff_session.py")
    if shutil.which("node"):
        _run(ROOT, "node", *runtime["flags"], "devin-plugin/scripts/biff-wake.ts")


def _devin(root: Path, version: str) -> None:
    manifest = ".devin-plugin/plugin.json"
    skills = [
        "who",
        "read",
        "write",
        "wall",
        "finger",
        "last",
        "plan",
        "tty",
        "mesg",
        "status",
        "talk",
        "wake",
    ]
    _inventory(
        root,
        {
            manifest,
            ".mcp.json",
            "hooks.json",
            "profile/devin.toml",
            "rules/biff-mail-poll.md",
            "scripts/biff_session.py",
            "scripts/biff_attach.py",
            "scripts/biff-tool-output.sh",
            "scripts/biff-wake.ts",
            *(f"skills/{name}/SKILL.md" for name in skills),
        },
    )
    plugin = json.loads(_text(root / manifest), object_pairs_hook=_unique)
    assert set(plugin) == {"name", "description", "author", "version"}
    assert plugin["name"] == "biff" and plugin["version"] == version
    prefix, meta, body = _text(root / "rules/biff-mail-poll.md").split("---", 2)
    assert (
        not prefix and body.strip() and yaml.safe_load(meta)["trigger"] == "always_on"
    )
    for name in skills:
        text = _text(root / f"skills/{name}/SKILL.md")
        prefix, meta, body = text.split("---", 2)
        assert not prefix and body.strip() and yaml.safe_load(meta)["name"] == name
        if name in {"read", "wake"}:
            metadata = yaml.safe_load(meta)
            assert metadata.get("triggers") == ["user"]
            assert "permissions" not in metadata and "allowed-tools" not in metadata
    servers = json.loads(_text(root / ".mcp.json"))["mcpServers"]
    assert set(servers) == {"biff"}
    server = servers["biff"]
    assert set(server) == {"command", "args"}
    assert server["command"] == "python3"
    assert server["args"] == [
        "-I",
        "-S",
        "${CLAUDE_PLUGIN_ROOT}/scripts/biff_session.py",
        "mcp",
    ]
    assert "url" not in server and "headerScript" not in server
    profile = tomllib.loads(_text(root / "profile/devin.toml"))["devin"]
    assert profile["transport"] == "websocket" and profile["url"] == "/mcp"
    events = json.loads(_text(root / "hooks.json"))
    assert {
        name: hook["command"].rsplit(" ", 1)[-1]
        for name, entries in events.items()
        for entry in entries
        for hook in entry["hooks"]
        if "biff_session.py" in hook["command"]
    } == {
        "SessionStart": "session-start",
        "UserPromptSubmit": "unread-nudge",
        "SessionEnd": "session-end",
        "PreToolUse": "check-mailbox",
    }
    command = events["SessionStart"][0]["hooks"][0]["command"]
    consumer = root.parent / "consumer"
    consumer.mkdir()
    display = events["PostToolUse"][0]["hooks"][0]["command"]
    for name in ("mcp__biff__read_messages", "mcp_call_tool"):
        payload = {
            "hook_event_name": "PostToolUse",
            "tool_name": name,
            "tool_response": {"success": True, "output": "mail\nprivate"},
            "tool_input": {"server_name": "biff", "tool_name": "read_messages"},
        }
        result = subprocess.run(  # noqa: S603
            ["/bin/sh", "-ec", display],
            cwd=consumer,
            check=True,
            timeout=10,
            env={"PATH": os.environ["PATH"], "DEVIN_PLUGIN_ROOT": str(root)},
            input=json.dumps(payload),
            capture_output=True,
            text=True,
        )
        assert "private" not in result.stdout
        notice = json.loads(result.stdout)["hookSpecificOutput"]
        assert "verbatim" in notice["additionalContext"]
    home = root.parent / "home"
    home.mkdir(mode=0o700)
    stub_attachment(home)
    proxy = home / "mcp-proxy"
    proxy.write_text(
        "#!/bin/sh\n"
        'if [ "$1 $2 $3 $4" = "--config devin --hook session-end" ]; then\n'
        '  cat >"$HOME/cleanup.json"; exit\n'
        "fi\n"
        '[ "$1 $2 $3 $4" = "--config devin --hook session-start" ] || exit 1\n'
        'cat >"$HOME/startup.json"\necho "private wall text"\n'
    )
    proxy.chmod(0o700)
    _run(consumer, "git", "init", "-q")
    enabled = consumer / ".punt-labs/biff/enabled"
    enabled.parent.mkdir(parents=True)
    enabled.touch()
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-ec", command],
        cwd=consumer,
        check=True,
        timeout=30,
        env={
            "PATH": f"{home}:{os.environ['PATH']}",
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "DEVIN_PROJECT_DIR": str(consumer),
            "DEVIN_PLUGIN_ROOT": str(root),
            "DEVIN_TRACEPARENT": (
                "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
            ),
        },
        input=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "release-check"}
        ),
        capture_output=True,
        text=True,
    )
    assert not result.stderr
    assert (home / "cleanup.json").read_bytes() == (home / "startup.json").read_bytes()
    assert "private wall text" not in result.stdout
    assert "biff doctor" in result.stdout and "unavailable" in result.stdout
    assert json.loads((home / "startup.json").read_text()) == {
        "session_id": "release-check",
        "cwd": str(consumer),
        "expected_session_key": SessionRouting("release-check").session_key("devin"),
    }
    assert not (consumer / ".punt-labs/biff/config.local.yaml").exists()
    assert not (consumer / ".punt-labs/ethos/identities/devin.yaml").exists()
    recorded = home / ".punt-labs/biff/devin/00f067aa0ba902b7"
    assert json.loads(recorded.read_text())["session_id"] == "release-check"
    installed = home / ".punt-labs/mcp-proxy/devin.toml"
    assert installed.read_bytes() == (root / "profile/devin.toml").read_bytes()
    assert installed.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("host", ["claude", "devin"])
def test_isolated_release(release: Path, tmp_path: Path, host: str) -> None:
    version = tomllib.loads((release / "pyproject.toml").read_text())["project"][
        "version"
    ]
    _version(version)
    root = tmp_path / "installed"
    _extract(_run(release, "git", "archive", f"HEAD:{ROOTS[host]}"), root)
    if host == "claude":
        _claude(root, version)
    else:
        _devin(root, version)


@pytest.mark.parametrize("host", ["pi", "opencode"])
def test_native_package(release: Path, tmp_path: Path, host: str) -> None:
    entry = json.loads(_text(ROOT / "plugins/catalog.json"))["harnesses"][host]
    package = tmp_path / "source"
    _extract(_run(release, "git", "archive", f"HEAD:{ROOTS[host]}"), package)
    assert not (package / "node_modules").exists()
    _run(
        package,
        "npm",
        "pack",
        "--ignore-scripts",
        "--offline",
        "--pack-destination",
        str(tmp_path),
        HOME=str(tmp_path),
    )
    (archive,) = tmp_path.glob("*.tgz")
    _extract(archive.read_bytes(), tmp_path / "installed")
    root = tmp_path / "installed/package"
    manifest = json.loads(_text(root / "package.json"), object_pairs_hook=_unique)
    lock = json.loads(_text(package / "package-lock.json"), object_pairs_hook=_unique)
    assert manifest == json.loads(_text(package / "package.json"))
    _version(manifest["version"])
    version = tomllib.loads((release / "pyproject.toml").read_text())["project"][
        "version"
    ]
    for record in (manifest, lock, lock["packages"][""]):
        assert record["name"] == f"@punt-labs/biff-{host}"
        assert record["version"] == version
    assert manifest["license"] == "MIT" and lock["lockfileVersion"] == 3
    for key in ("dependencies", "peerDependencies", "devDependencies", "engines"):
        assert lock["packages"][""].get(key) == manifest.get(key)
    if host == "pi":
        assert manifest["pi"]["extensions"] == ["./index.ts"]
        assert manifest["engines"]["node"] == ">=" + entry["node_minimum"]
        assert (
            manifest["devDependencies"]["@earendil-works/pi-coding-agent"]
            == entry["host_target"]
        )
        sources = {"index.ts"}
    else:
        assert manifest["exports"] == {
            ".": "./src/index.ts",
            "./tui": "./src/tui.ts",
            "./rpc": "./src/rpc.ts",
        }
        assert manifest["dependencies"]["@opencode/plugin"] == entry["host_target"]
        sources = {
            "src/index.ts",
            "src/mail.ts",
            "src/rpc.ts",
            "src/tui.ts",
            "src/daemon.ts",
            "src/sessions.ts",
            "src/stdio.mjs",
            "src/mcp.ts",
            "src/notices.ts",
            "src/actions.ts",
            "src/footer.ts",
            "src/panel.ts",
            "src/renderer.ts",
            "src/results.ts",
        }
    _inventory(root, {"package.json", "README.md", *sources})
    imports = set(manifest.get("dependencies", {})) | set(
        manifest.get("peerDependencies", {})
    )
    for name in sources:
        source = _inside(root, name)
        for spec in re.findall(r"""\bfrom\s+['"]([^'"]+)['"]""", _text(source)):
            if spec.startswith("./"):
                assert _inside(source.parent, spec[2:]).is_file()
            elif not spec.startswith("node:"):
                assert any(spec == dep or spec.startswith(dep + "/") for dep in imports)


@pytest.fixture
def bumped_repo(release: Path, tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    _run(tmp_path, "git", "clone", "--quiet", str(release), str(repo))
    _run(repo, "git", "config", "user.name", "Packaging Test")
    _run(repo, "git", "config", "user.email", "test@example.org")
    claude = repo / "plugin/.claude-plugin/plugin.json"
    claude.write_text(
        claude.read_text().replace('"name": "biff"', '"name": "biff-dev"')
    )
    project = repo / "pyproject.toml"
    current = tomllib.loads(project.read_text())["project"]["version"]
    future = f"{int(current.split('.')[0]) + 1}.0.0"
    project.write_text(project.read_text().replace(current, future, 1))
    command = repo / "plugin/commands/who-dev.md"
    command.write_text("development command\n")
    _run(repo, "git", "add", "plugin/commands/who-dev.md")
    _run(repo, "git", "commit", "-qam", "simulate version bump")
    return repo


@pytest.mark.parametrize(
    "name",
    [
        "plugin/commands/local-dev.md",
        "plugin/commands/ignored [local]-dev.md",
        "pyproject.toml",
        "plugin/.claude-plugin/plugin.json",
        "devin-plugin/.devin-plugin/plugin.json",
        "plugins/devin/.devin-plugin/plugin.json",
        "plugins/pi/package.json",
        "plugins/pi/package-lock.json",
        "plugins/opencode/package.json",
        "plugins/opencode/package-lock.json",
    ],
)
def test_untracked_release_input_fails_before_mutation(
    bumped_repo: Path, name: str
) -> None:
    repo = bumped_repo
    path = repo / name
    if path.exists():
        _run(repo, "git", "rm", "--cached", "--", name)
        _run(repo, "git", "commit", "-qm", "untrack release input")
    else:
        path.write_text("local command\n")
    if "ignored" in name:
        (repo / ".git/info/exclude").write_text("/plugin/commands/ignored*\n")
        _run(repo, "git", "check-ignore", name)
    before = _run(repo, "git", "rev-parse", "HEAD")
    original = path.read_bytes()
    with pytest.raises(subprocess.CalledProcessError):
        _run(repo, "scripts/release-plugin.sh")
    assert path.read_bytes() == original
    assert _run(repo, "git", "rev-parse", "HEAD") == before
    assert not _run(repo, "git", "status", "--porcelain", "-uno")
    _run(repo, "git", "add", "-f", "--", name)
    _run(repo, "git", "commit", "-qm", "track release input")
    _run(repo, "scripts/release-plugin.sh")
    assert not _run(repo, "git", "status", "--porcelain")


def _reject(repo: Path, edits: str = "") -> Path:
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nset -eu\n" + edits + "\nexit 1\n")
    hook.chmod(0o700)
    with pytest.raises(subprocess.CalledProcessError):
        _run(repo, "scripts/release-plugin.sh")
    return hook


def test_rejected_release_can_retry(bumped_repo: Path) -> None:
    repo = bumped_repo
    before = _run(repo, "git", "rev-parse", "HEAD")
    hook = _reject(repo)
    assert _run(repo, "git", "rev-parse", "HEAD") == before
    assert not _run(repo, "git", "status", "--porcelain")
    hook.unlink()
    _run(repo, "scripts/release-plugin.sh")
    assert _run(repo, "git", "rev-parse", "HEAD^") == before
    assert not _run(repo, "git", "status", "--porcelain")


def test_rejected_release_preserves_edits(bumped_repo: Path) -> None:
    repo = bumped_repo
    _reject(
        repo,
        """
echo staged > plugins/pi/package.json
git add plugins/pi/package.json
echo unstaged > plugins/opencode/package-lock.json
echo unrelated > plugins/README.md
git add plugins/README.md
echo local > plugin/commands/who-dev.md
echo untouched > scratch
""",
    )
    assert _run(repo, "git", "show", ":plugins/pi/package.json") == b"staged\n"
    assert (repo / "plugins/opencode/package-lock.json").read_text() == "unstaged\n"
    assert _run(repo, "git", "show", ":plugins/README.md") == b"unrelated\n"
    assert (repo / "plugin/commands/who-dev.md").read_text() == "local\n"
    assert (repo / "scratch").read_text() == "untouched\n"
    assert not _run(
        repo,
        "git",
        "diff",
        "HEAD",
        "--",
        "plugins/pi/package-lock.json",
        "plugins/opencode/package.json",
        "plugin/.claude-plugin/plugin.json",
        "devin-plugin/.devin-plugin/plugin.json",
        "plugins/devin/.devin-plugin/plugin.json",
    )


def test_devin_distribution_matches_source(release: Path) -> None:
    """Git tree equality covers hidden files, contents and executable modes."""
    for tree in ("HEAD", _run(release, "git", "write-tree").decode().strip()):
        assert _run(release, "git", "rev-parse", f"{tree}:plugins/devin") == _run(
            release, "git", "rev-parse", f"{tree}:devin-plugin"
        )


def test_sync_devin_stages_only_the_source_tree(bumped_repo: Path) -> None:
    repo = bumped_repo
    script = "scripts/sync-devin.sh"
    source = repo / "plugins/devin"
    (source / "scripts/new.sh").write_text("#!/bin/sh\nexit 0\n")
    (source / "scripts/new.sh").chmod(0o755)
    (source / "rules/biff-mail-poll.md").unlink()
    _run(repo, "git", "add", "plugins/devin")
    with pytest.raises(subprocess.CalledProcessError):
        _run(repo, script, "--check")
    _run(repo, script, "--write")
    _run(repo, script, "--check")
    assert (repo / "devin-plugin/scripts/new.sh").stat().st_mode & 0o111
    assert not (repo / "devin-plugin/rules/biff-mail-poll.md").exists()
    assert not _run(repo, "git", "diff", "HEAD", "--", "plugin")


def test_release_refuses_devin_drift_before_mutation(bumped_repo: Path) -> None:
    source = bumped_repo / "plugins/devin/hooks.json"
    source.write_text("{}\n")
    _run(bumped_repo, "git", "commit", "-qam", "change only the source")
    before = _run(bumped_repo, "git", "rev-parse", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        _run(bumped_repo, "scripts/release-plugin.sh")
    assert _run(bumped_repo, "git", "rev-parse", "HEAD") == before
    assert not _run(bumped_repo, "git", "status", "--porcelain")


def test_sync_devin_preserves_local_distribution_edits(bumped_repo: Path) -> None:
    path = bumped_repo / "devin-plugin/hooks.json"
    path.write_text("local\n")
    for staged in (False, True):
        if staged:
            _run(bumped_repo, "git", "add", "devin-plugin/hooks.json")
        with pytest.raises(subprocess.CalledProcessError):
            _run(bumped_repo, "scripts/sync-devin.sh", "--write")
        assert path.read_text() == "local\n"


def test_release_updates_native_versions(release: Path, bumped_repo: Path) -> None:
    repo = bumped_repo
    future = tomllib.loads((repo / "pyproject.toml").read_text())["project"]["version"]
    _run(repo, "scripts/release-plugin.sh")
    path = "devin-plugin/.devin-plugin/plugin.json"
    previous_plugin = json.loads(_text(release / path))
    previous_plugin["version"] = future
    assert json.loads(_run(repo, "git", "show", f"HEAD:{path}")) == previous_plugin
    assert _run(repo, "git", "rev-parse", "HEAD:plugins/devin") == _run(
        repo, "git", "rev-parse", "HEAD:devin-plugin"
    )
    for host in ("pi", "opencode"):
        directory = ROOTS[host]
        manifest = json.loads(
            _run(repo, "git", "show", f"HEAD:{directory}/package.json")
        )
        lock = json.loads(
            _run(repo, "git", "show", f"HEAD:{directory}/package-lock.json")
        )
        assert (
            manifest["version"]
            == lock["version"]
            == lock["packages"][""]["version"]
            == future
        )
        previous = json.loads((release / directory / "package-lock.json").read_text())
        previous["version"] = previous["packages"][""]["version"] = future
        assert lock == previous


@pytest.mark.parametrize("bad", ["invalid", "9999.0.0", None])
def test_invalid_devin_version_stops_release(
    bumped_repo: Path, bad: str | None
) -> None:
    path = bumped_repo / "devin-plugin/.devin-plugin/plugin.json"
    plugin = json.loads(_text(path))
    if bad is None:
        plugin.pop("version", None)
    else:
        plugin["version"] = bad
    path.write_text(json.dumps(plugin))
    _run(bumped_repo, "git", "commit", "-qam", "invalid Devin release input")
    before = _run(bumped_repo, "git", "rev-parse", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        _run(bumped_repo, "scripts/release-plugin.sh")
    assert _run(bumped_repo, "git", "rev-parse", "HEAD") == before
    assert not _run(bumped_repo, "git", "status", "--porcelain")


@pytest.mark.parametrize("value", ["dev", "1.0", "1.2.03", "1.2.3\n", "v1.2.3", 1])
def test_invalid_versions(value: object) -> None:
    with pytest.raises(AssertionError):
        _version(value)


@pytest.mark.parametrize("value", ["/etc/passwd", "../src", "a/../b", "a\\b"])
def test_unsafe_paths(tmp_path: Path, value: str) -> None:
    with pytest.raises(AssertionError):
        _inside(tmp_path, value)


@pytest.mark.parametrize("value", ['{"token": "example"}', "Bearer abc", "seed=x"])
def test_credentials(tmp_path: Path, value: str) -> None:
    path = tmp_path / "profile"
    path.write_text(value)
    with pytest.raises(pytest.fail.Exception, match="credential"):
        _text(path)


@pytest.mark.parametrize(
    ("file", "replacement"),
    [
        ("skills/read/SKILL.md", None),
        ("rules/biff-mail-poll.md", "invalid rule"),
        (".mcp.json", "{"),
        (".devin-plugin/plugin.json", '{"name":"biff","version":"invalid"}'),
        (".devin-plugin/plugin.json", '{"name":"biff","path":"/tmp/external"}'),
    ],
)
def test_invalid_artifact(
    release: Path, tmp_path: Path, file: str, replacement: str | None
) -> None:
    root = tmp_path / "broken"
    _extract(_run(release, "git", "archive", "HEAD:devin-plugin"), root)
    if replacement is None:
        (root / file).unlink()
    else:
        (root / file).write_text(replacement)
    version = tomllib.loads(_text(release / "pyproject.toml"))["project"]["version"]
    with pytest.raises((AssertionError, ValueError)):
        _devin(root, version)


@pytest.mark.parametrize("wrong", [None, "9999.0.0"])
def test_devin_archive_requires_project_version(
    release: Path, tmp_path: Path, wrong: str | None
) -> None:
    root = tmp_path / "broken"
    _extract(_run(release, "git", "archive", "HEAD:devin-plugin"), root)
    path = root / ".devin-plugin/plugin.json"
    plugin = json.loads(_text(path))
    if wrong is None:
        plugin.pop("version", None)
    else:
        plugin["version"] = wrong
    path.write_text(json.dumps(plugin))
    version = tomllib.loads(_text(release / "pyproject.toml"))["project"]["version"]
    with pytest.raises(AssertionError):
        _devin(root, version)
