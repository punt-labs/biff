---
description: Send a message to a teammate
argument-hint: "user <message>"
allowed-tools: ["ToolSearch", "mcp__plugin_biff-dev_tty__write", "CronCreate", "CronList"]
---
<!-- markdownlint-disable MD041 -->

## Input

Arguments: $ARGUMENTS

Parse as: first token is the recipient username (strip leading `@` if present), remaining tokens are the message body.

Example: `kai hey, ready for code review?` → `to="kai"`, `message="hey, ready for code review?"`

## Task

Call `mcp__plugin_biff-dev_tty__write` with `to` and `message` set to the parsed values. The result is already formatted by a PostToolUse hook and displayed above. Do not repeat or reformat the data.

## Auto-poll for response

After sending the message, ensure a polling fallback exists only when channels
may not deliver replies. Run this section only if a biff startup note says
channels are not live or may not be live in this session. Otherwise skip it:
live channel events already cover replies, and a cron would poll needlessly.

If this section applies:

1. Call `CronList` and check if any listed job has a `prompt` field that exactly matches `/biff-dev:read-dev` and is recurring. A one-time job does not count as a polling loop.
2. If no recurring `/biff-dev:read-dev` cron exists, call `CronCreate` with:
   - `cron`: `*/5 * * * *`
   - `prompt`: `/biff-dev:read-dev`
   - `recurring`: true
   - `durable`: true
3. Do not mention the cron setup or send any other text to the user.
