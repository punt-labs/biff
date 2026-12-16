"""Pure async command functions for the biff CLI.

Each function takes a :class:`~biff.daemon.operations.cli_context.CliContext` plus
command-specific arguments and returns a
:class:`~biff.wire.command_result.CommandResult`.  No I/O, no exit
codes — the CLI adapter in ``__main__`` handles those.

Library callers can import and await these directly::

    from biff.daemon.operations.commands import who, finger, wall
    result = await who(ctx)
    print(result.text)
"""

from __future__ import annotations

from biff.daemon.operations.finger import finger
from biff.daemon.operations.last import last
from biff.daemon.operations.mesg import mesg
from biff.daemon.operations.plan import plan
from biff.daemon.operations.read import read
from biff.daemon.operations.status import status
from biff.daemon.operations.tty import tty
from biff.daemon.operations.wall import wall
from biff.daemon.operations.who import who
from biff.daemon.operations.write import write

# ``biff.daemon.operations.talk`` is a multi-function orchestration module (accept /
# invite / send / end), not a single command function — both front-ends import
# the module directly (``import biff.daemon.operations.talk as ...``).  Re-exporting a
# ``talk`` symbol here would shadow the submodule and break that import, so it
# is deliberately left out of the package namespace (PL-MD-3 narrow interface).

__all__ = [
    "finger",
    "last",
    "mesg",
    "plan",
    "read",
    "status",
    "tty",
    "wall",
    "who",
    "write",
]
