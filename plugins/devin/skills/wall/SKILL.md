---
name: wall
description: View the wall, post a team announcement or clear it.
---

# Wall

For a request limited to one repository, stop without calling any tool.
Explain that this command supports team broadcasts only.
Never treat `--repo` as message text or drop it to broadcast.
Ask about unknown options, an unclear audience or an empty post.

Use `mcp_call_tool` with server `biff`, tool `wall`:

- No arguments: empty arguments to show the current wall.
- Exactly `clear`: `clear=true`.
- A trailing duration such as `30m`, `2h`, or `1d`: set `duration` to that
  token and `message` to everything before it.
- Otherwise: set `message` to the entire argument string.

Before posting or clearing, show the exact message or action, duration
and audience. The default covers all visible repositories for one hour
when posting. Ask the operator to confirm; if anything changes, confirm
again. Viewing the wall needs no broadcast confirmation. Return the tool
output without reformatting. A refusal is not a successful broadcast.
