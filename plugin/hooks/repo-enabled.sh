#!/usr/bin/env bash

biff_checkout_enabled() {
  local root shared personal
  root=$(git rev-parse --show-toplevel 2>/dev/null) || return 1
  shared="$root/.punt-labs/biff"
  personal="$root/.punt-labs/local/biff"
  # A marker directory this shell cannot search hides its markers, so biff's
  # state is unknown here; biff-hook reads it and names the path it cannot.
  local dir
  for dir in "$root/.punt-labs" "$shared" "$root/.punt-labs/local" "$personal"; do
    if [[ -e "$dir" && ! -x "$dir" ]]; then
      command -v biff-hook >/dev/null 2>&1
      return
    fi
  done
  [[ -f "$shared/opt-out" && ! -L "$shared/opt-out" ]] && return 1
  [[ -f "$personal/disabled" && ! -L "$personal/disabled" ]] && return 1
  if [[ ! -f "$shared/enabled" || -L "$shared/enabled" ]]; then
    [[ -f "$personal/enabled" && ! -L "$personal/enabled" ]] || return 1
  fi
  command -v biff-hook >/dev/null 2>&1
}
