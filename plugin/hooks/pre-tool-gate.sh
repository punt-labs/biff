#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# PreToolUse Edit|Write — thin dispatcher (DES-017).
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_selected || exit 0
# Claude Code treats exit 2 as a blocking hook failure. Discard partial output.
# A trailing sentinel preserves the daemon's exact final newline, if any.
if ! reply=$(mcp-proxy --config "${BIFF_PROXY_PROFILE:-biff}" --profile-version 1 --hook pre-tool-use 2>/dev/null && printf .); then
  printf '%s\n' 'Biff could not verify the edit. Run biff doctor.' >&2
  exit 2
fi
printf '%s' "${reply%.}"
