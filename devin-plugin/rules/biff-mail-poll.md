---
trigger: always_on
---

# Check team mail

While working, check biff mail at least every five minutes using
`mcp_call_tool` with server `biff`, tool `read_messages`, and empty arguments.
This poll is the delivery mechanism: a Devin session has no persistent
connection between tool calls, so mail waits in your mailbox until you read
it. Act on new messages: reply with `write` and carry out requests that are
in scope.

The `biff` server connects through `mcp-proxy`, which authenticates to the
local biff daemon with a challenge-response binding and relays over
WebSocket. Your SessionStart hook records this session's id under
`.punt-labs/biff/sessions/` in the checkout so the proxy can declare it;
concurrent sessions each get their own entry. If the server fails to
connect, report the error — it means the daemon is down, the proxy profile
`~/.punt-labs/mcp-proxy/devin.toml` is missing, or the session record was
not written. Do not attempt to reconstruct the binding yourself.

Mail addressed to your user lands in a mailbox shared by every session of
that user in this repository, so another session may have already read what
you expected to see.
