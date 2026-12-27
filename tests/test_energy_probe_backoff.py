"""A thermostat that never answers the energy counters is not asked every poll.

Energy polling is opt-in, and a unit that has no counters says so with an empty
answer, after which it is left alone. A unit that does not answer at all said
nothing, so the question was put again at every poll: two ten-second timeouts
and a warning each time, for as long as the option stayed on.
"""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pymadoka.connection import ConnectionStatus

from custom_components.daikin_madoka.const import ENERGY_PRIVILEGE_COMMAND
from custom_components.daikin_madoka.coordinator import MadokaEnergyConsumption

COORDINATOR = "custom_components.daikin_madoka.coordinator"
MAX_FAILURES = 3
RETRY_INTERVAL = 3600


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _Thermostat:
    """Answers the energy commands, or stays silent, as the test says."""

    def __init__(self) -> None:
        self.silent = True
        self.connection = MagicMock()
        self.connection.connection_status = ConnectionStatus.CONNECTED
        self.connection._operation_lock = asyncio.Lock()
        self.feature = MadokaEnergyConsumption(self.connection)
        self.feature._send_command = AsyncMock(side_effect=self._answer)

    async def _answer(self, command: int, payload: bytearray) -> bytearray:
        if self.silent:
            raise TimeoutError
        if command == ENERGY_PRIVILEGE_COMMAND:
            return bytearray()
        return bytearray((11, 0, 1, 32, payload[0], 4, 123, 0, 0, 0))

    async def poll(self) -> None:
        """What the coordinator does: a feature with nothing to ask is set aside."""
        if self.feature.cache_is_fresh:
            return
        try:
            await self.feature.query()
        except TimeoutError:
            pass

    @property
    def asked(self) -> int:
        return self.feature._send_command.await_count


@pytest.fixture
def clock():
    clock = _Clock(1000.0)
    with (
        patch(f"{COORDINATOR}.monotonic", new=clock),
        patch(f"{COORDINATOR}.dt_util.now", return_value=datetime(2026, 8, 25, 12, 0, tzinfo=UTC)),
    ):
        yield clock


async def test_unit_that_never_answers_is_left_alone_after_a_few_tries(clock, caplog) -> None:
    unit = _Thermostat()

    for _ in range(MAX_FAILURES):
        await unit.poll()
    asked = unit.asked
    for _ in range(10):
        clock.now += 60
        await unit.poll()

    assert asked == MAX_FAILURES
    assert unit.asked == asked
    assert caplog.text.count("did not answer") == 1


async def test_it_is_asked_again_later_and_can_come_back(clock) -> None:
    unit = _Thermostat()
    for _ in range(MAX_FAILURES):
        await unit.poll()

    clock.now += RETRY_INTERVAL
    unit.silent = False
    await unit.poll()

    assert unit.feature.supported is True
    assert unit.feature.status.energy_today == (12.3,)


async def test_failures_apart_do_not_add_up(clock) -> None:
    """Two missed answers, one good one, two more: never three in a row."""
    unit = _Thermostat()
    await unit.poll()
    await unit.poll()
    unit.silent = False
    await unit.poll()
    unit.silent = True
    for _ in range(MAX_FAILURES):
        clock.now += 400  # past the cached reading
        await unit.poll()
    asked = unit.asked

    clock.now += 400
    await unit.poll()

    # A unit that has answered once keeps being asked: its silence is a link
    # problem, which the next poll may not have.
    assert unit.asked > asked
