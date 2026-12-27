"""End-to-end: config flow -> entities -> events -> arm/disarm, against the fake panel."""

import asyncio
import sys
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_panel import Panel  # noqa: E402

from custom_components.paradoxy.const import (  # noqa: E402
    CONF_ALLOW_DISARM,
    CONF_AREAS,
    CONF_POLL_INTERVAL,
    CONF_USER_CODE,
    CONF_ZONES,
    DOMAIN,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.enable_socket]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def panel(socket_enabled):
    p = Panel()
    server = await asyncio.start_server(p.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield p, port
    p.close()
    for w in list(p.clients):
        w.close()
    server.close()
    try:
        await asyncio.wait_for(server.wait_closed(), 2)
    except asyncio.TimeoutError:
        pass


async def _wait(hass: HomeAssistant, entity_id: str, state: str, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        s = hass.states.get(entity_id)
        if s and s.state == state:
            return
        await asyncio.sleep(0.05)
    s = hass.states.get(entity_id)
    raise AssertionError(f"{entity_id} is {s.state if s else None}, wanted {state}")


async def test_flow_entities_and_control(hass: HomeAssistant, panel):
    p, port = panel

    # --- config flow
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM

    bad = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "127.0.0.1", CONF_PORT: 1, CONF_AREAS: 1, CONF_ZONES: 4,
         CONF_USER_CODE: "1234", CONF_ALLOW_DISARM: True, CONF_POLL_INTERVAL: 60},
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"]["base"] == "cannot_connect"

    good = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_AREAS: 1, CONF_ZONES: 4,
         CONF_USER_CODE: "1234", CONF_ALLOW_DISARM: True, CONF_POLL_INTERVAL: 60},
    )
    assert good["type"] is FlowResultType.CREATE_ENTRY
    entry = good["result"]
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # --- entities
    await _wait(hass, "binary_sensor.paradox_evo_127_0_0_1_zone_3", "off")
    assert hass.states.get("binary_sensor.paradox_evo_127_0_0_1_panel_link").state == "on"
    await _wait(hass, "alarm_control_panel.paradox_evo_127_0_0_1_area_1", "disarmed")
    zone3 = hass.states.get("binary_sensor.paradox_evo_127_0_0_1_zone_3")
    assert zone3.attributes["friendly_name"].endswith("Zone 3")

    # --- live zone event
    p.set_zone(3, True)
    await _wait(hass, "binary_sensor.paradox_evo_127_0_0_1_zone_3", "on")
    p.set_zone(3, False)
    await _wait(hass, "binary_sensor.paradox_evo_127_0_0_1_zone_3", "off")

    # --- arm / disarm
    panel_id = "alarm_control_panel.paradox_evo_127_0_0_1_area_1"
    await hass.services.async_call(
        "alarm_control_panel", "alarm_arm_away", {"entity_id": panel_id}, blocking=True
    )
    await _wait(hass, panel_id, "armed_away")
    await hass.services.async_call(
        "alarm_control_panel", "alarm_arm_home", {"entity_id": panel_id}, blocking=True
    )
    await _wait(hass, panel_id, "armed_home")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "alarm_control_panel", "alarm_disarm",
            {"entity_id": panel_id, "code": "9999"}, blocking=True,
        )
    await hass.services.async_call(
        "alarm_control_panel", "alarm_disarm", {"entity_id": panel_id, "code": "1234"}, blocking=True
    )
    await _wait(hass, panel_id, "disarmed")

    # --- unload
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
