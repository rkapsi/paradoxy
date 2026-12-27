"""Device class guessed from the zone label."""

import sys
from pathlib import Path

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass as C

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.paradoxy.binary_sensor import _guess_class  # noqa: E402


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Vannituba uks", C.DOOR),
        ("Välisuks", C.DOOR),
        ("Valisuks", C.DOOR),
        ("Rõduuks", C.DOOR),
        ("Esiukse andur", C.DOOR),
        ("Front door", C.DOOR),
        ("FRONTDOOR", C.DOOR),
        ("Haustür", C.DOOR),
        ("Garaažiuks", C.GARAGE_DOOR),
        ("Garaaziuks", C.GARAGE_DOOR),
        ("Garage door", C.GARAGE_DOOR),
        ("Köögi aken", C.WINDOW),
        ("Katuseaken", C.WINDOW),
        ("Elutoa aknad", C.WINDOW),
        ("Kitchen window", C.WINDOW),
        ("Liikumisandur", C.MOTION),
        ("Esik PIR", C.MOTION),
        ("Outdoor PIR", C.MOTION),
        ("Suitsuandur", C.SMOKE),
        ("Klaasipurunemine", C.TAMPER),
        ("Esiuks", C.DOOR),
        ("Terrassiuks", C.DOOR),
        ("Tulekahju", C.SMOKE),
        ("Garaaz", C.OPENING),
        ("Elutuba", C.OPENING),
        ("2.k. koridor 1", C.OPENING),
        ("Zone 15", C.OPENING),
        ("Köök", C.OPENING),
        ("", C.OPENING),
    ],
)
def test_guess_class(label: str, expected: C) -> None:
    assert _guess_class(label) == expected
