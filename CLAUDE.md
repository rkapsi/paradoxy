# paradoxy

Home Assistant custom integration (HACS) for Paradox EVO panels via a PRT3 / BUS2SER module
over a TCP serial server. Pure asyncio, no MQTT.

Read `docs/PROJECT-NOTES.md` first: hardware, panel programming, what is verified and what is not.
Protocol PDF: `docs/paradox-ascii-protocol.pdf`.

## Layout
- `custom_components/paradoxy/client.py` — protocol client, no HA imports. State lives in
  `PanelState` (zones, areas, connected, comm_ok). Listeners are called on every change.
- `__init__.py` — config entry setup; `entry.runtime_data` is the `PRT3Client`.
- `config_flow.py` — user + options flow; validates by sending `RA001`.
- `entity.py` — base entity (push updates, availability).
- `binary_sensor.py` — zones + panel link sensor. `alarm_control_panel.py` — areas.
- `tests/fake_panel.py` — fake module/panel over TCP. `tests/test_client.py` tests the client
  alone; `tests/test_integration.py` runs the whole thing inside HA
  (needs `pytest-homeassistant-custom-component`, uses the `socket_enabled` fixture).

## Protocol facts (Paradox ASCII Protocol Programming Instructions)
- Lines end with CR. Replies echo the first 5 chars of the request.
- `RA001` → `RA001` + arm (D/A/F/S/I) + M/O + T/O + N/O + P/O + A/O + S/O.
- `RZ001` → `RZ001` + C/O/T/F + A/O + F/O + S/O + L/O.
- `ZL001`/`AL001`/`UL001` → 16-char label. `AA001A<code>`, `AD001<code>`, `AQ001A`,
  `VO001`/`VC001`, `UK001` → `...&ok` / `...&fail`.
- Events `GxxxNyyyAzzz`: G000 zone ok, G001 open, G002 tamper, G023 bypass, G024 alarm,
  G026 alarm restore, G033/G034 tamper, G041–044 battery/supervision, G009–012 arm,
  G013–022 disarm, G064 status1 (armed modes/alarms), G065 status2 (ready, exit/entry delay).
  Area 000 = all areas, 255 = at least one.
- `COMM&ok` / `COMM&fail` = module↔panel link. `!` = module RX buffer full.
- One command outstanding at a time; 50 ms gap between commands.

## Rules
- Never log or raise with the raw user code; use `_redact()` (client.py). New code-carrying
  commands go in `_CODE_START` / `CODE_COMMANDS`. A future `diagnostics.py` must redact
  `CONF_USER_CODE` with `async_redact_data`.

## Dev
```
python -m venv venv && venv/bin/pip install pytest-homeassistant-custom-component
venv/bin/pip install -c venv/lib/python3.*/site-packages/homeassistant/package_constraints.txt habluetooth
venv/bin/python -m pytest tests -q
```
Real hardware for this project: EVO192 V3.20, BUS2SER V1.20, Waveshare RS232/485/422 to PoE ETH
at port 4196, 19200 8N1, module section [016] = (1*34****).

## Ideas not done yet
- Expose virtual inputs as `switch`, utility keys as `button`.
- Per-zone bypass (not supported by the PRT3 protocol; would need a PGM trick).
- Diagnostics download (`diagnostics.py`) with the raw last N lines.
