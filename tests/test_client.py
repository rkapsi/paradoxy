"""Client tests against the in-process fake panel (no Home Assistant needed)."""

import asyncio
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "paradoxy"))
sys.path.insert(0, str(ROOT / "tests"))

from client import PRT3Client, PRT3CommandError, _redact  # noqa: E402
from fake_panel import Panel  # noqa: E402


@pytest.fixture
async def panel(socket_enabled):
    p = Panel()
    server = await asyncio.start_server(p.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield p, port
    p.close()
    for w in list(p.clients):
        w.close()
    server.close()
    try:
        await asyncio.wait_for(server.wait_closed(), 2)
    except asyncio.TimeoutError:
        pass


async def wait_for(cond, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if cond():
            return True
        await asyncio.sleep(0.02)
    return False


@pytest.mark.asyncio
async def test_sync_and_events(panel):
    p, port = panel
    c = PRT3Client("127.0.0.1", port, areas=1, zones=4, user_code="1234", poll_interval=60)
    updates = []
    c.add_listener(lambda: updates.append(1))
    await c.start()
    assert await wait_for(lambda: all(z.known for z in c.state.zones.values()))
    assert c.state.areas[1].label == "Area 1"
    assert c.state.zones[3].label == "Zone 3"
    assert c.state.areas[1].ha_state == "disarmed"

    p.set_zone(3, True)
    assert await wait_for(lambda: c.state.zones[3].open)
    p.set_zone(3, False)
    assert await wait_for(lambda: not c.state.zones[3].open)

    await c.arm(1, "A")
    assert await wait_for(lambda: c.state.areas[1].ha_state == "armed_away")
    await c.disarm(1)
    assert await wait_for(lambda: c.state.areas[1].ha_state == "disarmed")

    c.user_code = "0000"
    with pytest.raises(PRT3CommandError):
        await c.arm(1, "A")

    await c.stop()
    assert updates


@pytest.mark.asyncio
async def test_test_connection(panel):
    _, port = panel
    c = PRT3Client("127.0.0.1", port, areas=1, zones=1)
    reply = await c.test_connection()
    assert reply.startswith("RA001D")


@pytest.mark.asyncio
async def test_reconnect(panel):
    p, port = panel
    c = PRT3Client("127.0.0.1", port, areas=1, zones=2, poll_interval=60)
    await c.start()
    assert await wait_for(lambda: c.state.connected and c.state.zones[2].known)
    # drop every client from the server side
    for w in list(p.clients):
        w.close()
    assert await wait_for(lambda: not c.state.connected, timeout=3)
    assert await wait_for(lambda: c.state.connected, timeout=6)
    await c.stop()


@pytest.mark.asyncio
async def test_exit_delay_shows_arming_and_can_be_disarmed(panel):
    p, port = panel
    p.exit_delay = 1.0
    c = PRT3Client("127.0.0.1", port, areas=1, zones=2, user_code="1234", poll_interval=60)
    await c.start()
    assert await wait_for(lambda: all(z.known for z in c.state.zones.values()))
    area = c.state.areas[1]

    # the panel still answers "D" during the exit delay; we must show "arming" anyway
    await c.arm(1, "A")
    assert area.ha_state == "arming"
    await c.refresh_area(1)
    assert area.arm == "D"
    assert area.ha_state == "arming"

    # disarm before the delay runs out
    await c.disarm(1)
    assert area.ha_state == "disarmed"
    await asyncio.sleep(1.2)
    await c.refresh_area(1)
    assert area.ha_state == "disarmed"

    # let it run out this time
    await c.arm(1, "A")
    assert area.ha_state == "arming"
    assert await wait_for(lambda: area.ha_state == "armed_away")
    await c.disarm(1)
    assert await wait_for(lambda: area.ha_state == "disarmed")
    await c.stop()


@pytest.mark.asyncio
async def test_user_code_never_logged(panel, caplog):
    p, port = panel
    code = "1234"
    caplog.set_level(logging.DEBUG)
    c = PRT3Client("127.0.0.1", port, areas=1, zones=2, user_code=code, poll_interval=60)
    await c.start()
    assert await wait_for(lambda: all(z.known for z in c.state.zones.values()))

    await c.arm(1, "A")
    assert await wait_for(lambda: c.state.areas[1].ha_state == "armed_away")
    await c.disarm(1)
    assert await wait_for(lambda: c.state.areas[1].ha_state == "disarmed")

    # a rejected command must not leak the code through the exception either
    c.user_code = "9999"
    with pytest.raises(PRT3CommandError) as rejected:
        await c.disarm(1)
    await c.stop()

    assert "AA001A****" in caplog.text
    assert "AD001****" in caplog.text
    assert "AA001&ok" in caplog.text
    assert code not in caplog.text
    assert "9999" not in caplog.text
    assert "9999" not in str(rejected.value)


def test_redact():
    assert _redact("AA001A1234") == "AA001A****"
    assert _redact("AA001S123456") == "AA001S****"
    assert _redact("AD0011234") == "AD001****"
    assert _redact("AA001&ok") == "AA001&ok"
    assert _redact("AD001&fail") == "AD001&fail"
    assert _redact("AA001A") == "AA001A"
    assert _redact("RA001") == "RA001"
    assert _redact("G001N003A001") == "G001N003A001"
