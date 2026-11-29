"""``SettingsRules``: parse a settings file and edit its rule lists in place."""

from __future__ import annotations

import pytest

from biff.plugins.claude_code.settings_rules import SettingsRules


class TestParse:
    def test_an_object_parses(self) -> None:
        assert SettingsRules.parse(b'{"a": 1}') == {"a": 1}

    @pytest.mark.parametrize(
        ("raw", "why"),
        [
            (b"{nope", "not valid JSON"),
            (b"\xff\xfe", "not valid UTF-8"),
            (b"[1]", "not a JSON object"),
        ],
    )
    def test_anything_else_is_refused_by_reason(self, raw: bytes, why: str) -> None:
        with pytest.raises(ValueError, match=why):
            SettingsRules.parse(raw)


class TestRuleList:
    def test_a_missing_tier_is_empty_without_creating_it(self) -> None:
        settings: dict[str, object] = {}
        assert SettingsRules.rule_list(settings, "ask", create=False) == []
        assert settings == {"permissions": {}}

    def test_a_tier_that_is_not_a_list_is_refused(self) -> None:
        settings: dict[str, object] = {"permissions": {"ask": "x"}}
        with pytest.raises(ValueError, match="not a list"):
            SettingsRules.rule_list(settings, "ask")

    def test_permissions_that_is_not_an_object_is_refused(self) -> None:
        with pytest.raises(ValueError, match="not an object"):
            SettingsRules.rule_list({"permissions": 1}, "ask")


class TestEdit:
    def test_added_rules_keep_the_list_sorted_around_user_rules(self) -> None:
        have: list[object] = ["b", "z"]
        assert SettingsRules.edit(have, ("a", "c"), add=True) == ("a", "c")
        assert have == ["a", "b", "c", "z"]

    def test_only_the_present_rules_are_removed_and_reported(self) -> None:
        have: list[object] = ["a", "b"]
        assert SettingsRules.edit(have, ("a", "x"), add=False) == ("a",)
        assert have == ["b"]


class TestStrip:
    def test_each_stale_rule_is_reported_once(self) -> None:
        settings: dict[str, object] = {"permissions": {"ask": ["k", "s", "s"]}}
        assert SettingsRules.strip(settings, {"ask": ("s",)}) == ("s",)
        assert settings == {"permissions": {"ask": ["k"]}}
