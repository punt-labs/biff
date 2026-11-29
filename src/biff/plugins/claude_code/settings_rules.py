"""The permission rule lists inside a parsed ``.claude`` settings file."""

from __future__ import annotations

import json
from typing import cast, final

__all__ = ["SettingsRules"]


@final
class SettingsRules:
    """Parse a settings file and edit its ``permissions.<tier>`` lists in place."""

    @staticmethod
    def parse(raw: bytes) -> dict[str, object]:
        """Decode a settings file; refuse bad UTF-8, bad JSON and a non-object."""
        data = SettingsRules._decode(raw)
        if not isinstance(data, dict):
            msg = ".claude/settings.json is not a JSON object"
            raise ValueError(msg)
        return cast("dict[str, object]", data)

    @staticmethod
    def _decode(raw: bytes) -> object:
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            msg = f".claude/settings.json is not valid JSON ({exc.msg})"
            raise ValueError(msg) from exc
        except UnicodeDecodeError as exc:
            msg = ".claude/settings.json is not valid UTF-8"
            raise ValueError(msg) from exc

    @staticmethod
    def rule_list(
        settings: dict[str, object], tier: str, *, create: bool = True
    ) -> list[object]:
        """Return ``permissions.<tier>``, created if absent and *create*.

        A ``permissions`` or tier list of the wrong type is the user's data, so it
        is reported rather than overwritten. Containers created here are only
        written when a rule changes.
        """
        tiers = SettingsRules._tiers(settings)
        rules = tiers.setdefault(tier, []) if create else tiers.get(tier, [])
        if not isinstance(rules, list):
            msg = f".claude/settings.json 'permissions.{tier}' is not a list"
            raise ValueError(msg)
        return cast("list[object]", rules)

    @staticmethod
    def _tiers(settings: dict[str, object]) -> dict[str, object]:
        permissions = settings.setdefault("permissions", {})
        if not isinstance(permissions, dict):
            msg = ".claude/settings.json 'permissions' is not an object"
            raise ValueError(msg)
        return cast("dict[str, object]", permissions)

    @staticmethod
    def edit(
        have: list[object], owned: tuple[str, ...], *, add: bool
    ) -> tuple[str, ...]:
        """Add the missing *owned* rules to *have*, or remove the present ones."""
        if add:
            return SettingsRules._add(have, owned)
        return SettingsRules._remove(have, owned)

    @staticmethod
    def _add(have: list[object], owned: tuple[str, ...]) -> tuple[str, ...]:
        added = tuple(rule for rule in owned if rule not in have)
        for rule in sorted(added):
            have.insert(SettingsRules._position(have, rule), rule)
        return added

    @staticmethod
    def _position(have: list[object], rule: str) -> int:
        """Return where *rule* keeps the string rules in *have* in order."""
        for index, item in enumerate(have):
            if isinstance(item, str) and item > rule:
                return index
        return len(have)

    @staticmethod
    def _remove(have: list[object], owned: tuple[str, ...]) -> tuple[str, ...]:
        removed = tuple(rule for rule in owned if rule in have)
        have[:] = [rule for rule in have if rule not in removed]
        return removed

    @staticmethod
    def strip(
        settings: dict[str, object], strip: dict[str, tuple[str, ...]]
    ) -> tuple[str, ...]:
        """Drop each tier's legacy rules in place; return the ones that were there."""
        dropped: tuple[str, ...] = ()
        for tier, legacy in strip.items():
            have = SettingsRules.rule_list(settings, tier, create=False)
            dropped += tuple(rule for rule in legacy if rule in have)
            have[:] = [rule for rule in have if rule not in legacy]
        return dropped
