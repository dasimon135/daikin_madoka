"""Two thermostats on one ESPHome proxy knock each other off; steer them apart.

Field measurement 2026-09-17 (issue: the "Reconnect after every restart" thread,
David's own proxies). On an ESP32-S3 proxy already carrying one BRC1H link, a
second BRC1H connecting made a link die 6-8 s later - the new one or the old
one, sometimes both - with HCI reason 0x08 (supervision timeout): 55 drops out
of 60 such arrivals over 24 h, none when a thermostat had the proxy to itself.
The scan window (30 ms vs 320 ms) was tested and changed nothing.

What turned one drop into an hours-long episode is Home Assistant's routing:
habluetooth keeps only the ADDRESS of the BLEDevice we offer and re-picks the
proxy by score (RSSI minus penalties), so both thermostats came back to the
same strongest proxy at the next poll and repeated the collision every 120 s.
The episode only ended when a reconnect happened to fail there and the failure
penalty pushed HA to another proxy.

So the lever is that penalty. When a link is lost right after another Madoka
connected through the same proxy (or right after our own connect while another
Madoka was already there), record CONTENDED_PATH_PENALTY failures against that
proxy for this address: at 0.51 x rssi_diff per failure, two of them outweigh
any RSSI lead, and HA picks the next proxy on its own at the next poll.

Rules: only when another proxy this device is BONDED to currently sees it (a
single-proxy install must not be steered into a wall, and an unbonded path
must never become attractive); never for a disconnect we initiated; and if
habluetooth stops exposing the counter, warn once and do nothing.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pymadoka.connection import ConnectionStatus
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.daikin_madoka.const import (
    CONF_BONDED_SOURCES,
    CONF_MAC,
    CONTENDED_DROP_WINDOW_S,
    CONTENDED_PATH_PENALTY,
    CONTENDED_PENALTY_TTL_S,
    DOMAIN,
)
from custom_components.daikin_madoka.coordinator import MadokaCoordinator

MAC_A = "F0:B3:1E:87:AF:FE"
MAC_B = "1C:54:9E:90:E3:0E"
PROXY_SHARED = "D0:CF:13:0F:05:5A"
PROXY_OTHER = "D0:CF:13:0F:11:F6"
BLUETOOTH = "homeassistant.components.bluetooth"
COORDINATOR = "custom_components.daikin_madoka.coordinator"


def _controller(mac: str, source: str | None) -> MagicMock:
    controller = MagicMock()
    controller.connection.address = mac
    controller.connection.name = "Daikin"
    controller.connection.connection_status = (
        ConnectionStatus.CONNECTED if source else ConnectionStatus.DISCONNECTED
    )
    controller.connection.connected_source = source
    controller.connection._closing = False
    controller.connection.pair_timeout = 8.0
    controller.connection.pairing_timeout_rounds = 0
    # The library's own handler, which our wrapper must keep calling.
    controller.connection.on_disconnect = MagicMock(name="library_on_disconnect")
    return controller


def _coordinator(
    hass: HomeAssistant, mac: str, source: str | None, bonded: list[str]
) -> MadokaCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_MAC: mac, CONF_BONDED_SOURCES: bonded}
    )
    entry.add_to_hass(hass)
    token = config_entries.current_entry.set(entry)
    try:
        return MadokaCoordinator(hass, _controller(mac, source), scan_interval=60)
    finally:
        config_entries.current_entry.reset(token)


def _scanner_device(source: str) -> SimpleNamespace:
    return SimpleNamespace(ble_device=SimpleNamespace(details={"source": source}))


def _patched_bluetooth(scanner, seen_via: list[str]):
    """The shared proxy's scanner object, and which proxies currently see MAC_A."""
    return (
        patch(f"{BLUETOOTH}.async_scanner_by_source", return_value=scanner),
        patch(
            f"{BLUETOOTH}.async_scanner_devices_by_address",
            return_value=[_scanner_device(s) for s in seen_via],
        ),
    )


def _drop(coordinator: MadokaCoordinator) -> None:
    """Deliver the library's disconnected callback for the live client."""
    conn = coordinator.controller.connection
    conn.on_disconnect(conn.client)


def _scanner() -> SimpleNamespace:
    return SimpleNamespace(name="atomebuanderie", _connect_failures={})


# --------------------------------------------------------------------------
# The signature: a drop right after a Madoka connect on the same proxy
# --------------------------------------------------------------------------


async def test_old_link_dropped_after_a_sibling_connected_is_steered_away(
    hass: HomeAssistant, caplog
) -> None:
    """Victim = the link that was already there; the newcomer connected 7 s ago."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {MAC_A: CONTENDED_PATH_PENALTY}
    assert "atomebuanderie" in caplog.text
    assert victim.contended_drops == 1
    # The library's own bookkeeping still runs, with the same client.
    victim._library_on_disconnect.assert_called_once_with(
        victim.controller.connection.client
    )


async def test_new_link_dropped_while_a_sibling_was_already_there(
    hass: HomeAssistant,
) -> None:
    """Victim = the newcomer itself, 7 s after its own connect."""
    old = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    old._connected_at = 100.0
    victim._connected_at = 2000.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {MAC_A: CONTENDED_PATH_PENALTY}


async def test_penalty_stacks_on_failures_ha_already_counted(
    hass: HomeAssistant,
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = _scanner()
    scanner._connect_failures[MAC_A] = 1

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2005.0):
        _drop(victim)

    assert scanner._connect_failures[MAC_A] == 1 + CONTENDED_PATH_PENALTY


# --------------------------------------------------------------------------
# Not the signature: nothing is written
# --------------------------------------------------------------------------


async def test_a_drop_with_no_sibling_on_that_proxy_is_not_a_collision(
    hass: HomeAssistant,
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    elsewhere = _coordinator(hass, MAC_B, PROXY_OTHER, [PROXY_OTHER])
    victim._connected_at = 1000.0
    elsewhere._connected_at = 2000.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}


async def test_a_drop_long_after_both_connects_is_not_a_collision(
    hass: HomeAssistant,
) -> None:
    """Mid-session losses are a different family; they must not steer anything."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    sibling = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    sibling._connected_at = 1100.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(
        f"{COORDINATOR}.monotonic", return_value=1100.0 + CONTENDED_DROP_WINDOW_S + 1
    ):
        _drop(victim)

    assert scanner._connect_failures == {}


async def test_no_other_bonded_proxy_in_sight_means_no_steering(
    hass: HomeAssistant,
) -> None:
    """A single-proxy install: demoting the only path would only add failures."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = _scanner()

    # PROXY_OTHER sees the device but holds no bond: steering there would
    # start a pairing nobody is at the thermostat to confirm.
    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}


async def test_a_bonded_alternative_that_does_not_see_the_device_does_not_count(
    hass: HomeAssistant,
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}


async def test_our_own_disconnect_is_not_a_collision(hass: HomeAssistant) -> None:
    """controller.stop() (Reconnect button, unload) sets _closing before dropping."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    victim.controller.connection._closing = True
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}
    victim._library_on_disconnect.assert_called_once()


async def test_a_stale_callback_from_a_failed_candidate_is_ignored(
    hass: HomeAssistant,
) -> None:
    """pymadoka ignores callbacks whose client is not the live one; so do we."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        victim.controller.connection.on_disconnect(object())

    assert scanner._connect_failures == {}
    victim._library_on_disconnect.assert_called_once()


async def test_a_sibling_that_was_unloaded_no_longer_counts(
    hass: HomeAssistant,
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    newcomer.async_shutdown_extras()
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}


# --------------------------------------------------------------------------
# The counter is a habluetooth internal: degrade loudly, never crash
# --------------------------------------------------------------------------


async def test_a_scanner_without_the_counter_warns_once_and_does_nothing(
    hass: HomeAssistant, caplog
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    scanner = SimpleNamespace(name="atomebuanderie")

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)
        _drop(victim)

    assert caplog.text.count("no longer exposes") == 1
    # The library's handler ran both times regardless.
    assert victim._library_on_disconnect.call_count == 2


async def test_a_suspect_alternative_does_not_count(hass: HomeAssistant) -> None:
    """A bonded proxy already carrying a pairing-timeout streak is no refuge.

    Measured 2026-09-18: steering Parents off the shared proxy made HA route it
    through atom-s3-parents, whose bond was dead, and every attempt there put a
    pairing prompt on the thermostat screen.
    """
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0
    victim._pairing.timeout_sources[PROXY_OTHER] = 1
    scanner = _scanner()

    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)

    assert scanner._connect_failures == {}


# --------------------------------------------------------------------------
# The penalty is ours to lift: habluetooth never decays it
# --------------------------------------------------------------------------


def _steered(hass: HomeAssistant, scanner, at: float = 2007.0) -> MadokaCoordinator:
    """A victim that has just been steered off PROXY_SHARED at `at`."""
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = at - 7.0
    newcomer._connected_at = at - 1.0
    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=at):
        _drop(victim)
    return victim


def _lift(victim: MadokaCoordinator, scanner, at: float) -> None:
    with patch(f"{BLUETOOTH}.async_scanner_by_source", return_value=scanner), patch(
        f"{COORDINATOR}.monotonic", return_value=at
    ):
        victim._async_lift_expired_steering()


async def test_the_penalty_holds_until_its_ttl(hass: HomeAssistant) -> None:
    scanner = _scanner()
    victim = _steered(hass, scanner)

    _lift(victim, scanner, 2007.0 + CONTENDED_PENALTY_TTL_S - 1)

    assert scanner._connect_failures == {MAC_A: CONTENDED_PATH_PENALTY}


async def test_the_penalty_is_lifted_after_its_ttl(
    hass: HomeAssistant, caplog
) -> None:
    """habluetooth clears it only on a success THROUGH that proxy, which it no
    longer tries - so without this the thermostat is exiled for good."""
    scanner = _scanner()
    victim = _steered(hass, scanner)

    _lift(victim, scanner, 2007.0 + CONTENDED_PENALTY_TTL_S)

    assert scanner._connect_failures == {}
    assert "allowed again" in caplog.text


async def test_lifting_keeps_the_failures_habluetooth_counted_itself(
    hass: HomeAssistant,
) -> None:
    scanner = _scanner()
    scanner._connect_failures[MAC_A] = 1
    victim = _steered(hass, scanner)

    _lift(victim, scanner, 2007.0 + CONTENDED_PENALTY_TTL_S)

    assert scanner._connect_failures == {MAC_A: 1}


async def test_lifting_leaves_a_counter_habluetooth_already_reset_alone(
    hass: HomeAssistant,
) -> None:
    """A success through the proxy wiped our penalty; what is there now is not
    ours to subtract from."""
    scanner = _scanner()
    victim = _steered(hass, scanner)
    scanner._connect_failures[MAC_A] = 1

    _lift(victim, scanner, 2007.0 + CONTENDED_PENALTY_TTL_S)

    assert scanner._connect_failures == {MAC_A: 1}


async def test_a_second_collision_restarts_the_ttl(hass: HomeAssistant) -> None:
    scanner = _scanner()
    victim = _steered(hass, scanner, at=2007.0)
    newcomer = next(
        c for c in hass.data["daikin_madoka_coordinators"] if c is not victim
    )
    later = 2007.0 + CONTENDED_PENALTY_TTL_S / 2
    victim.controller.connection.connected_source = PROXY_SHARED
    victim._connected_at = later - 7.0
    newcomer._connected_at = later - 1.0
    by_source, seen = _patched_bluetooth(scanner, [PROXY_SHARED, PROXY_OTHER])
    with by_source, seen, patch(f"{COORDINATOR}.monotonic", return_value=later):
        _drop(victim)

    _lift(victim, scanner, 2007.0 + CONTENDED_PENALTY_TTL_S)
    assert scanner._connect_failures == {MAC_A: 2 * CONTENDED_PATH_PENALTY}

    _lift(victim, scanner, later + CONTENDED_PENALTY_TTL_S)
    assert scanner._connect_failures == {}


async def test_every_poll_lifts_what_has_expired(hass: HomeAssistant) -> None:
    scanner = _scanner()
    victim = _steered(hass, scanner)

    with patch.object(
        victim, "_async_update_data_inner", return_value={}
    ), patch(f"{BLUETOOTH}.async_scanner_by_source", return_value=scanner), patch(
        f"{COORDINATOR}.monotonic", return_value=2007.0 + CONTENDED_PENALTY_TTL_S
    ):
        await victim._async_update_data()

    assert scanner._connect_failures == {}


async def test_unloading_lifts_every_penalty(hass: HomeAssistant) -> None:
    """A reload must not leave an invisible exile behind in habluetooth."""
    scanner = _scanner()
    victim = _steered(hass, scanner)

    with patch(f"{BLUETOOTH}.async_scanner_by_source", return_value=scanner):
        victim.async_shutdown_extras()

    assert scanner._connect_failures == {}


async def test_an_exception_in_the_steering_never_reaches_the_library(
    hass: HomeAssistant,
) -> None:
    victim = _coordinator(hass, MAC_A, PROXY_SHARED, [PROXY_SHARED, PROXY_OTHER])
    newcomer = _coordinator(hass, MAC_B, PROXY_SHARED, [PROXY_SHARED])
    victim._connected_at = 1000.0
    newcomer._connected_at = 2000.0

    with patch(
        f"{BLUETOOTH}.async_scanner_devices_by_address", side_effect=RuntimeError
    ), patch(f"{COORDINATOR}.monotonic", return_value=2007.0):
        _drop(victim)  # must not raise

    victim._library_on_disconnect.assert_called_once()
