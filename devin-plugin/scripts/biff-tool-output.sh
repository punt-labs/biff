#!/bin/sh
# Carry a biff MCP tool's multi-line output into the agent's context as
# PostToolUse additionalContext, so the formatted table lands on the
# model's emit path and is echoed verbatim for the operator. Devin has no
# updatedMCPToolOutput equivalent and the model already receives the
# untruncated result, so only multi-line output (the displays a collapsed
# tool card hides) is carried; single-line results need nothing.

payload=$(cat)
out=$(printf '%s' "$payload" |
    sed -n 's/.*"output"[[:space:]]*:[[:space:]]*\("\(\\.\|[^"\\]\)*"\).*/\1/p')
[ -n "$out" ] || exit 0
case "$out" in
    *\\n*)
        body=${out%\"}
        printf '{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":%s\\n\\nEmit this biff tool output verbatim for the operator — never reformat it, never convert it to a markdown table."}}\n' \
            "$body" ;;
esac
exit 0
