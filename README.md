# Paradox PRT3 / BUS2SER for Home Assistant

[![Validate](https://github.com/rkapsi/paradoxy/actions/workflows/validate.yml/badge.svg)](https://github.com/rkapsi/paradoxy/actions/workflows/validate.yml)
[![Tests](https://github.com/rkapsi/paradoxy/actions/workflows/tests.yml/badge.svg)](https://github.com/rkapsi/paradoxy/actions/workflows/tests.yml)

A native Home Assistant integration for Paradox Digiplex EVO panels (EVO48, EVO96, EVO192, EVOHD)
using the **APR-PRT3** or **BUS2SER** module's ASCII home-automation protocol, reached over a
serial-to-Ethernet server. No MQTT broker, no add-on.

```
EVO panel --combus--> BUS2SER/PRT3 --RS-232--> serial server (Waveshare, USR, Elfin...) --TCP--> Home Assistant
```

## What you get

- One `binary_sensor` per zone (open/closed), named after the zone label in the panel, with
  tamper / alarm / bypass / low-battery / supervision as attributes.
- One `alarm_control_panel` per area: disarmed, armed_away (regular/force), armed_home (stay),
  armed_night (instant), arming (exit delay), pending (entry delay), triggered.
- A "Panel link" diagnostic sensor that goes off when the serial server is unreachable or the
  module reports `COMM&fail` to the panel.
- Live updates from the module's event stream, plus a periodic area status poll as a safety net.
- Automatic reconnect with backoff if the serial server drops the socket.

## Panel side

1. Wire the BUS2SER/PRT3 to the combus (RED/BLK/GRN/YEL), power the panel down first.
2. In installer programming, section **[4003]**, enter the module's serial number, then:
   - **[001]**: switch on every area the module should report.
   - **[016]**: option **[1] ON** (serial port), **[2]/[3]** baud rate, **[4] ON** (home-automation
     mode). Baud: `[2] OFF [3] OFF` 2400, `[2] ON [3] OFF` 9600, `[2] OFF [3] ON` 19200,
     `[2] ON [3] ON` 57600.
3. Create a user code for Home Assistant (with the master code) if you want to arm/disarm.

## Serial server

Transparent TCP server mode, 8N1, no flow control, same baud as [016], no "Modbus" protocol.
Plain DB9 straight cable between the module (female DB9) and the server (male DB9).

Test from a shell before installing anything:

```
python3 -c "
import socket,time
s=socket.create_connection(('SERVER_IP',4196)); s.settimeout(1)
s.sendall(b'RA001\r'); t=time.time()
while time.time()-t<5:
    try: print(s.recv(1024))
    except socket.timeout: pass
"
```

Expect `b'RA001DOOOOOO\r'` (area 1 disarmed) back.

## Install

**Marketplace / HACS**: search for *Paradox PRT3 / BUS2SER*, install, restart HA. Until the
integration is listed in the default catalog, add `https://github.com/rkapsi/paradoxy` as a custom
repository (type *Integration*) first.

**Manual**: copy `custom_components/paradoxy` into your `config/custom_components/` and restart.

Then *Settings → Devices & services → Add integration → Paradox PRT3 / BUS2SER* and fill in:

| Field | Meaning |
|---|---|
| Host / port | the serial server |
| Areas | how many partitions to create panels for (1–8) |
| Zones | highest zone number to create sensors for (1–192) |
| User code | panel user code the integration uses to arm/disarm (optional) |
| Allow disarm | if off, HA can only arm; disarming stays keypad/fob only |
| Poll interval | how often area status is re-read even without events |

Disarming from the HA UI asks for a PIN; it must equal the configured user code.

## Notes

- Zone labels come from the panel (`ZL` request). Rename the zone in the panel and reload the
  integration to pick it up.
- Device class (door/window/motion/...) is guessed from the label; override it per entity in HA
  if the guess is wrong.
- Virtual inputs (`VO`/`VC`) and utility keys (`UK`) are implemented in the client but not yet
  exposed as entities.
- Protocol reference: Paradox *"ASCII Protocol Programming Instructions"* (PRT3).

## Development

```
python -m venv venv && venv/bin/pip install pytest-homeassistant-custom-component
venv/bin/pip install -c venv/lib/python3.*/site-packages/homeassistant/package_constraints.txt habluetooth
venv/bin/python -m pytest tests -q
```

`tests/fake_panel.py` is a stand-alone fake module you can run and point the integration at:
`python tests/fake_panel.py 4196`, then type `o 3` / `c 3` to open and close zone 3.

### Releasing

1. Bump `version` in `custom_components/paradoxy/manifest.json`.
2. Create a GitHub **release** (not only a tag) named `vX.Y.Z` with the same version; the
   `Release` workflow fails if they differ. HACS installs from releases.
