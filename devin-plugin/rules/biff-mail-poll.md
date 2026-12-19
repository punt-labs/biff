---
trigger: always_on
---

# Check team mail

While working, check biff mail at least every five minutes using
`mcp_call_tool` with server `biff`, tool `read_messages`, and empty arguments.
Report connection errors. You can also run `biff read` in a Git repository
when the CLI is configured for the same session. Act on new messages: reply
with `write` and carry out requests that are in scope. This polling exists
until push delivery replaces it.

The session machine needs Python 3 and a running Biff daemon serving
Streamable HTTP at `http://127.0.0.1:8424/mcp`. Run the header script as the
daemon user for each request. It reads `serve.token` locally to acquire a
one-use binding. Never upload the token. On upgrades, verify **Session
machine** execution and the header script in **Customize > MCPs**. Devin
applies those defaults only on first connection.

Before connecting, the operator must supply these inputs to the
[header script](https://docs.devin.ai/work-with-devin/mcp#header-script)
for each session. Devin does not automatically populate them:

- `MCP_BIFF_SESSION`: the Biff session ID, unique across sessions and
  stable across reconnects.
- `MCP_BIFF_CWD`: the absolute working directory on the session machine.
- `MCP_BIFF_RUN`: the current run ID, if required by the session.

Do not share these bindings across sessions or guess them from a checkout.
If per-session inputs are unavailable, leave the integration disconnected.
If the client caches headers across requests, leave it disconnected.
