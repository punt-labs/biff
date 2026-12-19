#!/usr/bin/env bash
# Install and exercise a release wheel without using the checkout or a relay.
# Usage: bash scripts/smoke-release.sh candidate VERSION WHEEL...
#        bash scripts/smoke-release.sh published VERSION
set -euo pipefail

usage() {
  printf '%s\n' 'Usage: smoke-release.sh candidate VERSION WHEEL... | published VERSION'
}

fail() {
  printf 'biff %s smoke failed (%s): %s\n' "$channel" "$version" "$*" >&2
  exit 1
}

if [[ "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi
channel="release"
version=${2:-}
case "${1:-}:$#" in
  candidate:[0-2])
    channel="candidate wheels"
    fail "Pass the candidate wheels: punt-biff and every distribution it needs"
    ;;
  candidate:*)
    channel="candidate wheels"
    packages=()
    for wheel in "${@:3}"; do
      wheel_dir=$(cd -- "$(dirname -- "$wheel")" && pwd -P) || fail "Cannot resolve the candidate wheel path"
      resolved="$wheel_dir/$(basename -- "$wheel")"
      [[ -f "$resolved" && "$resolved" == *.whl ]] || fail "Expected an existing wheel"
      packages+=("$resolved")
    done
    ;;
  published:2)
    channel="production PyPI"
    packages=(
      "punt-biff==$version"
      "punt-biff-wire==$version"
      "punt-biff-client==$version"
      "punt-biff-daemon==$version"
      "punt-biff-claude-code==$version"
      "punt-biff-harness==$version"
      "punt-biff-cli==$version"
      "punt-biff-testing==$version"
    )
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
[[ "$version" =~ ^[0-9][0-9A-Za-z.!+_-]*$ ]] || fail "Expected a PEP 440 version without its v prefix"
printf 'Testing punt-biff %s from %s\n' "$version" "$channel"

work=$(mktemp -d)
daemon_pid=""
cleanup() {
  if [[ -n "$daemon_pid" ]]; then
    kill "$daemon_pid" 2>/dev/null || true
    wait "$daemon_pid" 2>/dev/null || true  # let biffd finish before its HOME goes
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT
cd "$work"
uv_bin=$(command -v uv) || fail "uv is required"
clean=(env -i "PATH=$PATH" "HOME=$HOME")
"${clean[@]}" "$uv_bin" --no-config venv --quiet --python 3.13 venv
python="$work/venv/bin/python"
install=("${clean[@]}" "$uv_bin" --no-config pip install --quiet --python "$python" --default-index https://pypi.org/simple/)
if [[ "$channel" == "production PyPI" ]]; then
  for attempt in {1..5}; do
    if "${install[@]}" --refresh-package punt-biff --only-binary punt-biff "${packages[@]}" packaging; then
      break
    fi
    [[ "$attempt" != 5 ]] || fail "Could not install the tagged version from PyPI"
    sleep 15
  done
else
  "${install[@]}" "${packages[@]}" packaging
fi

# A fresh HOME and git repo with no relay configured, so the CLI and the MCP
# server resolve the same default relay: the local relay, with no network.
mkdir "$work/home" "$work/repo"
isolated=(env -i "PATH=$work/venv/bin:/usr/bin:/bin" "HOME=$work/home" "USER=bob" "PUNT_TELEMETRY=off"
  "GIT_CONFIG_GLOBAL=/dev/null" "GIT_CONFIG_SYSTEM=/dev/null")
cd "$work/repo"
"${isolated[@]}" git init --quiet
"${isolated[@]}" git remote add origin https://github.com/punt-labs/biff-release-smoke.git
biff=("${isolated[@]}" "$work/venv/bin/biff")

# The CLI is a client of biffd. Serve one on a free port in the isolated HOME, so
# the smoke neither installs a service nor leaves a daemon behind.
"${biff[@]}" daemon serve --port 0 >"$work/biffd.log" 2>&1 &
daemon_pid=$!
port_file="$work/home/.punt-labs/biff/run/serve.port"
for _ in $(seq 1 600); do
  [[ -f "$port_file" ]] && break
  kill -0 "$daemon_pid" 2>/dev/null || fail "biffd exited during startup: $(cat "$work/biffd.log")"
  sleep 0.1
done
[[ -f "$port_file" ]] || fail "biffd did not publish its port in 60 seconds: $(cat "$work/biffd.log")"

actual=$("${biff[@]}" version) || fail "Installed biff version command failed"
actual=${actual#biff }
"$python" -I -c 'import sys; from packaging.version import Version; sys.exit(Version(sys.argv[1]) != Version(sys.argv[2]))' \
  "$actual" "$version" || fail "Expected installed CLI version $version, got $actual"

cli_body="The release canary lives in the blue observatory."
"${biff[@]}" --user alice write bob "$cli_body" >/dev/null || fail "Installed CLI could not send a message"
"${isolated[@]}" "$python" -I - >"$work/library.json" <<'PY' || fail "Installed library could not read the inbox"
import asyncio
import json
from pathlib import Path
from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.wire.run_dir import RunDir

async def preview():
    identity = ClientIdentity(client="cli", session_id="wheel-preview", cwd=str(Path.cwd()), user="bob")
    client = await DaemonClient.connect(run_dir=RunDir.default(), identity=identity)
    try:
        held = await client.request_held("read")
        print(json.dumps(held.result["data"]))
    finally:
        # Leave delivery unconfirmed so the executable reads the same batch.
        await client.close()

asyncio.run(preview())
PY
"${biff[@]}" --json --user bob read >"$work/inbox.json" || fail "Installed CLI could not read the inbox"
"$python" -I - "$work/inbox.json" "$cli_body" <<'PY' || fail "CLI read did not return the message alice sent"
import json
import sys
from pathlib import Path

path, body = sys.argv[1:]
messages = json.loads(Path(path).read_text())
if messages != json.loads(Path(path).with_name("library.json").read_text()):
    sys.exit("Installed CLI and library disagree on the same mail batch")
sys.exit(0 if any(m["from_user"] == "alice" and m["body"] == body for m in messages) else 1)
PY
printf 'PASS: punt-biff %s from %s (installed CLI write → read)\n' "$version" "$channel"

"${biff[@]}" enable --scope project >/dev/null || fail "Installed CLI could not enable biff in the repo"
mcp_body="The MCP canary lives in the red lighthouse."
"${biff[@]}" --user alice write bob "$mcp_body" >/dev/null || fail "Installed CLI could not send the MCP message"
"${isolated[@]}" "$python" -I - "$mcp_body" <<'PY' ||
import asyncio
from importlib.util import find_spec
import sys
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from biff.wire.run_dir import RunDir
from biff.wire.frame_proof import Challenge, Handshake, Proof

body = sys.argv[1]
for module in ("daemon_descriptions", "handshake_delivery", "tool_list_send", "mcp_assembly"):
    if find_spec("biff.mcp." + module) is not None:
        sys.exit(f"Unexpected legacy stdio module in daemon wheel: {module}")


async def main() -> None:
    run = RunDir.default()
    headers = {"X-Biff-Cwd": str(Path.cwd()), "X-Biff-Session": "wheel-test"}
    base = f"http://127.0.0.1:{run.read_port()}"
    url = base + "/mcp"
    async def authorize(request):
        if str(request.url) != url:
            raise ValueError("unexpected MCP destination")
        challenge = Challenge.fresh()
        token = run.read_token()
        async with httpx2.AsyncClient(base_url=base, trust_env=False) as auth:
            response = await auth.post("/auth/challenge", json=challenge.model_dump())
            proof = Proof.model_validate_json(response.raise_for_status().content)
            scoped = f"127.0.0.1:{run.read_port()}:{challenge.client_nonce}"
            if not Handshake.matches(proof.mac, Handshake.daemon_mac(token, scoped, proof.daemon_nonce)):
                raise ValueError("invalid daemon proof")
            mac = Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce)
            reply = await auth.post("/auth/bind", json={"daemon_nonce": proof.daemon_nonce, "mac": mac})
            request.headers["Authorization"] = "Bearer " + reply.raise_for_status().json()["binding"]
    async with (
        httpx2.AsyncClient(headers=headers, trust_env=False, event_hooks={"request": [authorize]}) as http,
        streamable_http_client(url, http_client=http) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        names = {tool.name for tool in (await session.list_tools()).tools}
        if "read_messages" not in names:
            sys.exit(f"MCP server did not list read_messages: {sorted(names)}")
        result = await session.call_tool("read_messages", {})
        text = "".join(getattr(part, "text", "") for part in result.content)
        if result.is_error or body not in text:
            sys.exit(f"MCP read_messages did not return the message: {text!r}")


asyncio.run(asyncio.wait_for(main(), timeout=60))
PY
  fail "Installed daemon could not read the message over MCP HTTP"
printf 'PASS: punt-biff %s from %s (installed MCP HTTP read_messages)\n' "$version" "$channel"
