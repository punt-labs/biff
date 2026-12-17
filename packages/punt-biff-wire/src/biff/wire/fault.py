"""Run a block that may fail for any reason and keep the failure as a value."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from types import TracebackType

__all__ = ["Fault"]


@final
class Fault:
    """Run a block that may fail for any reason and keep the failure as a value.

    This is the one place that catches every ``Exception``: a boundary that
    must carry on after any fault (a hook that has to deny, a poke sent after
    the message is delivered, a diagnostic that reports instead of crashing)
    wraps its block in a ``Fault`` and acts on ``kind`` or ``exc`` afterwards.
    Cancellation and exit are not ``Exception`` and pass through.

    ``recording_kind`` drops the exception itself and keeps only its type name,
    for a block whose frames hold credentials: nothing is left that a later
    ``raise`` could chain to.
    """

    __slots__ = ("_exc", "_keep", "_kind")

    # None until the block fails; the type name of the exception it raised.
    _kind: str | None
    # None while the block has not failed, and always for a kind-only fault.
    _exc: Exception | None
    _keep: bool

    def __new__(cls, *, keep: bool) -> Self:
        """Create a fault that keeps the exception when *keep*, else its name."""
        self = super().__new__(cls)
        self._kind = None
        self._exc = None
        self._keep = keep
        return self

    @classmethod
    def recording_exception(cls) -> Self:
        """Create a fault that keeps the exception the block raised."""
        return cls(keep=True)

    @classmethod
    def recording_kind(cls) -> Self:
        """Create a fault that keeps only the type name of the exception."""
        return cls(keep=False)

    @property
    def kind(self) -> str | None:
        """The type name of the exception the block raised, or ``None``."""
        return self._kind

    @property
    def exc(self) -> Exception | None:
        """The exception the block raised; ``None`` for a kind-only fault."""
        return self._exc

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> bool:
        if not isinstance(exc, Exception):
            return False
        self._kind = type(exc).__name__
        if self._keep:
            self._exc = exc
        return True
