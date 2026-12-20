#!/bin/sh
# Relay one Devin lifecycle hook event to biffd through mcp-proxy's one-shot
# hook mode: biff-hook.sh <event> [extra mcp-proxy flags...]
#
# The hook payload arrives on stdin. mcp-proxy lifts session_id out of it
# for attribution; the daemon's dispatch also requires an absolute "cwd",
# which Devin payloads may omit, so this wrapper appends one. When the key
# is already present the appended duplicate wins (last key wins in JSON),
# and the hook runs from the session's own working directory.
event=${1:-}
[ -n "$event" ] || exit 0
shift
payload=$(cat)
body=$(printf '%s' "$payload" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
case "$body" in
    \{\}) inner='' ;;
    \{*\}) inner=${body#?}; inner=${inner%?}; inner="$inner," ;;
    *) inner='' ;;
esac
cwd=$(pwd -P)
printf '{%s"cwd":"%s"}' "$inner" "$cwd" |
    mcp-proxy --config devin --hook "$event" "$@" || true
exit 0
