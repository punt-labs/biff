---
description: Enable or disable biff for this repo
argument-hint: "enable|disable [project|local]"
allowed-tools: ["ToolSearch", "mcp__plugin_biff-dev_tty__biff"]
---
<!-- markdownlint-disable MD041 -->

## Input

Arguments: $ARGUMENTS

Parse `enable` or `disable` with optional `--scope project` or `--scope local`.
Accept `project` or `local` without the flag as shorthand. Default to `project`
during the transition release.

## Task

Call `mcp__plugin_biff-dev_tty__biff` with the parsed `action` and `scope`. The result is already formatted by a PostToolUse hook and displayed above. Do not repeat or reformat the data. Do not send any text after the tool call.
