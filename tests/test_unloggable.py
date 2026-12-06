"""An unloggable failure is found anywhere in the chain of the one that was raised."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

import pytest

from biff.unloggable import UnloggableError

if TYPE_CHECKING:
    from collections.abc import Callable


@final
class _SecretiveError(UnloggableError):
    """A failure whose message names someone."""

    _log_code = "secretive"


def _raise(exc: BaseException) -> None:
    raise exc


def _plain(text: str) -> ValueError:
    return ValueError(text)


def _by_cause(inner: _SecretiveError) -> ValueError:
    try:
        raise _plain("outer") from inner
    except ValueError as exc:
        return exc


def _by_context(inner: _SecretiveError) -> ValueError:
    try:
        try:
            raise inner
        except _SecretiveError:
            _raise(_plain("outer"))
    except ValueError as exc:
        return exc
    raise AssertionError


def test_the_failure_itself_is_found() -> None:
    inner = _SecretiveError("belongs to private-login")

    assert UnloggableError.found_in(inner) is inner


def test_a_failure_it_caused_leads_to_it() -> None:
    inner = _SecretiveError("belongs to private-login")

    assert UnloggableError.found_in(_by_cause(inner)) is inner


def test_a_failure_raised_while_it_unwound_leads_to_it() -> None:
    inner = _SecretiveError("belongs to private-login")

    assert UnloggableError.found_in(_by_context(inner)) is inner


def test_a_chain_that_loops_ends_with_none_found() -> None:
    first, second = _plain("first"), _plain("second")
    first.__cause__, second.__context__ = second, first

    assert UnloggableError.found_in(first) is None


def test_a_chain_without_one_finds_none() -> None:
    assert UnloggableError.found_in(_by_cause_of_plain()) is None


def _by_cause_of_plain() -> ValueError:
    try:
        raise _plain("outer") from OSError("disk")
    except ValueError as exc:
        return exc


@pytest.mark.parametrize("built", [_by_cause, _by_context])
def test_a_chain_with_one_is_logged_by_its_code_and_has_no_traceback(
    built: Callable[[_SecretiveError], ValueError],
) -> None:
    failure = built(_SecretiveError("belongs to private-login"))

    assert UnloggableError.loggable(failure) == "secretive"
    assert UnloggableError.traceable(failure) is None


def test_a_failure_of_this_process_is_logged_in_full() -> None:
    failure = _plain("took 5s")

    assert UnloggableError.loggable(failure) == "ValueError: took 5s"
    assert UnloggableError.traceable(failure) is failure
