"""The manifest asks Home Assistant to set up the Bluetooth proxies first.

`bluetooth_adapters` is the core integration that waits for the integrations
providing remote adapters (ESPHome, Shelly) before the ones that use Bluetooth.
Depending on `bluetooth` alone lets this integration be set up before the
ESPHome entries that carry the proxies its thermostats are bonded through.
"""

import json
from pathlib import Path

MANIFEST = Path(__file__).parent.parent / "custom_components" / "daikin_madoka" / "manifest.json"


def test_bluetooth_proxies_are_set_up_before_the_integration():
    dependencies = json.loads(MANIFEST.read_text(encoding="utf-8"))["dependencies"]

    assert "bluetooth_adapters" in dependencies
    # Still named: the integration imports homeassistant.components.bluetooth.
    assert "bluetooth" in dependencies
