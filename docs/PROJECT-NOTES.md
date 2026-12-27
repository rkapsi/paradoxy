# Project notes — Paradox EVO192 into Home Assistant

Everything decided and verified so far, so work can continue without the original chat.

## Goal
Get zone (door/window reed) state and arm/disarm of a Paradox EVO192 into Home Assistant,
without touching the monitoring company's setup.

## Hardware in the house
- **Panel**: Paradox EVO192, firmware **V3.20**. Combus modules: keypads (K641-style LCD),
  **ZX8** 8-zone expander (downstairs reeds are on it), **PCS250** GPRS communicator on the panel's
  **Serial** header (used by the monitoring company; must stay there — on EBUS it drops to GSM
  mode and the receiver's supervision fails).
- **No IP150 / IP150+** (IP150+ was returned; it can't coexist with the PCS250 on the single
  serial header, and PAI can't talk to it anyway because of Swan encryption).
- **No 307USB** yet. Only needed for BabyWare backups; every setting in this project is done at
  the keypad. If ever used: swap it for the PCS250 temporarily, with the monitoring account on test.
- Codes: user has the **installer code** and the **master code**. An HA user code was created with
  the master code (hold [0] + master → user number → code → options → areas).

## Chosen path: BUS2SER on the combus → RS-232 → Ethernet
- **BUS2SER** (Paradox, SN 82004340, V1.20) is the current PRT3 without USB/parallel. Same PCB
  (silkscreen still says APR-PRT3), same firmware/protocol, same programming sections. Bought from
  megateh.ee (~64 € incl. VAT).
- Wired to the **ZX8's** RED/BLK/GRN/YEL (the EVO's own terminals were a rat's nest), using a
  6-core cable (white/blue unused). Panel powered down (mains then battery) in installer mode
  first; monitoring company warned.
- **Keypad programming** (hold [0], installer code, section [4003], serial 82004340):
  - [001] partition assignment: all eight on → `(12345678)`.
  - [016] serial options: `(1*34****)` = port on, 19200 baud, home-automation mode.
    Baud table: [2]off/[3]off 2400, [2]on/[3]off 9600, [2]off/[3]on 19200, [2]on/[3]on 57600.
- **Serial server**: Waveshare *RS232/485/422 to PoE ETH*, powered by PoE, DB9 to DB9 straight
  male–female cable to the BUS2SER's female DB9. Config: TCP Server, port **4196**, **19200 8N1**,
  no flow control, Protocol None (transparent), DHCP with a router reservation,
  current IP **10.20.33.238**, web login changed from admin/admin.
  Loopback test (pins 2–3 shorted, `nc`) passed before installation.
- **Verified end to end** on 2026-12-27:
  `RA001\r` → `RA001DOOOOOO\r`; unsolicited `G000N001A001` events seen.
  `nc` alone doesn't show replies (sends LF, closes early); use the Python snippet in README.
- ZX8 red LED blinking = normal bus activity.

## Software decision
- **PAI (ParadoxAlarmInterface) 3.8+** supports PRT3 ASCII but only on a *local* serial device:
  `paradox/connections/serial/connection.py` does `os.access(port_path)` before
  `serial_asyncio.create_serial_connection`, so `socket://host:port` is rejected. The HA app
  ("Apps" = former add-ons, Settings → Apps → ⋮ → Repositories,
  `https://github.com/ParadoxAlarmInterface/hassio-repository`) is installed but unusable as-is.
  A 4-line patch (skip `os.access` when `"://" in port_path`) would make it work; not done.
- **Decision: native custom integration** (this repo), installed via HACS. No MQTT.
- HA is **Home Assistant OS** (Core 2026.12.3, Supervisor 2026.12.4, OS 18.4). User's desktop is
  Arch Linux; Chrome there has no GPU/WebGL (irrelevant to HA).

## Integration status (v0.1.0)
- Tested in a real HA core (2026.2.3 in a venv) against `tests/fake_panel.py`: config flow,
  entities, live events, arm away/home, disarm with PIN, reconnect, unload. **Not yet run against
  the real panel.**
- First real-world checks to do: zone labels arrive via `ZL`; whether EVO192 emits G065 N001/N002
  (exit/entry delay) and G064 (armed) status events; what happens on `!` (buffer full) during the
  initial sync with many zones (there's a 50 ms gap between commands).
- Install for testing without HACS: copy `custom_components/paradox_prt3` to
  `/config/custom_components/`, restart, add integration: host 10.20.33.238, port 4196, areas 1,
  zones = highest zone number, user code, allow-disarm off at first.
- For HACS: push this repo to GitHub, fix the URLs in `manifest.json`, add as custom repository.

## Mounting plate (3D print)
- Designed in the Claude 3D Builds artifact "BUS2SER mounting plate"
  (https://claude.ai/artifact/EJbHKoUuurV1EyKp1bnTbX). Source `docs/bus2ser-mounting-plate.partdown.txt`,
  STL `docs/bus2ser-mounting-plate.stl`.
- Board measured: 143 × 53.5 × 1.64 mm. Holes Ø3, **132.5 mm** apart along the long edge
  (first print with 132 was a dud), 38 mm apart front–back, 5.5 mm from the rear edge,
  10 mm from the front (DB9/terminal-block) edge, 5.25 mm from the short edges.
- Plate = board outline, 2 mm thick, four Ø7 × 4.5 mm posts with Ø2.5 through pilot holes for
  3 × 8 mm self-tapping screws, X ribs between posts at half post height, centre post at the X.
  Mounted with double-sided tape on top of the Waveshare.

## Open ideas
- Expose virtual inputs (16, `VO`/`VC`) as switches and utility keys (`UK`) as buttons.
- Diagnostics download with the last raw lines.
- Submit the `socket://` patch to PAI upstream anyway.
