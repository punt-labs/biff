---
name: last
description: Show Biff session login and logout history.
---

# Last

Call `mcp_call_tool` with server `biff`, tool `last`. With no arguments
pass `{}`. For `/biff:last kai 5`, pass `{"user":"kai","count":5}`.
Either filter may be omitted. Ask before interpreting an ambiguous numeric
username. Require an integer count from 1 to 100. Return the result
verbatim; use `who` rather than history to find a current address.
