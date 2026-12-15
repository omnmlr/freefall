"""Local MCP must distinguish a quiet screen from an old capture."""

import asyncio

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.capture.capturer import Capturer
from freefall.capture.gate import ChangeGate
from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import Session
from freefall.types import DisplayGeometry, Frame


class Clock:
    t = 0.0

    def now(self):
        return self.t


class Screen:
    name = "synthetic"
    available = True
    color = "white"
    size = (64, 40)

    def grab(self, display, max_edge):
        if not self.available:
            raise RuntimeError("display unavailable")
        return Image.new("RGB", self.size, self.color)


def local_session(monkeypatch, *, fps=4.0):
    session = Session(Config(provider="fake", decider="fake", fps=fps))
    session.clock = Clock()
    session.capture = Capturer(
        Screen(),
        DisplayGeometry(1, 0, 0, 64, 40, 1),
        session.clock,
        session.ring,
        fps=fps,
        gate=ChangeGate(heartbeat_s=10),
    )
    wait_for = session.ring.wait_for

    async def check_now(predicate, timeout):
        # Exercise query matching and return without a real five-second wait.
        assert 0 < timeout <= 5
        return await wait_for(predicate, timeout=0)

    monkeypatch.setattr(session.ring, "wait_for", check_now)
    return session


def test_local_mcp_reports_unavailable_capture_and_recovers_same_jpeg(monkeypatch):
    async def run():
        session = local_session(monkeypatch)
        capture = session.capture
        first = capture.capture_once()
        async with create_connected_server_and_client_session(build(session)) as client:

            async def observe():
                return await client.call_tool("freefall_observe", {})

            initial = await observe()
            assert not initial.isError and initial.content[1].data == first.b64()

            # A valid matching grab renews the observation even without a JPEG.
            session.clock.t = 1.9
            assert capture.capture_once() is None
            session.clock.t = 3
            quiet = await observe()
            assert not quiet.isError and quiet.content[1].data == first.b64()

            capture.backend.available = False
            session.clock.t = 3.1
            with pytest.raises(RuntimeError, match="display unavailable"):
                capture.capture_once()
            offline = await observe()
            assert offline.isError and "no fresh screen frame" in offline.content[0].text
            assert len(offline.content) == 1

            capture.backend.available = True
            session.clock.t = 7
            assert capture.capture_once() is None
            recovered = await observe()
            assert not recovered.isError and recovered.content[1].data == first.b64()

            capture.stop()
            assert capture.capture_once() is None
            assert (await observe()).isError

    asyncio.run(run())


def test_local_mcp_requires_new_record_for_changed_geometry_and_failed_encode(monkeypatch):
    async def run():
        session = local_session(monkeypatch, fps=0.5)
        capture = session.capture
        try:
            first = capture.capture_once()
            assert (await session.call("observe"))["seq"] == first.seq
            session.clock.t = 4
            # Slow capture has a longer freshness window.
            assert (await session.call("observe"))["seq"] == first.seq
            session.clock.t = 7
            with pytest.raises(ValueError, match="no fresh screen frame"):
                await session.call("observe")

            capture.display.x = 80
            assert capture.capture_once() is None  # same pixels, different scope
            with pytest.raises(ValueError, match="no fresh screen frame"):
                await session.call("observe")

            session.clock.t = 10
            heartbeat = capture.capture_once()
            assert not heartbeat.changed and heartbeat.display.x == 80
            assert first.display.x == 0  # the old frame keeps its own geometry
            assert (await session.call("observe"))["seq"] == heartbeat.seq

            capture.backend.color = "black"
            session.clock.t = 11

            def broken_encode(*args):
                raise OSError("synthetic encoding failure")

            with monkeypatch.context() as failure:
                failure.setattr("freefall.capture.capturer.encode_jpeg", broken_encode)
                with pytest.raises(OSError, match="encoding failure"):
                    capture.capture_once()
            with pytest.raises(ValueError, match="no fresh screen frame"):
                await session.call("observe")

            session.clock.t = 12
            # Even if the gate kept the failed encode as its reference,
            # matching those pixels cannot certify the older white JPEG.
            recovered = capture.capture_once()
            if recovered is None:
                with pytest.raises(ValueError, match="no fresh screen frame"):
                    await session.call("observe")
                session.clock.t = 21
                recovered = capture.capture_once()
            assert recovered.jpeg != heartbeat.jpeg
            assert (await session.call("observe"))["seq"] == recovered.seq

            # A uniform scene can have an identical gate thumbnail after
            # resizing, but the old frame does not have the new pixel geometry.
            capture.backend.size = (32, 20)
            session.clock.t += 1
            assert capture.capture_once() is None
            with pytest.raises(ValueError, match="no fresh screen frame"):
                await session.call("observe")
            session.clock.t += 10
            resized = capture.capture_once()
            assert (resized.width, resized.height) == (32, 20)
            assert (await session.call("observe"))["seq"] == resized.seq
        finally:
            await session.close()

    asyncio.run(run())


def test_stop_during_a_pending_grab_does_not_publish_an_observation(monkeypatch):
    async def run():
        session = local_session(monkeypatch)
        capture = session.capture
        try:
            first = capture.capture_once()

            def grab_then_stop(*args):
                capture.stop()
                return Image.new("RGB", (64, 40), "black")

            monkeypatch.setattr(capture.backend, "grab", grab_then_stop)
            assert capture.capture_once() is None
            assert session.ring.newest() is first
            assert await capture.fresh_frame() is None
        finally:
            await session.close()

    asyncio.run(run())


def test_attached_observe_keeps_the_existing_latest_frame_behavior():
    async def run():
        session = Session(Config(), ws=object())
        try:
            session.clock = Clock()
            session.clock.t = 100
            old = session.ring.push(Frame(b"old", 64, 40, 0))
            latest = session.ring.push(Frame(b"latest", 64, 40, 1))
            output = await session.call("observe")
            assert output["jpeg"] != old.b64()
            assert output["jpeg"] == latest.b64() and output["seq"] == latest.seq
        finally:
            await session.close()

    asyncio.run(run())
