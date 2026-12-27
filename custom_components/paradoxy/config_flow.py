"""Config flow for Paradox PRT3 / BUS2SER."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .client import PRT3Client, PRT3ConnectionError
from .const import (
    CONF_ALLOW_DISARM,
    CONF_AREAS,
    CONF_POLL_INTERVAL,
    CONF_USER_CODE,
    CONF_ZONES,
    DEFAULT_AREAS,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_ZONES,
    DOMAIN,
    MAX_AREAS,
    MAX_ZONES,
    MIN_AREAS,
    MIN_ZONES,
)

_LOGGER = logging.getLogger(__name__)


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): cv.string,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): cv.port,
            vol.Required(CONF_AREAS, default=defaults.get(CONF_AREAS, DEFAULT_AREAS)): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_AREAS, max=MAX_AREAS)
            ),
            vol.Required(CONF_ZONES, default=defaults.get(CONF_ZONES, DEFAULT_ZONES)): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_ZONES, max=MAX_ZONES)
            ),
            vol.Optional(CONF_USER_CODE, default=defaults.get(CONF_USER_CODE, "")): cv.string,
            vol.Required(CONF_ALLOW_DISARM, default=defaults.get(CONF_ALLOW_DISARM, False)): cv.boolean,
            vol.Required(
                CONF_POLL_INTERVAL, default=defaults.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
            ): vol.All(vol.Coerce(int), vol.Range(min=10, max=3600)),
        }
    )


async def _validate(data: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    code = data.get(CONF_USER_CODE, "")
    if code and (not code.isdigit() or len(code) not in (4, 6)):
        errors[CONF_USER_CODE] = "bad_code"
    client = PRT3Client(data[CONF_HOST], data[CONF_PORT], data[CONF_AREAS], data[CONF_ZONES])
    try:
        await client.test_connection()
    except PRT3ConnectionError as err:
        _LOGGER.debug("connection test failed: %s", err)
        errors["base"] = "cannot_connect"
    return errors


class PRT3ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}")
            self._abort_if_unique_id_configured()
            errors = await _validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=f"Paradox EVO ({user_input[CONF_HOST]})", data=user_input
                )
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> PRT3OptionsFlow:
        return PRT3OptionsFlow()


class PRT3OptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            errors = await _validate(user_input)
            if not errors:
                return self.async_create_entry(title="", data=user_input)
            current = user_input
        return self.async_show_form(step_id="init", data_schema=_schema(current), errors=errors)
