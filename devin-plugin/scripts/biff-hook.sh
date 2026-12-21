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
if [ -z "$event" ]; then
    echo "biff-hook: missing event name" >&2
    exit 0
fi
shift
payload=$(cat)
body=$(printf '%s' "$payload" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
case "$body" in
    \{\}) inner='' ;;
    \{*\}) inner=${body#?}; inner=${inner%?}; inner="$inner," ;;
    *) inner='' ;;
esac
cwd=$(pwd -P | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')
# On session-start, spawn the detached wake watcher when the checkout
# opts in via .punt-labs/biff/wake. It polls the session's unread file
# and resume-injects a nudge when mail lands.
if [ "$event" = session-start ] && [ -e .punt-labs/biff/wake ] &&
    command -v node >/dev/null 2>&1; then
    sid=$(printf '%s' "$body" |
        sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
    if [ -n "$sid" ]; then
        ( nohup node --experimental-strip-types \
            "$DEVIN_PLUGIN_ROOT/scripts/biff-wake.ts" "$sid" "$(pwd -P)" \
            >/dev/null 2>&1 & )
    fi
fi

# The session-start relay can race the bootstrap that installs the proxy
# profile; give it a bounded wait inside the 30s hook timeout.
profile=$HOME/.punt-labs/mcp-proxy/devin.toml
i=0
while [ ! -f "$profile" ] && [ "$i" -lt 20 ]; do
    i=$((i + 1))
    sleep 1
done
printf '{%s"cwd":"%s"}' "$inner" "$cwd" |
    mcp-proxy --config devin --hook "$event" "$@" ||
    echo "biff-hook: mcp-proxy relay failed for $event" >&2
exit 0
