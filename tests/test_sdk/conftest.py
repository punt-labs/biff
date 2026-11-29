"""Fixtures for Claude Agent SDK acceptance tests."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from typing import cast

import pytest

from biff.testing import Transcript
from tests._biffd_process import Biffd, enabled_repo, running_biffd

from ._client import SDKClient

pytestmark = pytest.mark.sdk

_TRANSCRIPT_DIR = Path(__file__).parent.parent / "transcripts"


@pytest.fixture(autouse=True)
def _require_api_key() -> None:  # pyright: ignore[reportUnusedFunction]
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("ANTHROPIC_API_KEY not set")


@pytest.fixture
def biffd(tmp_path: Path) -> Generator[Biffd]:
    """A real biffd in a throwaway home directory, shared by every SDK user."""
    with running_biffd(tmp_path, {}) as daemon:
        yield daemon


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The biff-enabled git repository every SDK session works in."""
    return enabled_repo(tmp_path)


@pytest.fixture
def transcript(request: pytest.FixtureRequest) -> Generator[Transcript]:
    """Transcript that auto-saves when marked ``@pytest.mark.transcript``."""
    t = Transcript(title="")
    yield t
    node = cast("pytest.Item", request.node)  # pyright: ignore[reportUnknownMemberType]
    marker = node.get_closest_marker("transcript")
    if marker and t.entries:
        _TRANSCRIPT_DIR.mkdir(exist_ok=True)
        slug = node.name.replace("[", "_").replace("]", "")
        path = _TRANSCRIPT_DIR / f"{slug}.txt"
        path.write_text(t.render())


@pytest.fixture
def kai(biffd: Biffd, repo: Path, transcript: Transcript) -> SDKClient:
    """SDK client for user kai."""
    return SDKClient(user="kai", home=biffd.home, repo=repo, transcript=transcript)


@pytest.fixture
def eric(biffd: Biffd, repo: Path, transcript: Transcript) -> SDKClient:
    """SDK client for user eric."""
    return SDKClient(user="eric", home=biffd.home, repo=repo, transcript=transcript)
