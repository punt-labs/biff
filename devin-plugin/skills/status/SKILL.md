---
name: status
description: Check Biff activation in this checkout without changing it.
---

# Status

Call `mcp_call_tool` with server `biff`, tool `status`, arguments `{}`.
Return the result verbatim. This reports checkout activation, not mailbox
ownership, connectivity to peers or automatic wake. If the tool is missing
or denied, report that instead of enabling Biff or switching to a CLI.
