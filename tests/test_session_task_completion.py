"""A planner's queue commands must not finish its own run ahead of verification."""

import asyncio
import json

import pytest

from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from test_server import frame


@pytest.mark.parametrize(("score", "final"), [(1.0, "done"), (0.0, "stopped")])
def test_task_done_cannot_publish_success_while_the_request_is_running(monkeypatch, score, final):
    planner = FakeProvider(script=['task done 1\nnote "found a label"\n', 'done "checked the label"\n'])
    decider = FakeDecider({"step_done": score})
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)

    async def run():
        updates, polled = [], []

        class Client:
            async def send(self, raw):
                event = json.loads(raw)
                data = event["data"]
                if event["type"] == "task.updated":
                    updates.append(data["state"])
                if event["type"] == "computer.commands":
                    cmd = data["cmds"][0]
                    polled.append((await session.call("task_status", id=1))["state"])
                    session.resolve(cmd["cmd_id"], {"ok": True})

        session = Session(Config(provider="fake", decider="fake"), Client())
        try:
            session.media(frame())
            await session.receive(json.dumps({"type": "input.text.append", "data": {"text": "check the label"}}))
            await asyncio.wait_for(session.job, 3)
            assert [state for state in updates if state != "active"] == [final]
            assert polled == ["active", "active"]  # note, then done; the skipped task line never reaches the client
            assert 'Use done "summary"' in planner.calls[1]["messages"][1].content
            assert session.tasks.notes(1) == ["found a label", "checked the label"]
            assert any("step_done" in call["questions"] for call in decider.calls)
        finally:
            await session.close()

    asyncio.run(run())


def test_planner_can_still_finish_a_different_queued_task(monkeypatch):
    planner = FakeProvider(script='task add "check another label"\ntask done 2\ndone "checked"\n')
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        try:
            session.media(frame())
            await session.start("check the label")
            await asyncio.wait_for(session.job, 3)
            assert [(t["title"], t["state"]) for t in await session.call("tasks")] == [
                ("check the label", "done"),
                ("check another label", "done"),
            ]
        finally:
            await session.close()

    asyncio.run(run())


def test_running_request_keeps_its_notes_until_the_client_switches_tasks(monkeypatch):
    planner = FakeProvider(
        script=[
            'task add "read the date"\ntask activate 2\nnote "clock"\n',
            'done "checked the time"\n',
            'done "checked the date"\n',
        ]
    )
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        try:
            session.media(frame())
            await session.start("read the time", user=True)
            await asyncio.wait_for(session.job, 3)
            first, other = await session.call("tasks")
            assert other["state"] == "queued"  # no job was ever started for it
            assert other["notes"] == []
            assert first["notes"] == ["clock", "checked the time"]
            context = planner.calls[1]["messages"][1].content
            assert "#1 [active] read the time" in context
            assert "#2 [queued] read the date" in context
            assert "task activate ID cannot switch" in context

            # An explicit client switch really starts the next job, preserving its origin.
            await session.receive(json.dumps({"type": "task.activate", "data": {"task_id": 2}}))
            await asyncio.wait_for(session.job, 3)
            other = await session.call("task_status", id=2)
            assert other["state"] == "done"
            assert other["origin"] == "model"
            assert other["notes"] == ["checked the date"]
        finally:
            await session.close()

    asyncio.run(run())


def test_an_idle_command_batch_can_manage_the_active_list_item():
    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        try:
            session.media(frame())
            await session.brain().raw(['task add "first"', 'task add "second"', "task activate 2"])
            assert session.tasks.active().id == 2
        finally:
            await session.close()

    asyncio.run(run())
