---
name: wake
description: Manage per-session automatic wake consent without reading mail or changing tool permissions.
argument-hint: "[status | off | on]"
triggers: [user]
---

# Wake

Respond without calling tools, reading mail, creating files or changing tool
permissions.

The `UserPromptSubmit` hook records and validates per-session wake consent
exclusively from the operator's exact `/biff:wake` prompt and injects an
authoritative `Wake consent:` line into context.

- Report the `Wake consent:` line from hook context verbatim. If no hook
  context line is present, fail closed and report that wake consent is OFF
  for this session.
- Always state:
  - the effective state (`ON` or `OFF`) for this session only (Wake is off by default),
  - that enabling wake can spend turns from the operator's budget,
  - how to turn it off immediately without restarting Devin (`/biff:wake off`),
  - that manual checks remain available via `/biff:read`, and
  - that automatic idle-turn delivery is not yet enabled in this build.
- For any other argument, show `/biff:wake [status | off | on]` and the
  current effective state.
- Warn that an older watcher or standalone background process may still be running;
  removing a checkout marker does not stop it, and the operator must stop
  that specific process separately.
