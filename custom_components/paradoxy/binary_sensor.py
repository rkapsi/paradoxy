"""Zone binary sensors, plus one for the module <-> panel link."""

from __future__ import annotations

import re

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PRT3ConfigEntry
from .client import PRT3Client
from .entity import PRT3Entity

# Pick an icon/device class from the zone label the installer typed into the panel.
# Door/window words match as a suffix too, so compounds work: "Välisuks", "Rõduuks",
# "Katuseaken", "Haustür", "Etuovi". Motion comes before door so "Outdoor PIR" is motion.
# A bare room name ("Garaaz", "Elutuba") says nothing about the sensor and stays OPENING.
_CLASS_HINTS: list[tuple[re.Pattern[str], BinarySensorDeviceClass]] = [
    (re.compile(r"\bgarage\b|garaa[zž]i?uks", re.I), BinarySensorDeviceClass.GARAGE_DOOR),
    (re.compile(r"\b(pir|motion)\b|liikumis|liike|bewegung|mouvement", re.I), BinarySensorDeviceClass.MOTION),
    (re.compile(r"\bsmoke\b|suits|tulekahju|savu|rauch|fumée", re.I), BinarySensorDeviceClass.SMOKE),
    (re.compile(r"(door|uks|uksed|ukse|ovi|tür|porte|puerta)\b", re.I), BinarySensorDeviceClass.DOOR),
    (re.compile(r"(window|aken|aknad|akna|ikkuna|fenster|fenêtre|ventana)\b", re.I), BinarySensorDeviceClass.WINDOW),
    (re.compile(r"\b(glass|klaas|lasi|glas)\b|klaasipuru", re.I), BinarySensorDeviceClass.TAMPER),
]


def _guess_class(label: str) -> BinarySensorDeviceClass:
    for pattern, cls in _CLASS_HINTS:
        if pattern.search(label):
            return cls
    return BinarySensorDeviceClass.OPENING


async def async_setup_entry(
    hass: HomeAssistant, entry: PRT3ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        PRT3ZoneSensor(client, entry.entry_id, zone) for zone in client.state.zones
    ]
    entities.append(PRT3LinkSensor(client, entry.entry_id))
    async_add_entities(entities)


class PRT3ZoneSensor(PRT3Entity, BinarySensorEntity):
    def __init__(self, client: PRT3Client, entry_id: str, zone: int) -> None:
        super().__init__(client, entry_id)
        self._zone = zone
        self._attr_unique_id = f"{entry_id}_zone_{zone:03d}"
        self._attr_translation_key = "zone"
        self._attr_translation_placeholders = {"zone": str(zone)}

    @property
    def _state(self):
        return self._client.state.zones[self._zone]

    @property
    def name(self) -> str:
        label = self._state.label.strip()
        return label or f"Zone {self._zone}"

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        return _guess_class(self._state.label)

    @property
    def is_on(self) -> bool:
        return self._state.open

    @property
    def available(self) -> bool:
        return super().available and self._state.known

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        z = self._state
        return {
            "zone": self._zone,
            "tamper": z.tamper,
            "alarm": z.alarm,
            "fire_alarm": z.fire_alarm,
            "fire_loop_trouble": z.fire_trouble,
            "supervision_lost": z.supervision_lost,
            "low_battery": z.low_battery,
            "bypassed": z.bypassed,
        }


class PRT3LinkSensor(PRT3Entity, BinarySensorEntity):
    """On while the module talks to the panel and we talk to the module."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Panel link"

    def __init__(self, client: PRT3Client, entry_id: str) -> None:
        super().__init__(client, entry_id)
        self._attr_unique_id = f"{entry_id}_link"

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._client.state.connected and self._client.state.comm_ok

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return {
            "serial_server_connected": self._client.state.connected,
            "module_panel_comm_ok": self._client.state.comm_ok,
        }
