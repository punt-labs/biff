# Library API

The ten product commands (`who`, `finger`, `write`, `read`, `plan`, `last`,
`wall`, `mesg`, `tty`, `status`) are importable as async functions from
`biff.daemon.operations`. Each takes a `CliContext` and returns a `CommandResult`.
The `biff` CLI and REPL call the same functions.

## Example

This example uses `LocalRelay`, which stores state in a local directory
instead of connecting to NATS. It is the relay the test suite uses.

```python
import asyncio
import tempfile
from pathlib import Path

from biff.daemon.operations import commands
from biff.daemon.operations.cli_context import CliContext
from biff.relay import LocalRelay
from biff.wire.command_result import CommandResult
from biff.wire.models import BiffConfig


async def main() -> None:
    relay = LocalRelay(Path(tempfile.mkdtemp()))
    config = BiffConfig(user="kai", repo_name="myapp")
    ctx = CliContext(
        relay=relay, config=config, session_key="kai:abc123", user="kai", tty="abc123"
    )

    result: CommandResult = await commands.who(ctx)
    print(result.text)  # human-readable output
    print(result.json_data)  # JSON-serializable data
    print(result.error)  # True if the command failed


asyncio.run(main())
```

See [DES-022](../../DESIGN.md#des-022-library-api--command-extraction-via-humble-object-pattern)
in the design log for the architecture.
