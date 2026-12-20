#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# shellcheck source=plugin/hooks/repo-enabled.sh
source "${BASH_SOURCE[0]%/*}/repo-enabled.sh"
biff_checkout_enabled || exit 0
mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook unread-nudge || true
