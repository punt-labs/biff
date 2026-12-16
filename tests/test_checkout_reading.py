"""One call's reading of the markers: taken once, answered inside the call only."""

from __future__ import annotations

import asyncio

from biff.mcp.checkout_reading import CheckoutReading


def test_the_first_reader_takes_the_reading_and_the_rest_reuse_it() -> None:
    reads: list[bool] = []

    def read() -> bool:
        reads.append(True)
        return len(reads) == 1

    reading = CheckoutReading(7)

    assert (reading.answer(read), reading.answer(read), len(reads)) == (True, True, 1)


def test_the_reserving_task_is_inside_and_a_closed_reading_admits_nothing() -> None:
    async def scenario() -> tuple[bool, bool, bool]:
        reading = CheckoutReading(7)
        inside, other = reading.admits(7), reading.admits(8)
        reading.close()
        return inside, other, reading.admits(7)

    assert asyncio.run(scenario()) == (True, False, False)


def test_a_task_the_reserving_task_spawns_is_not_inside() -> None:
    async def scenario() -> bool:
        reading = CheckoutReading(7)

        async def child() -> bool:
            return reading.admits(7)

        return await asyncio.create_task(child())

    assert asyncio.run(scenario()) is False


def test_a_renewed_reading_is_what_later_readers_answer_with() -> None:
    reading = CheckoutReading(7)
    reading.answer(lambda: True)

    assert (
        reading.renew(lambda: False),
        reading.answer(lambda: True),
    ) == (
        False,
        False,
    )
