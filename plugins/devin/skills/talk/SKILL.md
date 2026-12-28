---
name: talk
description: Invite, accept, read, send, cancel or end a live Biff conversation.
---

# Talk

Use `mcp_call_tool` with server `biff` only. Talk is ephemeral, not
durable mail. Verify the peer's exact `user:tty` with `who`. Ask for a
choice if ambiguous.

- `read` or no arguments: `talk_read` with `{}` consumes queued activity
  and shows pending invites. `listen` uses `talk_listen` with `timeout=30`
  once. Do not start a loop.
- `invite kai:review [line]`: call `talk` with `to="kai:review"` and
  optional `message`. If an incoming invite exists, this accepts it.
- `accept kai:review`: check `talk_read` for a matching pending invite.
  If missing or expired, stop. Explain that `talk` can start a new invite
  if it expires during acceptance. Call `talk` with
  `to="kai:review"`. Report whether the result says invited or connected.
- `decline`: do not call `talk`, `talk_end` or `write`. There is no remote decline
  tool. Leave the invitation unanswered until it expires or the caller cancels.
  Tell the user the caller has not been notified. Do not end another chat.
- `send kai:review Ready?`: use `talk` with the connected peer as `to`
  and the complete line as `message`. If not connected, say so and do not
  invite; `invite` starts one. Never substitute durable mail.
- `cancel` withdraws this session's outgoing invitation. `end` hangs up
  its active conversation. `talk_end` cannot be undone, so call `talk_read`
  first: its last line says "Invited <peer>; waiting for them to accept." or
  "In a talk with <peer>." and nothing when idle. If that state does not match
  the verb (cancel needs an invitation, end needs a talk) or the named peer,
  say so without calling `talk_end`. Otherwise call `talk_end` with `{}`.

Return results verbatim. Report denied tools, unsupported relays, failed
sends and local-only hangups. Do not infer delivery or retry on uncertainty.
