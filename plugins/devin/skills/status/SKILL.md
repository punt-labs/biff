---
name: status
description: Check Biff activation and the attached mailbox without reading mail.
---

# Status

Call `mcp_call_tool` with server `biff`, tool `status`, arguments `{}`.
Return the result verbatim. `Biff mailbox:` reports the attached address,
not proof of ownership, connectivity to peers or automatic wake. Do not
infer an address from the roster or checkout. If the tool is missing
or denied, report that instead of enabling Biff or switching to a CLI.
