"""One alarm_control_panel per area."""

from __future__ import annotations

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PRT3ConfigEntry
from .client import PRT3Client, PRT3CommandError, PRT3ConnectionError
from .const import CONF_ALLOW_DISARM, CONF_USER_CODE
from .entity import PRT3Entity

_STATE_MAP = {
    "disarmed": AlarmControlPanelState.DISARMED,
    "armed_away": AlarmControlPanelState.ARMED_AWAY,
    "armed_home": AlarmControlPanelState.ARMED_HOME,
    "armed_night": AlarmControlPanelState.ARMED_NIGHT,
    "arming": AlarmControlPanelState.ARMING,
    "pending": AlarmControlPanelState.PENDING,
    "triggered": AlarmControlPanelState.TRIGGERED,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: PRT3ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    data = {**entry.data, **entry.options}
    has_code = bool(data.get(CONF_USER_CODE))
    allow_disarm = bool(data.get(CONF_ALLOW_DISARM)) and has_code
    async_add_entities(
        PRT3AreaPanel(client, entry.entry_id, area, has_code, allow_disarm)
        for area in client.state.areas
    )


class PRT3AreaPanel(PRT3Entity, AlarmControlPanelEntity):
    _attr_code_arm_required = False

    def __init__(
        self, client: PRT3Client, entry_id: str, area: int, has_code: bool, allow_disarm: bool
    ) -> None:
        super().__init__(client, entry_id)
        self._area = area
        self._has_code = has_code
        self._allow_disarm = allow_disarm
        self._attr_unique_id = f"{entry_id}_area_{area}"
        features = AlarmControlPanelEntityFeature(0)
        if has_code:
            features |= (
                AlarmControlPanelEntityFeature.ARM_AWAY
                | AlarmControlPanelEntityFeature.ARM_HOME
                | AlarmControlPanelEntityFeature.ARM_NIGHT
            )
        self._attr_supported_features = features
        # Disarm from HA asks for a PIN in the UI; it still has to match the panel user code.
        self._attr_code_format = CodeFormat.NUMBER if allow_disarm else None

    @property
    def _state(self):
        return self._client.state.areas[self._area]

    @property
    def name(self) -> str:
        label = self._state.label.strip()
        return label or f"Area {self._area}"

    @property
    def available(self) -> bool:
        return super().available and self._state.known

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        return _STATE_MAP.get(self._state.ha_state)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        a = self._state
        return {
            "area": self._area,
            "arm_mode": {"D": "disarmed", "A": "regular", "F": "force", "S": "stay", "I": "instant"}.get(a.arm),
            "ready": not a.not_ready,
            "trouble": a.trouble,
            "zone_in_memory": a.zone_in_memory,
            "in_programming": a.in_programming,
            "strobe": a.strobe,
            "exit_delay": a.exit_delay,
            "entry_delay": a.entry_delay,
        }

    async def _run(self, coro) -> None:
        try:
            await coro
        except PRT3CommandError as err:
            raise HomeAssistantError(f"Panel rejected the command: {err}") from err
        except PRT3ConnectionError as err:
            raise HomeAssistantError(f"Panel not reachable: {err}") from err

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self._run(self._client.arm(self._area, "A"))

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._run(self._client.arm(self._area, "S"))

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        await self._run(self._client.arm(self._area, "I"))

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        if not self._allow_disarm:
            raise HomeAssistantError("Disarming from Home Assistant is disabled in the integration options")
        if code != self._client.user_code:
            raise HomeAssistantError("Wrong code")
        await self._run(self._client.disarm(self._area))
