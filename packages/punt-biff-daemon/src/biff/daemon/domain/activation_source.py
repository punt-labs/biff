"""Where a command learns whether biff is on in the checkout it runs in."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

__all__ = ["ActivationSource"]


@runtime_checkable
class ActivationSource(Protocol):
    """Describes the activation of one checkout."""

    def status(self) -> str:
        """Describe the marker that decides whether biff is on in the checkout.

        Raises:
            OSError: A marker's directory cannot be searched.
        """
        ...
