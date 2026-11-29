#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PostToolUse GitHub PR — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
biff-hook claude-code post-pr 2>/dev/null || true
