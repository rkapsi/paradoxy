"""Paradox PRT3 / BUS2SER integration: EVO panels over the ASCII home-automation protocol."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .client import PRT3Client, PRT3ConnectionError
from .const import (
    CONF_AREAS,
    CONF_POLL_INTERVAL,
    CONF_USER_CODE,
    CONF_ZONES,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.ALARM_CONTROL_PANEL, Platform.BINARY_SENSOR]

type PRT3ConfigEntry = ConfigEntry[PRT3Client]


async def async_setup_entry(hass: HomeAssistant, entry: PRT3ConfigEntry) -> bool:
    data = {**entry.data, **entry.options}
    client = PRT3Client(
        host=data[CONF_HOST],
        port=data[CONF_PORT],
        areas=data[CONF_AREAS],
        zones=data[CONF_ZONES],
        user_code=data.get(CONF_USER_CODE) or None,
        poll_interval=data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
    )

    # Fail fast with a clear message if the serial server or module isn't answering.
    try:
        await client.test_connection()
    except PRT3ConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err

    await client.start()
    entry.runtime_data = client

    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Paradox",
        model="PRT3 / BUS2SER",
        name=entry.title,
        configuration_url=f"http://{data[CONF_HOST]}/",
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: PRT3ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PRT3ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.stop()
    return unload_ok
