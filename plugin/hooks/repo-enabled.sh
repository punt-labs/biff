#!/usr/bin/env bash

biff_checkout_selected() {
  local root shared personal
  root=$(git rev-parse --show-toplevel 2>/dev/null) || return 1
  shared="$root/.punt-labs/biff"
  personal="$root/.punt-labs/local/biff"
  [[ -f "$shared/opt-out" && ! -L "$shared/opt-out" ]] && return 1
  [[ -f "$personal/disabled" && ! -L "$personal/disabled" ]] && return 1
  if [[ ! -f "$shared/enabled" || -L "$shared/enabled" ]]; then
    [[ -f "$personal/enabled" && ! -L "$personal/enabled" ]] || return 1
  fi
  return 0
}

biff_checkout_enabled() {
  biff_checkout_selected && command -v mcp-proxy >/dev/null 2>&1
}

# Succeeds when a marker directory exists that this shell cannot search, so
# biff's state here is unknown.  Only SessionStart asks: biffd then tells
# the session which path it cannot read.  Every other hook treats it as off.
biff_checkout_unreadable() {
  local root dir
  root=$(git rev-parse --show-toplevel 2>/dev/null) || return 1
  for dir in "$root/.punt-labs" "$root/.punt-labs/biff" \
    "$root/.punt-labs/local" "$root/.punt-labs/local/biff"; do
    if [[ -d "$dir" && ! -x "$dir" ]]; then
      command -v mcp-proxy >/dev/null 2>&1
      return
    fi
  done
  return 1
}
