---
name: mesg
description: Allow or block incoming messages for this session.
---

# Mesg

Use `mcp_call_tool` with server `biff`, tool `mesg`. For `/biff:mesg on`
pass `{"enabled":true}`. For `off` pass `{"enabled":false}`. Otherwise
ask which setting is intended and change nothing. Return the confirmation
or refusal verbatim. Allowing messages does not authorize automatic turns.
