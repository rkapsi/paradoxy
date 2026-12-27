"""Asyncio client for the Paradox PRT3 / BUS2SER ASCII home-automation protocol.

The module speaks plain ASCII lines terminated by CR over RS-232. This client
talks to it through a TCP serial server (e.g. Waveshare / USR / Elfin) in
transparent mode. No Home Assistant imports here so it can be tested alone.

Protocol summary (Paradox "ASCII Protocol Programming Instructions"):

  Requests  -> reply is the first five characters of the request + data
    RA001   -> RA001 D OOOOO     area status
    RZ001   -> RZ001 C OOOO      zone status
    ZL001   -> ZL001 <16 chars>  zone label
    AL001   -> AL001 <16 chars>  area label
    AA001A1234 / AD0011234      arm / disarm, reply ...&ok or ...&fail
  Events    <- GxxxNyyyAzzz      event group, event number, area
  Comms     <- COMM&ok / COMM&fail (module <-> panel link)
  Busy      <- !                 receive buffer full, slow down
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

CR = b"\r"
COMMAND_TIMEOUT = 5.0
INTER_COMMAND_DELAY = 0.05
RECONNECT_MIN = 2.0
RECONNECT_MAX = 60.0
DELAY_MAX = 270.0  # longest exit/entry delay we believe without news (EVO maximum is 255 s)

ARM_STATES = {
    "D": "disarmed",
    "A": "armed_away",
    "F": "armed_away",  # force armed
    "S": "armed_home",  # stay armed
    "I": "armed_night",  # instant armed
}

# Commands that carry the panel user code, and where the code starts in them.
# Any new code-carrying command must be added here so _redact() covers it.
_CODE_START = {"AA": 6, "AD": 5}  # AA<area><mode><code>, AD<area><code>
CODE_COMMANDS = tuple(_CODE_START)


def _redact(text: str) -> str:
    """Return a command or reply with the user code replaced, safe to log or raise."""
    start = _CODE_START.get(text[:2])
    if start is None or len(text) <= start or text[5:6] == "&":  # "&ok" / "&fail" reply
        return text
    return text[:start] + "****"


ArmMode = str  # "A" regular, "F" force, "S" stay, "I" instant


class PRT3Error(Exception):
    """Base error."""


class PRT3ConnectionError(PRT3Error):
    """Could not reach the serial server or the module."""


class PRT3CommandError(PRT3Error):
    """The panel rejected a command (&fail)."""


@dataclass
class ZoneState:
    number: int
    label: str = ""
    open: bool = False
    tamper: bool = False
    fire_trouble: bool = False
    alarm: bool = False
    fire_alarm: bool = False
    supervision_lost: bool = False
    low_battery: bool = False
    bypassed: bool = False
    known: bool = False  # at least one RZ reply or event seen


@dataclass
class AreaState:
    number: int
    label: str = ""
    arm: str = "D"  # D A F S I
    zone_in_memory: bool = False
    trouble: bool = False
    not_ready: bool = False
    in_programming: bool = False
    in_alarm: bool = False
    strobe: bool = False
    exit_delay: bool = False
    entry_delay: bool = False
    delay_since: float = 0.0  # monotonic time the delay flag was set
    exit_assumed: bool = False  # exit_delay set by our own arm command, not reported by the panel
    known: bool = False

    @property
    def ha_state(self) -> str:
        if self.in_alarm:
            return "triggered"
        if self.entry_delay:
            return "pending"
        if self.exit_delay:  # the panel still reports "D" while the exit delay runs
            return "arming"
        return ARM_STATES.get(self.arm, "disarmed")


@dataclass
class PanelState:
    zones: dict[int, ZoneState] = field(default_factory=dict)
    areas: dict[int, AreaState] = field(default_factory=dict)
    connected: bool = False  # TCP link to the serial server
    comm_ok: bool = True  # module <-> panel link (COMM&ok/&fail)


UpdateCallback = Callable[[], None]


class PRT3Client:
    """Connects to the module over TCP, keeps PanelState current, sends commands."""

    def __init__(
        self,
        host: str,
        port: int,
        areas: int,
        zones: int,
        user_code: str | None = None,
        poll_interval: float = 60.0,
    ) -> None:
        self.host = host
        self.port = port
        self.n_areas = areas
        self.n_zones = zones
        self.user_code = user_code or ""
        self.poll_interval = poll_interval

        self.state = PanelState(
            zones={z: ZoneState(z) for z in range(1, zones + 1)},
            areas={a: AreaState(a) for a in range(1, areas + 1)},
        )

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._run_task: asyncio.Task | None = None
        self._poll_task: asyncio.Task | None = None
        self._stopping = False

        self._cmd_lock = asyncio.Lock()
        self._pending_prefix: str | None = None
        self._pending_future: asyncio.Future[str] | None = None

        self._listeners: list[UpdateCallback] = []
        self._area_refresh: set[int] = set()
        self._area_refresh_event = asyncio.Event()

    # ------------------------------------------------------------------ public

    def add_listener(self, cb: UpdateCallback) -> Callable[[], None]:
        self._listeners.append(cb)

        def _remove() -> None:
            if cb in self._listeners:
                self._listeners.remove(cb)

        return _remove

    async def start(self) -> None:
        self._stopping = False
        self._run_task = asyncio.create_task(self._run(), name="prt3-run")

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._poll_task, self._run_task):
            if task:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        await self._close()

    async def test_connection(self) -> str:
        """Open, ask area 1 status, close. Returns the raw reply. Used by the config flow."""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=COMMAND_TIMEOUT
            )
        except (OSError, asyncio.TimeoutError) as err:
            raise PRT3ConnectionError(f"cannot connect to {self.host}:{self.port}") from err
        try:
            writer.write(b"RA001" + CR)
            await writer.drain()
            deadline = asyncio.get_running_loop().time() + COMMAND_TIMEOUT
            buf = b""
            while asyncio.get_running_loop().time() < deadline:
                try:
                    chunk = await asyncio.wait_for(reader.read(256), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if not chunk:
                    break
                buf += chunk
                for raw in buf.split(CR):
                    line = raw.decode("ascii", "replace").strip()
                    if line.startswith("RA001"):
                        return line
            raise PRT3ConnectionError("no reply from the module (check baud rate and section [016])")
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def arm(self, area: int, mode: ArmMode = "A") -> None:
        if not self.user_code:
            raise PRT3CommandError("no user code configured")
        await self._command_ok(f"AA{area:03d}{mode}{self.user_code}")
        self._set_exit_delay(area)
        self._schedule_area_refresh(area)

    async def quick_arm(self, area: int, mode: ArmMode = "A") -> None:
        await self._command_ok(f"AQ{area:03d}{mode}")
        self._set_exit_delay(area)
        self._schedule_area_refresh(area)

    async def disarm(self, area: int) -> None:
        if not self.user_code:
            raise PRT3CommandError("no user code configured")
        await self._command_ok(f"AD{area:03d}{self.user_code}")
        self._set_arm_hint(area, armed=False)
        self._notify()
        self._schedule_area_refresh(area)

    async def virtual_input(self, number: int, closed: bool) -> None:
        await self._command_ok(f"{'VC' if closed else 'VO'}{number:03d}")

    async def utility_key(self, number: int) -> None:
        await self._command_ok(f"UK{number:03d}")

    async def refresh_area(self, area: int) -> None:
        reply = await self.command(f"RA{area:03d}")
        self._parse_area_status(area, reply)
        self._notify()

    async def refresh_zone(self, zone: int) -> None:
        reply = await self.command(f"RZ{zone:03d}")
        self._parse_zone_status(zone, reply)
        self._notify()

    # ---------------------------------------------------------------- internals

    def _notify(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("listener failed")

    async def _run(self) -> None:
        backoff = RECONNECT_MIN
        while not self._stopping:
            try:
                await self._connect()
                backoff = RECONNECT_MIN
                self._poll_task = asyncio.create_task(self._poll_loop(), name="prt3-poll")
                await self._read_loop()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("PRT3 link error: %s", err)
            finally:
                if self._poll_task:
                    self._poll_task.cancel()
                    self._poll_task = None
                await self._close()
                self._fail_pending("connection closed")
            if self._stopping:
                break
            self.state.connected = False
            self._notify()
            _LOGGER.info("PRT3 reconnecting in %.0f s", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_MAX)

    async def _connect(self) -> None:
        _LOGGER.debug("connecting to %s:%s", self.host, self.port)
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=COMMAND_TIMEOUT
            )
        except (OSError, asyncio.TimeoutError) as err:
            raise PRT3ConnectionError(f"cannot connect to {self.host}:{self.port}") from err
        self.state.connected = True
        _LOGGER.info("connected to PRT3 at %s:%s", self.host, self.port)
        self._notify()

    async def _close(self) -> None:
        if self._writer:
            try:
                self._writer.close()
                await asyncio.wait_for(self._writer.wait_closed(), timeout=2)
            except Exception:  # noqa: BLE001
                pass
        self._writer = None
        self._reader = None
        self.state.connected = False

    async def _read_loop(self) -> None:
        assert self._reader is not None
        buf = b""
        while True:
            chunk = await self._reader.read(1024)
            if not chunk:
                raise PRT3ConnectionError("serial server closed the connection")
            buf += chunk
            while CR in buf or b"\n" in buf:
                # lines end with CR; tolerate LF too
                idx_cr = buf.find(CR)
                idx_lf = buf.find(b"\n")
                idx = min(i for i in (idx_cr, idx_lf) if i >= 0)
                raw, buf = buf[:idx], buf[idx + 1 :]
                line = raw.decode("ascii", "replace").strip()
                if line:
                    self._handle_line(line)

    def _handle_line(self, line: str) -> None:
        shown = _redact(line)
        _LOGGER.debug("<- %s", shown)
        if line == "!":
            _LOGGER.warning("module receive buffer full; slowing down")
            return
        if line.startswith("COMM&"):
            ok = line.endswith("&ok")
            if ok != self.state.comm_ok:
                self.state.comm_ok = ok
                _LOGGER.log(logging.INFO if ok else logging.ERROR, "module <-> panel link: %s", shown)
                self._notify()
            return
        if (
            self._pending_prefix
            and self._pending_future
            and not self._pending_future.done()
            and line.startswith(self._pending_prefix)
        ):
            self._pending_future.set_result(line)
            return
        if line.startswith("G") and len(line) >= 12 and line[4] == "N" and line[8] == "A":
            self._handle_event(line)
            return
        _LOGGER.debug("unhandled line: %s", shown)

    # -- events

    def _handle_event(self, line: str) -> None:
        try:
            group = int(line[1:4])
            number = int(line[5:8])
            area = int(line[9:12])
        except ValueError:
            _LOGGER.debug("bad event line: %s", line)
            return

        changed = False
        zone = self.state.zones.get(number) if 1 <= number <= self.n_zones else None

        if group == 0 and zone:  # zone OK
            changed = zone.open or zone.tamper or zone.fire_trouble or not zone.known
            zone.open = zone.tamper = zone.fire_trouble = False
            zone.known = True
        elif group == 1 and zone:  # zone open
            changed = not zone.open or not zone.known
            zone.open, zone.known = True, True
        elif group == 2 and zone:  # tampered
            changed = not zone.tamper
            zone.tamper, zone.known = True, True
        elif group == 3 and zone:  # fire loop trouble
            changed = not zone.fire_trouble
            zone.fire_trouble, zone.known = True, True
        elif group == 23 and zone:  # bypassed
            changed = not zone.bypassed
            zone.bypassed = True
        elif group in (24, 8) and zone:  # zone in alarm
            changed = not zone.alarm
            zone.alarm = True
            self._schedule_area_refresh(area)
        elif group == 25 and zone:  # fire alarm
            changed = not zone.fire_alarm
            zone.fire_alarm = True
            self._schedule_area_refresh(area)
        elif group == 26 and zone:  # alarm restore
            changed = zone.alarm
            zone.alarm = False
            self._schedule_area_refresh(area)
        elif group == 27 and zone:
            changed = zone.fire_alarm
            zone.fire_alarm = False
            self._schedule_area_refresh(area)
        elif group == 33 and zone:  # zone tamper
            changed = not zone.tamper
            zone.tamper = True
        elif group == 34 and zone:  # tamper restore
            changed = zone.tamper
            zone.tamper = False
        elif group == 41 and zone:
            changed = not zone.low_battery
            zone.low_battery = True
        elif group == 42 and zone:
            changed = not zone.supervision_lost
            zone.supervision_lost = True
        elif group == 43 and zone:  # low battery restore
            changed = zone.low_battery
            zone.low_battery = False
        elif group == 44 and zone:  # supervision restore
            changed = zone.supervision_lost
            zone.supervision_lost = False
        elif group in (9, 10, 11, 12):  # arming
            self._set_arm_hint(area, armed=True)
            self._schedule_area_refresh(area)
            changed = True
        elif group in (13, 14, 15, 16, 17, 18, 19, 20, 21, 22):  # disarm / alarm cancelled
            self._set_arm_hint(area, armed=False)
            self._schedule_area_refresh(area)
            changed = True
        elif group == 30 or group == 31:  # special / duress alarm
            self._schedule_area_refresh(area)
        elif group == 64:  # status 1: armed modes & alarms
            self._handle_status1(number, area)
            changed = True
        elif group == 65:  # status 2: ready, exit/entry delay, ...
            self._handle_status2(number, area)
            changed = True
        elif group == 45 and number in (6, 7):  # installer in/out of programming
            for a in self._areas_for(area):
                a.in_programming = number == 6
            changed = True

        if changed:
            self._notify()

    def _areas_for(self, area: int) -> list[AreaState]:
        if area in (0, 255):
            return list(self.state.areas.values())
        a = self.state.areas.get(area)
        return [a] if a else []

    def _set_arm_hint(self, area: int, armed: bool) -> None:
        """Provisional state until the RA poll confirms it."""
        for a in self._areas_for(area):
            if armed:
                if a.arm == "D":
                    a.arm = "A"
            else:
                a.arm = "D"
                a.in_alarm = False
                a.exit_delay = a.entry_delay = a.exit_assumed = False
            a.known = True

    def _set_exit_delay(self, area: int) -> None:
        """The panel accepted an arm command: show "arming" until it reports armed.

        During the exit delay RA still answers "D", so without this the area would look
        disarmed and could not be disarmed again from the UI.
        """
        for a in self._areas_for(area):
            if a.arm == "D":
                a.exit_delay = a.exit_assumed = True
                a.entry_delay = False
                a.delay_since = time.monotonic()
        self._notify()

    def _handle_status1(self, number: int, area: int) -> None:
        for a in self._areas_for(area):
            if number in (0, 1, 2, 3):
                a.arm = "AFSI"[number]
                a.exit_delay = a.exit_assumed = False  # "armed" arrives once the exit delay has run out
            elif number in (4, 5, 6, 7):
                a.in_alarm = True
            a.known = True
        self._schedule_area_refresh(area)

    def _handle_status2(self, number: int, area: int) -> None:
        for a in self._areas_for(area):
            if number == 0:  # ready
                a.not_ready = False
            elif number == 1:  # exit delay
                a.exit_delay = True
                a.entry_delay = False
                a.delay_since = time.monotonic()
            elif number == 2:  # entry delay
                a.entry_delay = True
                a.delay_since = time.monotonic()
            elif number == 3:
                a.trouble = True
            elif number == 4:
                a.zone_in_memory = True
            a.known = True
        self._schedule_area_refresh(area)

    def _schedule_area_refresh(self, area: int) -> None:
        if area in (0, 255):
            self._area_refresh.update(self.state.areas.keys())
        elif area in self.state.areas:
            self._area_refresh.add(area)
        self._area_refresh_event.set()

    # -- commands

    async def command(self, cmd: str) -> str:
        """Send a command and return the reply line that echoes its first 5 chars."""
        if not self._writer:
            raise PRT3ConnectionError("not connected")
        async with self._cmd_lock:
            loop = asyncio.get_running_loop()
            self._pending_prefix = cmd[:5]
            self._pending_future = loop.create_future()
            _LOGGER.debug("-> %s", _redact(cmd))
            try:
                self._writer.write(cmd.encode("ascii") + CR)
                await self._writer.drain()
                reply = await asyncio.wait_for(self._pending_future, COMMAND_TIMEOUT)
            except asyncio.TimeoutError as err:
                raise PRT3ConnectionError(f"timeout waiting for reply to {_redact(cmd)}") from err
            finally:
                self._pending_prefix = None
                self._pending_future = None
                await asyncio.sleep(INTER_COMMAND_DELAY)
            return reply

    async def _command_ok(self, cmd: str) -> None:
        reply = await self.command(cmd)
        if reply.endswith("&fail"):
            raise PRT3CommandError(f"panel rejected {_redact(cmd)}")
        if not reply.endswith("&ok"):
            _LOGGER.debug("unexpected reply to %s: %s", _redact(cmd), _redact(reply))

    def _fail_pending(self, why: str) -> None:
        fut = self._pending_future
        if fut and not fut.done():
            fut.set_exception(PRT3ConnectionError(why))

    # -- parsing

    def _parse_area_status(self, area: int, reply: str) -> None:
        # RA001 D O O O O O  -> bytes 6..11
        a = self.state.areas.get(area)
        if not a or len(reply) < 11:
            return
        flags = reply[5:11]
        new_arm = flags[0] if flags[0] in ARM_STATES else a.arm
        if a.exit_assumed:
            if new_arm != "D":  # RA says armed: the exit delay we assumed is over
                a.exit_delay = a.exit_assumed = False
        elif new_arm != a.arm:
            a.exit_delay = a.entry_delay = False
        a.arm = new_arm
        a.zone_in_memory = flags[1] == "M"
        a.trouble = flags[2] == "T"
        a.not_ready = flags[3] == "N"
        a.in_programming = flags[4] == "P"
        a.in_alarm = flags[5] == "A"
        if a.in_alarm:
            a.exit_delay = a.entry_delay = a.exit_assumed = False
        elif (a.exit_delay or a.entry_delay) and time.monotonic() - a.delay_since > DELAY_MAX:
            # the panel never told us it ended; assume it has
            a.exit_delay = a.entry_delay = a.exit_assumed = False
        if a.arm == "D":
            a.entry_delay = False
            if not a.exit_assumed:  # while we assume an exit delay, "D" is what RA is expected to say
                a.exit_delay = False
        if len(reply) >= 12:
            a.strobe = reply[11] == "S"
        a.known = True

    def _parse_zone_status(self, zone: int, reply: str) -> None:
        # RZ001 C O O O O -> bytes 6..10
        z = self.state.zones.get(zone)
        if not z or len(reply) < 10:
            return
        s = reply[5]
        z.open = s == "O"
        z.tamper = s == "T"
        z.fire_trouble = s == "F"
        z.alarm = reply[6] == "A"
        z.fire_alarm = reply[7] == "F"
        z.supervision_lost = reply[8] == "S"
        z.low_battery = reply[9] == "L"
        z.known = True

    @staticmethod
    def _parse_label(reply: str) -> str:
        return reply[5:].strip()

    # -- polling

    async def _poll_loop(self) -> None:
        """Full sync at connect, then area refreshes on demand plus a periodic RA sweep."""
        try:
            await self._full_sync()
        except PRT3ConnectionError as err:
            _LOGGER.warning("initial sync failed: %s", err)
            return
        while True:
            self._area_refresh_event.clear()
            try:
                await asyncio.wait_for(self._area_refresh_event.wait(), timeout=self.poll_interval)
                # small delay so the panel has settled after the event
                await asyncio.sleep(0.3)
                areas = sorted(self._area_refresh)
                self._area_refresh.clear()
            except asyncio.TimeoutError:
                areas = sorted(self.state.areas)
            for area in areas:
                try:
                    await self.refresh_area(area)
                except PRT3ConnectionError as err:
                    _LOGGER.debug("area %s refresh failed: %s", area, err)
                    return

    async def _full_sync(self) -> None:
        for area in self.state.areas:
            if not self.state.areas[area].label:
                self.state.areas[area].label = self._parse_label(await self.command(f"AL{area:03d}"))
            await self.refresh_area(area)
        for zone in self.state.zones:
            if not self.state.zones[zone].label:
                self.state.zones[zone].label = self._parse_label(await self.command(f"ZL{zone:03d}"))
            await self.refresh_zone(zone)
        _LOGGER.info(
            "synced %d areas and %d zones from the panel", len(self.state.areas), len(self.state.zones)
        )
        self._notify()
