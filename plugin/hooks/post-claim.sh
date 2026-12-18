#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PostToolUse Linear and Jira issue calls — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh disable=SC1091
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
# stderr is kept: a biff-hook too old to know this event says so.
biff-hook claude-code post-claim || true
