---
name: wake
description: Explain automatic wake availability without checking mail or changing settings.
argument-hint: "[status | off | on]"
triggers: [user]
---

# Wake

Respond without calling tools, reading mail or changing settings.

- No argument or `status`: Wake is off in this plugin. An automatic
  wake can spend turns from the operator's budget. A saved polling interval
  does not start a turn. Use `/biff:read` for an explicit mailbox check.
- `on`: Report that this build cannot enable wake. Do not start a
  watcher, schedule a job, create a file or change tool permissions.
- `off`: Report that this plugin does not start turns. Do not claim to
  have stopped any separate process.
- Anything else: show `/biff:wake [status | off | on]`.

For status, on and off, warn that an older watcher may still be running.
Removing the checkout marker does not stop it. The operator must stop
that specific process separately.
