#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PreCompact — inject plan into additionalContext before compaction.
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
mcp-proxy --config biff --hook pre-compact 2>/dev/null || true
