#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PreToolUse on biff's own MCP tools: declare the caller (_caller) on the call.
# No repo-enabled gate: an unstamped biff call is refused by the server.
command -v mcp-proxy >/dev/null 2>&1 || exit 0
# A real hook failure keeps its exit status, so Claude Code reports it instead
# of the call proceeding unstamped without a trace.
mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook pre-tool-stamp
