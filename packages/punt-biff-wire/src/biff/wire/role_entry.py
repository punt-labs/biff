"""One role a handle holds in one ethos team."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RoleEntry:
    """One role a handle holds in one team, and who it reports to there.

    ``manager_role`` and ``manager_person`` are empty when the team names no
    manager, or no member holds the manager role.
    """

    role: str
    team: str
    manager_role: str = ""
    manager_person: str = ""
