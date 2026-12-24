---
name: plan
description: Publish or clear this session's one-line team status.
---

# Plan

Use `mcp_call_tool` with server `biff`, tool `plan`, `source="manual"`
and the entire supplied line as `message`. This is public to teammates.
For example, `/biff:plan reviewing the release` publishes that status.
Only an explicit clear request sends an empty string. With no text ask
for a status instead. Do not invent, truncate or publish private details.
Return the tool's confirmation or refusal verbatim.
