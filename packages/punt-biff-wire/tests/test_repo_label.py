"""Tests for RepoLabel: a stored repo name shown as owner/repo."""

from __future__ import annotations

from biff.wire.repo_label import RepoLabel


class TestRepoLabel:
    """RepoLabel reverses the first ``__`` of a stored name."""

    def test_owner_repo(self) -> None:
        assert str(RepoLabel("punt-labs__biff")) == "punt-labs/biff"

    def test_no_double_underscore(self) -> None:
        assert str(RepoLabel("myrepo")) == "myrepo"

    def test_empty_string(self) -> None:
        assert str(RepoLabel("")) == ""

    def test_only_first_double_underscore(self) -> None:
        assert str(RepoLabel("a__b__c")) == "a/b__c"

    def test_repr_names_the_stored_name(self) -> None:
        assert repr(RepoLabel("punt-labs__biff")) == "RepoLabel('punt-labs__biff')"
