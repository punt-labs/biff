#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# SessionStart(startup) — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || biff_checkout_unreadable || exit 0
biff-hook claude-code session-start 2>/dev/null || true
