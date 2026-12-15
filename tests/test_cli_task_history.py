"""A new CLI invocation must not keep working under a previous request's task ID."""

from contextlib import closing

import pytest

from freefall.cli import main
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.tasks import TaskStore
from test_voice_local import _fake_capture


def run_request(tmp_path, monkeypatch, request, script, *, score=1.0, exit_codes=(0,)):
    _fake_capture(monkeypatch)
    planner = FakeProvider(script=script)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: planner)
    monkeypatch.setattr("freefall.decide.get_decider", lambda *_: FakeDecider({"step_done": score}))
    config = tmp_path / "test.toml"
    config.write_text(
        f'data_dir = "{tmp_path.as_posix()}"\nruns_dir = "{tmp_path.as_posix()}/runs"\n', encoding="utf-8"
    )
    args = ["run", "--config", str(config), "--provider", "fake", "--decider", "fake", "--no-tap", "--text", request]
    assert main(args) in exit_codes
    return planner.calls[0]["messages"][1].content


@pytest.mark.parametrize("second", ["read the date", "read the time"])
def test_separate_cli_requests_keep_their_own_notes(tmp_path, monkeypatch, second):
    run_request(tmp_path, monkeypatch, "read the time", 'note "first label"\ntask add "later"\ndone "read it"\n')
    prompt = run_request(tmp_path, monkeypatch, second, 'note "second label"\ndone "read it"\n')
    assert "first label" not in prompt
    assert f"[active] {second}" in prompt
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        first, later, other = tasks.list()
        assert (first.status, later.status, other.status) == ("done", "queued", "done")
        assert tasks.notes(first.id) == ["first label"]
        assert tasks.notes(other.id) == ["second label"]


def test_unverified_request_is_not_completed_by_the_next_run(tmp_path, monkeypatch):
    run_request(tmp_path, monkeypatch, "find the first label", 'note "unfinished"\ndone "found it"\n', score=0.0)
    prompt = run_request(tmp_path, monkeypatch, "read the date", 'done "read it"\n')
    assert "[active] read the date" in prompt
    assert "unfinished" not in prompt
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert [(t.title, t.status) for t in tasks.list()] == [
            ("find the first label", "queued"),
            ("read the date", "done"),
        ]


def test_finishing_the_request_does_not_finish_a_different_active_task(tmp_path, monkeypatch):
    run_request(tmp_path, monkeypatch, "read the time", 'task add "later"\ntask activate 2\ndone "read it"\n')
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert [(t.title, t.status) for t in tasks.list()] == [("read the time", "done"), ("later", "active")]


def test_explicit_task_completion_is_recorded_only_once(tmp_path, monkeypatch):
    run_request(tmp_path, monkeypatch, "read the time", 'task done 1\ndone "read it"\n')
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert tasks.db.execute("SELECT task_id FROM history WHERE kind='task_done'").fetchall() == [(1,)]


@pytest.mark.parametrize(("last", "score"), [('done "checked"\n', 0.1), ('say "Which label?"\n', 0.9)])
def test_a_queue_command_cannot_complete_its_own_unfinished_request(tmp_path, monkeypatch, last, score):
    run_request(tmp_path, monkeypatch, "read the date", 'done "read it"\n')
    script = 'task done 2\nnote "label pending"\n' + last
    run_request(tmp_path, monkeypatch, "read the label", script, score=score)
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert tasks.get(2).status == "active"
        assert tasks.notes(2) == ["label pending"]
        assert tasks.db.execute("SELECT task_id FROM history WHERE kind='task_done'").fetchall() == [(1,)]


def test_a_queue_command_can_still_finish_another_item(tmp_path, monkeypatch):
    script = 'task add "later"\ntask done 2\ndone "not yet"\n'
    run_request(tmp_path, monkeypatch, "read the label", script, score=0.1)
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert [(t.title, t.status) for t in tasks.list()] == [("read the label", "active"), ("later", "done")]


def test_stop_during_verification_leaves_the_request_unfinished(tmp_path, monkeypatch):
    from freefall.safety import KillSwitch

    stop = KillSwitch()
    monkeypatch.setattr("freefall.safety.KillSwitch", lambda: stop)
    decide = FakeDecider.decide

    async def stop_before_verdict(self, questions, **kwargs):
        if questions[0].name == "step_done":
            stop.on_escape(0.0)
            stop.on_escape(0.1)
        return await decide(self, questions, **kwargs)

    monkeypatch.setattr(FakeDecider, "decide", stop_before_verdict)
    # A late verdict may already have won the CLI exit-code race. The user
    # stopped before the result was recorded, so it must not close the item.
    run_request(tmp_path, monkeypatch, "read the label", 'done "read it"\n', exit_codes=(0, 1))
    assert stop.stopped
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert tasks.get(1).status == "active"
        assert not tasks.db.execute("SELECT 1 FROM history WHERE kind='task_done'").fetchall()
