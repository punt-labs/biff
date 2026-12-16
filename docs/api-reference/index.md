# Python API reference

These typed entry points back the Biff CLI and library. See the
[library guide](https://github.com/punt-labs/biff/blob/main/docs/LIBRARY.md)
for usage examples.

## Commands and session context

::: biff.daemon.operations.commands
    options:
      members: false

::: biff.daemon.operations.cli_context.CliContext

::: biff.wire.command_result.CommandResult

::: biff.daemon.operations.who.who

::: biff.daemon.operations.finger.finger

::: biff.daemon.operations.write.write

::: biff.daemon.operations.read.read

::: biff.daemon.operations.plan.plan

::: biff.daemon.operations.last.last

::: biff.daemon.operations.wall.wall

::: biff.daemon.operations.mesg.mesg

::: biff.daemon.operations.tty.tty

::: biff.daemon.operations.status.status

## Configuration and models

::: biff.wire.config.load_cli_config

::: biff.wire.config.load_mcp_config

::: biff.wire.models.BiffConfig

::: biff.wire.models.Message

::: biff.wire.models.UnreadSummary

::: biff.wire.models.UserSession

::: biff.wire.models.WallPost

## Relays

::: biff.daemon.domain.relay_port.Relay
    options:
      inherited_members: true

::: biff.relay.LocalRelay

::: biff.nats_relay.NatsRelay
