---
name: write
description: Send a message to a teammate.
---

# Write

Parse arguments as a recipient followed by the message body. Strip a
leading `@` from the recipient. For example, `@kai ready for review?`
becomes `to="kai"`, `message="ready for review?"`. If either is missing,
ask for the missing value rather than sending an empty message.

A bare name addresses the shared mailbox. For one session use `user:tty`.
If ambiguous, use `who` and ask which session. Confirm any change to the
recipient. Preserve quotes, Unicode and the complete message as data.
Never run it through a shell or retry an unconfirmed send.

Call `mcp_call_tool` with server `biff`, tool `write`, and arguments `to`
and `message`. Return its output without reformatting.
