"""``Fault``: a block's failure kept as a value, cancellation passed through."""

from __future__ import annotations

import pytest

from biff.wire.fault import Fault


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

    def test_cancellation_and_exit_pass_through(self) -> None:
        fault = Fault.recording_exception()
        with pytest.raises(KeyboardInterrupt), fault:
            raise KeyboardInterrupt
        assert (fault.kind, fault.exc) == (None, None)

    def test_a_kind_only_fault_leaves_no_context_on_a_later_raise(self) -> None:
        fault = Fault.recording_kind()
        with fault:
            raise OSError("secret-token")
        with pytest.raises(RuntimeError) as caught:
            raise RuntimeError(fault.kind)
        assert (caught.value.__context__, str(caught.value)) == (None, "OSError")
