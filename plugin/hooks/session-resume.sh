#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# SessionStart(resume|compact) — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || biff_checkout_unreadable || exit 0
mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook session-resume 2>/dev/null ||
  printf '%s\n' 'Biff session-resume failed. Run biff doctor.' >&2
