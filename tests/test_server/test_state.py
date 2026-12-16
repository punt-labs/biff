"""Tests for server state container."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.wire.models import BiffConfig, RelayAuth
from tests._state import create_state

_S3CRET = "s3cret"

_TEST_REPO = "_test-server"


class TestCreateState:
    def test_keeps_the_config_it_was_given(self) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        assert create_state(config).config is config

    def test_dormant_is_recorded(self) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        assert create_state(config, dormant=True).checkout.off is True

    def test_not_dormant_by_default(self) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        assert create_state(config).checkout.off is False

    def test_repo_root_stored(self, tmp_path: Path) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        state = create_state(config, repo_root=tmp_path)
        assert state.checkout.repo_root == tmp_path

    @pytest.mark.usefixtures("tmp_path")
    def test_state_is_frozen(self) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        state = create_state(config)
        with pytest.raises(AttributeError):
            state.config = BiffConfig(user="other", repo_name=_TEST_REPO)  # type: ignore[misc]


class TestRelayAuthKwargs:
    """Unit tests for RelayAuth.as_nats_kwargs() — no NATS server needed."""

    def test_token(self) -> None:
        assert RelayAuth(token=_S3CRET).as_nats_kwargs() == {"token": "s3cret"}

    def test_nkeys_seed(self) -> None:
        auth = RelayAuth(nkeys_seed="/path/to.nk")
        assert auth.as_nats_kwargs() == {"nkeys_seed": "/path/to.nk"}

    def test_user_credentials(self) -> None:
        auth = RelayAuth(user_credentials="/path/to.creds")
        assert auth.as_nats_kwargs() == {"user_credentials": "/path/to.creds"}
