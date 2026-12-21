# shellcheck shell=bash
python3 -I -S - "$MCP_BIFF_SESSION" "$MCP_BIFF_CWD" "$MCP_BIFF_RUN" <<'PY'
import hmac, http.client, json, pathlib, re, secrets, sys
session, cwd, run = sys.argv[1:]
identifier = re.compile(r'[A-Za-z0-9_-]{1,128}')
if not identifier.fullmatch(session) or (run and not identifier.fullmatch(run)):
    sys.exit('Invalid Biff session or run ID')
if not cwd.startswith('/') or not cwd.isprintable() or cwd != cwd.rstrip():
    sys.exit('Expected an absolute Biff working directory')
def post(path, **body):
    conn = http.client.HTTPConnection('127.0.0.1', 8424, timeout=3)
    try:
        conn.request('POST', '/auth/' + path, json.dumps(body), {'Content-Type':'application/json'})
        reply = conn.getresponse()
        if reply.status != 200: sys.exit('Biff authentication failed')
        return json.loads(reply.read(4096))
    finally:
        conn.close()
token = (pathlib.Path.home() / '.punt-labs/biff/run/serve.token').read_bytes().strip()
client = secrets.token_hex(16)
proof = post('challenge', client_nonce=client)
nonce = proof['daemon_nonce']
if not token or not re.fullmatch('[0-9a-f]{32}', nonce): sys.exit('Invalid Biff challenge')
def mac(data): return hmac.digest(token, data.encode(), 'sha256').hex()
if not hmac.compare_digest(proof['mac'], mac('biffd-daemon-v1127.0.0.1:8424:'+client+nonce)): sys.exit('Invalid Biff proof')
ticket = post('bind', daemon_nonce=nonce, mac=mac('biffd-client-v1'+nonce+client))['binding']
if not identifier.fullmatch(ticket): sys.exit('Invalid Biff binding')
headers = {'Authorization': 'Bearer '+ticket, 'X-Biff-Session': session, 'X-Biff-Cwd': cwd}
if run:
    headers['X-Biff-Run'] = run
print(json.dumps(headers))
PY

