---
description: Choose whether new messages wake this session
argument-hint: "on | off"
allowed-tools: ["ToolSearch", "mcp__plugin_biff-dev_tty__mesg"]
---
<!-- markdownlint-disable MD041 -->

## Input

Arguments: $ARGUMENTS

Accept `on` or `off`. Map `on` to `enabled=true` and `off` to `enabled=false`. For anything else, including no argument, do not call a tool: reply `Usage: /biff-dev:wake-dev on | off` and stop.

## Task

Call `mcp__plugin_biff-dev_tty__mesg` with `enabled` set to that value. If the call fails, report its error. Otherwise reply with one line and nothing else:

- `on`: `Wake on. New messages can start a turn when channels are live.`
- `off`: `Wake off. Mail waits in the inbox. Run /biff-dev:read-dev to check it.`
