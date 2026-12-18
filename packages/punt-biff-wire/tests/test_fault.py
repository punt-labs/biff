"""``Fault``: a block's failure kept as a value, cancellation passed through."""

from __future__ import annotations

import asyncio
import gc
import weakref

import pytest

from biff.wire.fault import Fault


class _BoomError(Exception):
    """An exception type that supports weak references, unlike the built-ins."""


class TestFault:
    """A block that may fail for any reason, kept as a value to inspect after."""

    def test_a_block_that_succeeds_leaves_no_fault(self) -> None:
        fault = Fault.recording_exception()
        ran: list[int] = []
        with fault:
            ran.append(1)
        assert (ran, fault.kind, fault.exc) == ([1], None, None)

    def test_it_keeps_the_exception_and_its_type_name(self) -> None:
        fault = Fault.recording_exception()
        error = OSError("gone")
        with fault:
            raise error
        assert (fault.kind, fault.exc) == ("OSError", error)

    def test_recording_the_kind_alone_drops_the_exception(self) -> None:
        fault = Fault.recording_kind()
        with fault:
            raise OSError("secret-token")
        assert (fault.kind, fault.exc) == ("OSError", None)

    @pytest.mark.parametrize(
        "signal", [KeyboardInterrupt, SystemExit, asyncio.CancelledError]
    )
    def test_cancellation_and_exit_pass_through(
        self, signal: type[BaseException]
    ) -> None:
        fault = Fault.recording_exception()
        with pytest.raises(signal), fault:
            raise signal
        assert (fault.kind, fault.exc) == (None, None)

    def test_a_kind_only_fault_keeps_nothing_that_refers_to_the_exception(self) -> None:
        error = _BoomError("secret-token")
        seen = weakref.ref(error)
        fault = Fault.recording_kind()
        with fault:
            raise error
        del error
        gc.collect()
        assert (seen(), fault.kind) == (None, "_BoomError")

    def test_recording_the_exception_keeps_it_alive(self) -> None:
        error = _BoomError("gone")
        seen = weakref.ref(error)
        fault = Fault.recording_exception()
        with fault:
            raise error
        del error
        gc.collect()
        assert seen() is fault.exc
