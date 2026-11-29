#!/usr/bin/env bash
[[ -f "$HOME/.punt-hooks-kill" ]] && exit 0
# Git post-commit — thin dispatcher (DES-017).
# Installed into .git/hooks/post-commit by `biff install`.
# shellcheck source=plugin/hooks/repo-enabled.sh
source "$(dirname "${BASH_SOURCE[0]}")/repo-enabled.sh"
biff_checkout_enabled || exit 0
biff-hook git post-commit 2>/dev/null || true
