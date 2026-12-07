---
description: Start a real-time conversation with a teammate or agent
argument-hint: "user [message]"
allowed-tools: ["ToolSearch", "mcp__plugin_biff-dev_tty__talk", "mcp__plugin_biff-dev_tty__talk_end", "mcp__plugin_biff-dev_tty__talk_read"]
---
<!-- markdownlint-disable MD041 -->

## Input

Arguments: $ARGUMENTS

Parse as: first token is the recipient username (strip leading `@` if present), remaining tokens are the opening message (optional).

Examples:

- `kai` → `to="kai"`
- `kai hey, got a minute?` → `to="kai"`, `message="hey, got a minute?"`

## Task

1. Call `mcp__plugin_biff-dev_tty__talk` with the parsed values.
2. When a talk notification says a partner's message is waiting, call `mcp__plugin_biff-dev_tty__talk_read` and show the returned lines. Without live channels, call `talk_read` when the user asks or when `/biff-dev:read-dev` reports talk activity.
3. When the user wants to reply, send the reply text with `mcp__plugin_biff-dev_tty__talk` to the connected partner's session address (the `<user>:<tty>` that `talk_read` prints), not with `write`.
4. When the user says to stop, call `mcp__plugin_biff-dev_tty__talk_end`.

If `$ARGUMENTS` is "end", call `mcp__plugin_biff-dev_tty__talk_end` directly.

Do not repeat or reformat tool output — it is already formatted by hooks.
