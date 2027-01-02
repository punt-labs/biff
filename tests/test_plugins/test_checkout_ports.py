"""The adapters behind the checkout ports answer the ports' own contracts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands.enablement_artifacts import CheckoutArtifacts
from biff.wire.marker_paths import Scope

if TYPE_CHECKING:
    from pathlib import Path

    from biff.harness.artifacts_port import CheckoutArtifactStore


def test_checkout_artifacts_serve_the_store_port(tmp_path: Path) -> None:
    store: CheckoutArtifactStore = CheckoutArtifacts(tmp_path, Scope.PROJECT)
    assert store.directory.parent == tmp_path / ".punt-labs"
