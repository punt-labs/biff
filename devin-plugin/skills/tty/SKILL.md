---
name: tty
description: Name this session for direct messages.
---

# Tty

Use `mcp_call_tool` with server `biff`, tool `tty`, and `name` set to
the requested session name (at most 20 characters). `/biff:tty review`
requests `review`. Pass `name=""` only for an explicit request to assign
the next automatic name. With no argument show `who` instead. A rename
changes the address, not the account. Report collisions or refusals;
never silently choose another name. Return the result verbatim.
