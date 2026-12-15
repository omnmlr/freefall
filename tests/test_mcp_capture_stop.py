"""MCP Stop owns the pending turn and its label, even before the first frame."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.capture.gate import encode_jpeg
from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import Session
from freefall.types import DisplayGeometry, Frame


def local_session():
    session = Session(Config(provider="fake", decider="fake"))
    session.capture = SimpleNamespace(stop=Mock())  # no screen or OS input
    return session


def test_local_mcp_stop_cancels_act_waiting_for_first_frame(monkeypatch):
    async def run():
        session = local_session()
        waiting = asyncio.Event()
        wait_first = session.ring.wait_first

        async def wait():
            waiting.set()
            return await wait_first()

        monkeypatch.setattr(session.ring, "wait_first", wait)
        args = {"lines": ["move 2 3"]}
        async with create_connected_server_and_client_session(build(session)) as client:
            pending = asyncio.create_task(client.call_tool("freefall_act", args))
            await asyncio.wait_for(waiting.wait(), timeout=2)
            assert not (await client.call_tool("freefall_stop", {})).isError

            # The first frame is fresh enough to serve a *new* request only.
            display = DisplayGeometry(1, 0, 0, 64, 40, 1)
            jpeg = encode_jpeg(Image.new("RGB", (64, 40)))
            session.ring.push(Frame(jpeg, 64, 40, session.fresh_after + 0.01, display=display))
            result = await asyncio.wait_for(pending, timeout=2)
            assert result.isError and "interrupted" in result.content[0].text
            assert session.serial == 0 and session.status == "Paused"

            retry = await client.call_tool("freefall_act", args)
            assert not retry.isError and "simulated" in retry.content[0].text
            assert session.serial == 1

    asyncio.run(run())


def test_stop_while_waiting_for_client_reply_goes_straight_to_paused():
    async def run():
        session = Session(Config(provider="fake", decider="fake"), ws=object())
        session.ring.push(Frame(b"", 64, 40, 0))
        sent = asyncio.Event()
        labels = []

        async def emit(kind, **data):
            if kind == "computer.commands":
                sent.set()
            elif kind == "computer.label.updated":
                labels.append(data["label"])

        session.emit = emit
        try:
            pending = asyncio.create_task(session.call("act", lines=["move 2 3"]))
            await asyncio.wait_for(sent.wait(), timeout=2)
            await session.call("stop")
            with pytest.raises(ValueError, match="interrupted"):
                await asyncio.wait_for(pending, timeout=2)
            assert labels == ["Working", "Paused"]
            assert not session.pending
        finally:
            await session.close()

    asyncio.run(run())


def test_local_capture_timeout_releases_turn_and_preserves_pause(monkeypatch):
    async def run():
        session = local_session()
        try:
            await session.call("stop")
            monkeypatch.setattr(session.ring, "wait_first", AsyncMock(return_value=None))
            with pytest.raises(ValueError, match="no screen frame"):
                await session.call("act", lines=["move 2 3"])
            assert not session.turn_busy() and session.status == "Paused"
            with pytest.raises(ValueError, match="no screen frame"):
                await session.call("decide", questions=[])
        finally:
            await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("stop_again", [False, True])
def test_stale_frame_does_not_clear_pause_on_timeout_or_another_stop(monkeypatch, stop_again):
    async def run():
        session = local_session()
        try:
            session.ring.push(Frame(b"", 64, 40, 0))
            await session.call("stop")
            session.emit = AsyncMock()
            waiting = asyncio.Event()
            wait_for = session.ring.wait_for

            async def check(predicate, timeout):
                match = await wait_for(predicate, timeout=0)
                if match is None:
                    waiting.set()
                    if stop_again:
                        await asyncio.Future()  # Stop cancels this wait
                return match

            monkeypatch.setattr(session.ring, "wait_for", check)
            pending = asyncio.create_task(session.call("act", lines=["move 2 3"]))
            await asyncio.wait_for(waiting.wait(), timeout=2)
            if stop_again:
                await session.call("stop")
            with pytest.raises(ValueError, match="interrupted" if stop_again else "waiting for a fresh frame"):
                await asyncio.wait_for(pending, timeout=2)
            assert session.status == "Paused" and session.serial == 0
            session.emit.assert_not_awaited()
        finally:
            await session.close()

    asyncio.run(run())
