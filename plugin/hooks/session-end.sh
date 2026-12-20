#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || [[ -d "$HOME/.punt-labs/biff/sessions" ]] || exit 0
# Claude Code can cancel SessionEnd on exit. Detach, explicitly passing the
# original stdin pipe (otherwise bash redirects a background job to /dev/null).
_BIFF_TIMEOUT=()
if command -v timeout >/dev/null 2>&1; then
    _BIFF_TIMEOUT=(timeout 20)
elif command -v gtimeout >/dev/null 2>&1; then
    _BIFF_TIMEOUT=(gtimeout 20)
fi
exec 3<&0
nohup "${_BIFF_TIMEOUT[@]}" mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook session-end <&3 3<&- >/dev/null 2>&1 &
disown 2>/dev/null || true
exit 0
