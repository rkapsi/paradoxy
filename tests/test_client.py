"""Client tests against the in-process fake panel (no Home Assistant needed)."""

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "paradox_prt3"))
sys.path.insert(0, str(ROOT / "tests"))

from client import PRT3Client, PRT3CommandError  # noqa: E402
from fake_panel import Panel  # noqa: E402


@pytest.fixture
async def panel(socket_enabled):
    p = Panel()
    server = await asyncio.start_server(p.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield p, port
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
