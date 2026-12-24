---
name: wall
description: View the wall or confirm a broadcast to one or all visible repositories.
---

# Wall

Use `mcp_call_tool` with server `biff`, tool `wall`. For a post or clear,
an optional leading `--repo SLUG` restricts the action to that repository.
For example, `/biff:wall --repo punt-labs__biff release ready 30m` uses
`repo="punt-labs__biff"`, `message="release ready"` and `duration="30m"`.
Remove the scope from the message. Ask about missing or ambiguous scopes,
unknown options or an empty post. Never retry a refusal as a wider broadcast.

Parse the remaining arguments as follows:

- No arguments and no scope: empty arguments to show the current wall.
- Exactly `clear`: `clear=true`.
- A trailing duration such as `30m`, `2h`, or `1d`: set `duration` to that
  token and `message` to everything before it.
- Otherwise: set `message` to the entire argument string.

Before posting or clearing, show the exact message or action, duration
and audience. The default covers all visible repositories for one hour
when posting. Ask the operator to confirm; if anything changes, confirm
again. Viewing the wall needs no broadcast confirmation. Return the tool
output without reformatting. A refusal is not a successful broadcast.
