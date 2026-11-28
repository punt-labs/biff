#!/usr/bin/env bash

biff_checkout_enabled() {
  local root shared personal
  root=$(git rev-parse --show-toplevel 2>/dev/null) || return 1
  shared="$root/.punt-labs/biff"
  personal="$root/.punt-labs/local/biff"
  [[ -f "$shared/opt-out" && ! -L "$shared/opt-out" ]] && return 1
  [[ -f "$personal/disabled" && ! -L "$personal/disabled" ]] && return 1
  if [[ ! -f "$shared/enabled" || -L "$shared/enabled" ]]; then
    [[ -f "$personal/enabled" && ! -L "$personal/enabled" ]] || return 1
  fi
  command -v biff-hook >/dev/null 2>&1
}
