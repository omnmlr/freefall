"""A client that finishes or dismisses a running task should see one final state."""

import asyncio
import json

import pytest

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from test_server import frame


@pytest.mark.parametrize(("event", "state"), [("task.finish", "done"), ("task.dismiss", "stopped")])
def test_manual_end_publishes_and_records_one_outcome(event, state, monkeypatch):
    planner = FakeProvider(script='note "read the label"\ndone "checked"\n')
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        pending = asyncio.Event()
        updates = []

        class Client:
            async def send(self, raw):
                message = json.loads(raw)
                if message["type"] == "task.updated":
                    updates.append(message["data"]["state"])
                if message["type"] == "computer.commands":
                    pending.set()  # a dry-run client, still waiting to acknowledge

        session = Session(Config(provider="fake", decider="fake"), Client())
        try:
            session.media(frame())
            await session.start("read the label", user=True)
            await asyncio.wait_for(pending.wait(), 3)
            assert session.current == 1 and session.pending
            updates.clear()
            await session.receive(json.dumps({"type": event, "data": {"task_id": 1}}))

            assert session.job.done() and not session.pending
            assert session.current is None and session.status == "Paused"
            assert session.fresh_after is not None
            assert updates == [state]
            assert (await session.call("task_status", id=1))["state"] == state
            rows = session.tasks.db.execute("SELECT task_id FROM history WHERE kind='task_done'")
            assert rows.fetchall() == [(1,)]
        finally:
            await session.close()

    asyncio.run(run())


@pytest.mark.parametrize(("event", "state"), [("task.finish", "done"), ("task.dismiss", "stopped")])
def test_ending_a_different_task_preserves_the_running_request(event, state):
    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        try:
            await session.start("read the label", user=True)
            other = session.tasks.add("read the date")
            await session.receive(json.dumps({"type": event, "data": {"task_id": other.id}}))
            assert session.current == 1 and not session.job.done()
            assert session.tasks.active().id == 1
            assert (await session.call("task_status", id=other.id))["state"] == state
        finally:
            await session.close()

    asyncio.run(run())
