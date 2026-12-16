"""The failure of a relay section that is malformed or contradicts itself."""

from __future__ import annotations

from typing import final

__all__ = ["RelayConfigError"]


@final
class RelayConfigError(SystemExit):
    """A relay section of a config file cannot be used.

    A ``SystemExit`` so a command ends with the message; its own type so a
    caller that treats a bad relay section as a finding catches nothing else
    that exits.
    """
