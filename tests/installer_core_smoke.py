"""Exercise install.sh with real offline uv, then probe the installed daemon."""

from __future__ import annotations

import json
import sys
import time
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from biff.wire.process_run import ProcessRun
from biff.wire.run_dir import RunDir
from biff.wire.supervision.health import HealthProbe, HealthUnavailableError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.installer_acceptance.native import ROOT
from tools.installer_acceptance.sandbox import Case, Sandbox, executable


def bootstrap(box: Sandbox) -> None:
    box.prepare_paths()
    del box.env["PYTHONPATH"]
    uv = executable("uv")
    (box.bin / "uv").symlink_to(uv)
    wheels = list((ROOT / ".tmp/smoke-dist").glob("*.whl"))
    assert wheels
    constraints = box.root / "constraints.txt"
    constraints.write_text(
        "".join(
            f"{wheel.name.partition('-')[0]} @ {wheel.as_uri()}\n" for wheel in wheels
        )
    )
    box.env.update(
        UV_CACHE_DIR=ProcessRun([uv, "cache", "dir"], timeout=5).require_text().strip(),
        UV_TOOL_DIR=str(box.root / "tools"),
        UV_TOOL_BIN_DIR=str(box.bin),
        UV_PYTHON=str(Path(sys.executable).resolve()),
        UV_CONSTRAINT=str(constraints),
        UV_NO_CONFIG="1",
    )
    assert not (box.bin / "biff").exists()
    result = box.install(box.case.argv, {})
    assert result.returncode == 0 and box.core_healthy(result.stdout), result.stdout
    tool = box.root / "tools/punt-biff"
    for name in ("biff", "biffd"):
        assert (box.bin / name).samefile(tool / "bin" / name)
    sources = tool.glob(
        "lib/python*/site-packages/punt_biff*.dist-info/direct_url.json"
    )
    assert {json.loads(p.read_text())["url"] for p in sources} == {
        wheel.as_uri() for wheel in wheels
    }
    sys.stdout.write("Fresh offline install.sh bootstrap passed\n")


def daemon_health(box: Sandbox) -> None:
    run = RunDir(box.home / ".punt-labs/biff/run")
    assert not run.port_path.exists()
    # Keep the daemon as our child (-D) and deny outbound connections while
    # allowing the ephemeral loopback listener to accept the health request.
    daemon = ProcessRun(
        [
            executable("strace"),
            "-D",
            "-f",
            "--kill-on-exit",
            "-e",
            "trace=connect",
            "-e",
            "inject=connect:error=ECONNREFUSED",
            "-o",
            str(box.root / "daemon.trace"),
            str(box.bin / "biffd"),
            "--port",
            "0",
        ],
        env=box.env,
        cwd=box.repo,
        timeout=None,
    ).spawn_detached()
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert daemon.poll() is None, f"biffd exited {daemon.returncode}"
            if run.port_path.exists():
                try:
                    health = HealthProbe(run.read_port()).fetch(timeout=1)
                except HealthUnavailableError:
                    pass
                else:
                    assert health.pid == daemon.pid
                    assert health.version == version("punt-biff-daemon")
                    run.read_token()
                    sys.stdout.write(
                        f"biffd {health.version} /health passed (pid {health.pid})\n"
                    )
                    break
            time.sleep(0.05)
        else:
            raise TimeoutError("installed biffd never answered /health")
        daemon.terminate()
        assert daemon.wait(timeout=10) == 0
        assert not run.port_path.exists()
    finally:
        if daemon.poll() is None:
            daemon.kill()
            daemon.wait(timeout=5)


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / ".tmp") as directory:
        sandbox = Sandbox(Path(directory), Case(["--plugins", "none"]))
        bootstrap(sandbox)
        daemon_health(sandbox)
