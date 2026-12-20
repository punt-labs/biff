#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# Biff MCP tools can be called from any checkout, just like caller stamping.
command -v mcp-proxy >/dev/null 2>&1 || exit 0
mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook suppress-output || true
