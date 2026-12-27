"""A fake PRT3/BUS2SER behind a TCP serial server, for testing without hardware.

Run:  python fake_panel.py [port]
Then point the integration (or tests) at 127.0.0.1:<port>.
It answers RA/RZ/ZL/AL/AA/AD/AQ and emits zone events when poked via stdin:
  o 3   -> zone 3 open      c 3 -> zone 3 closed
"""

import asyncio
import sys

ZONES = 8
AREAS = 1
CODE = "1234"


class Panel:
    def __init__(self) -> None:
        self.zone_open = {z: False for z in range(1, ZONES + 1)}
        self.arm = {a: "D" for a in range(1, AREAS + 1)}
        self.alarm = {a: False for a in range(1, AREAS + 1)}
        self.clients: list[asyncio.StreamWriter] = []
        self.exit_delay = 0.0  # seconds; 0 arms at once
        self._arming: dict[int, asyncio.TimerHandle] = {}
        self._timers: list[asyncio.TimerHandle] = []

    def reply(self, cmd: str) -> str | None:
        k, n = cmd[:2], cmd[2:5]
        try:
            num = int(n)
        except ValueError:
            return None
        if k == "RA":
            if num not in self.arm:
                return cmd[:5] + "&fail"
            return f"{cmd[:5]}{self.arm[num]}OOOO{'A' if self.alarm[num] else 'O'}O"
        if k == "RZ":
            if num not in self.zone_open:
                return cmd[:5] + "&fail"
            return f"{cmd[:5]}{'O' if self.zone_open[num] else 'C'}OOOO"
        if k == "ZL":
            return f"{cmd[:5]}{f'Zone {num}':<16}"
        if k == "AL":
            return f"{cmd[:5]}{f'Area {num}':<16}"
        if k == "AA":
            mode, code = cmd[5], cmd[6:]
            if code != CODE or num not in self.arm:
                return cmd[:5] + "&fail"
            if self.exit_delay:  # like the real panel: RA keeps saying "D" until the delay ends
                self._cancel_arming(num)
                self._arming[num] = asyncio.get_running_loop().call_later(
                    self.exit_delay, self._armed, num, mode
                )
                return cmd[:5] + "&ok"
            self.arm[num] = mode
            self._later(0.2, self.broadcast, f"G010N001A{num:03d}")
            return cmd[:5] + "&ok"
        if k == "AQ":
            self.arm[num] = cmd[5]
            return cmd[:5] + "&ok"
        if k == "AD":
            if cmd[5:] != CODE or num not in self.arm:
                return cmd[:5] + "&fail"
            self._cancel_arming(num)
            self.arm[num] = "D"
            self.alarm[num] = False
            self._later(0.2, self.broadcast, f"G014N001A{num:03d}")
            return cmd[:5] + "&ok"
        if k in ("VO", "VC", "UK"):
            return cmd[:5] + "&ok"
        return None

    def _later(self, delay: float, fn, *args) -> None:
        self._timers.append(asyncio.get_running_loop().call_later(delay, fn, *args))

    def close(self) -> None:
        """Cancel events that have not been sent yet."""
        for timer in [*self._timers, *self._arming.values()]:
            timer.cancel()
        self._timers.clear()
        self._arming.clear()

    def _cancel_arming(self, num: int) -> None:
        timer = self._arming.pop(num, None)
        if timer:
            timer.cancel()

    def _armed(self, num: int, mode: str) -> None:
        self._arming.pop(num, None)
        self.arm[num] = mode
        self.broadcast(f"G010N001A{num:03d}")

    def broadcast(self, line: str) -> None:
        for w in list(self.clients):
            try:
                w.write(line.encode() + b"\r")
            except Exception:  # noqa: BLE001
                self.clients.remove(w)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.clients.append(writer)
        buf = b""
        try:
            while True:
                data = await reader.read(256)
                if not data:
                    break
                buf += data
                while b"\r" in buf:
                    raw, buf = buf.split(b"\r", 1)
                    cmd = raw.decode().strip()
                    if not cmd:
                        continue
                    rep = self.reply(cmd)
                    if rep is not None:
                        writer.write(rep.encode() + b"\r")
                        await writer.drain()
        finally:
            if writer in self.clients:
                self.clients.remove(writer)
            writer.close()

    def set_zone(self, z: int, is_open: bool) -> None:
        self.zone_open[z] = is_open
        self.broadcast(f"G{'001' if is_open else '000'}N{z:03d}A001")


async def main(port: int) -> None:
    panel = Panel()
    server = await asyncio.start_server(panel.handle, "127.0.0.1", port)
    print(f"fake panel on 127.0.0.1:{port}", flush=True)
    loop = asyncio.get_running_loop()

    async def stdin_loop() -> None:
        reader = asyncio.StreamReader()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        while True:
            line = await reader.readline()
            if not line:
                return
            parts = line.decode().split()
            if len(parts) == 2 and parts[0] in ("o", "c"):
                panel.set_zone(int(parts[1]), parts[0] == "o")

    asyncio.create_task(stdin_loop())
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 4196))
