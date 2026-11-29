#!/usr/bin/env bash
# PreToolUse Edit|Write — thin dispatcher (DES-017).
# NOTE: No kill-switch here — this is a security boundary (authz gate).
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
# Fast gate: skip if no active biff MCP server session.
BIFF_ACTIVE="$HOME/.punt-labs/biff/active"
if [[ -d "$BIFF_ACTIVE" ]]; then
    set -- "$BIFF_ACTIVE"/*
    [[ -e "$1" ]] || exit 0
else
    exit 0
fi
biff-hook claude-code pre-tool-use || true
