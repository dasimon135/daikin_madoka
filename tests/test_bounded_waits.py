"""No call into the radio may hold a poll, an unload or a Reconnect forever.

Three awaits had no deadline of their own: the device information read at the
end of a successful poll, and `controller.stop()` on unload and on Reconnect.
Each walks GATT or tears a link down through a proxy, and a link that stops
answering in the middle leaves them waiting. A poll that never returns stops
all later polls; an unload that never returns blocks the reload behind it.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from pymadoka.connection import ConnectionStatus
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.daikin_madoka.const import CONF_FRIENDLY_NAME, CONF_MAC, DOMAIN
from custom_components.daikin_madoka.coordinator import MadokaCoordinator

MAC = "D0:CF:13:0F:11:F6"
COORDINATOR = "custom_components.daikin_madoka.coordinator"
# Far longer than the patched deadlines, far shorter than a hung test run.
PATIENCE = 5


async def _never() -> None:
    await asyncio.Event().wait()


def _controller() -> MagicMock:
    controller = MagicMock()
    controller.connection.address = MAC
    controller.connection.name = "Daikin"
    controller.connection.connection_status = ConnectionStatus.CONNECTED
    controller.connection.connected_source = None
    controller.connection.pairing_timeout_rounds = 0
    controller.update = AsyncMock()
    controller.refresh_status.return_value = {"set_point": {"cooling_set_point": 25}}
    controller.info = {}
    return controller


def _coordinator(hass: HomeAssistant, controller: MagicMock) -> MadokaCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_MAC: MAC, CONF_FRIENDLY_NAME: "Salon"})
    entry.add_to_hass(hass)
    token = config_entries.current_entry.set(entry)
    try:
        return MadokaCoordinator(hass, controller, scan_interval=60)
    finally:
        config_entries.current_entry.reset(token)


async def test_device_information_that_never_comes_does_not_hold_the_poll(
    hass: HomeAssistant,
) -> None:
    controller = _controller()
    controller.read_info = AsyncMock(side_effect=_never)
    coordinator = _coordinator(hass, controller)

    with patch(f"{COORDINATOR}.DEVICE_INFO_READ_TIMEOUT", 0.01, create=True):
        await asyncio.wait_for(coordinator.async_refresh(), PATIENCE)

    # The poll itself answered: the missing device page details cost nothing.
    assert coordinator.last_update_success
    assert coordinator.data == {"set_point": {"cooling_set_point": 25}}


async def test_reconnect_does_not_wait_for_a_link_that_will_not_close(
    hass: HomeAssistant,
) -> None:
    controller = _controller()
    controller.stop = AsyncMock(side_effect=_never)
    coordinator = _coordinator(hass, controller)

    # The attempt Reconnect then makes is test_reconnect_attempt's subject.
    with (
        patch(f"{COORDINATOR}.STOP_TIMEOUT", 0.01, create=True),
        patch.object(coordinator, "async_refresh", AsyncMock()),
        patch.object(coordinator, "async_request_refresh", AsyncMock()),
    ):
        await asyncio.wait_for(coordinator.async_reconnect(), PATIENCE)

    # Left ready for the next poll to connect again, as after a clean stop.
    assert controller.connection._closing is False
    assert controller.connection.connection_status is ConnectionStatus.DISCONNECTED
    coordinator.async_shutdown_extras()
    await coordinator.async_shutdown()


async def test_unload_does_not_wait_for_a_link_that_will_not_close() -> None:
    from custom_components.daikin_madoka import _safe_stop

    controller = _controller()
    controller.stop = AsyncMock(side_effect=_never)

    with patch("custom_components.daikin_madoka.STOP_TIMEOUT", 0.01, create=True):
        await asyncio.wait_for(_safe_stop(controller), PATIENCE)
