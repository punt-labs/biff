#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PostToolUse Linear and Jira issue calls — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh disable=SC1091
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook post-claim || true
