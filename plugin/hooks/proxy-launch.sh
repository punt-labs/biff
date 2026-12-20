#!/bin/sh
set -eu

# A marketplace update can precede registration by the CLI installer.
# Explicit development profiles must be provisioned by their own checkout.
if [ "$2" = biff ] && [ ! -e "$HOME/.punt-labs/mcp-proxy/biff.toml" ]; then
    if ! biff proxy-profile install </dev/null >&2; then
        echo 'Biff requires an updated CLI and MCP Proxy >= 0.7.0. Run biff proxy-profile install.' >&2
        exit 1
    fi
fi
exec mcp-proxy "$@"
