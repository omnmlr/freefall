"""The one-shot CLI must distinguish an exhausted live task from a completed one."""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.act.interrupt import UserInputMonitor
from freefall.act.quartz import DryRunBackend
from freefall.cli import _run_async
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.telemetry import read_run
from test_voice_local import _fake_capture


@pytest.mark.parametrize(
    ("live", "script", "score", "status", "code"),
    [
        (True, 'note "still looking"\n', 0.9, "max_turns", 1),
        (False, 'note "still looking"\n', 0.9, "max_turns", 0),
        (True, 'done "read the label"\n', 0.9, "done", 0),
        (True, 'say "Which label?"\n', 0.9, "asked", 0),
        (True, 'done "read the label"\n', 0.1, "unverified", 1),
        (False, 'done "read the label"\n', 0.1, "unverified", 0),
    ],
)
def test_run_exit_code_matches_what_finished(live, script, score, status, code, tmp_path, monkeypatch, capsys):
    # Real planner against a synthetic frame. No OS hooks, model, or input.
    _fake_capture(monkeypatch)
    recorder = DryRunBackend()
    monkeypatch.setattr("freefall.act.backend.make_input_backend", lambda *_: recorder)
    monkeypatch.setattr(UserInputMonitor, "start", lambda monitor: monitor)
    monkeypatch.setattr(UserInputMonitor, "stop", lambda monitor: None)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: FakeProvider(script=script))
    monkeypatch.setattr("freefall.decide.get_decider", lambda *_: FakeDecider({"step_done": score}))
    args = SimpleNamespace(
        live=live,
        text="read the label",
        voice=False,
        voice_file=None,
        capture_backend="test",
        quiet=True,
        no_confirm=False,
        no_tap=False,
    )
    runs = tmp_path / "runs"
    cfg = Config(
        provider="fake", decider="fake", data_dir=str(tmp_path), runs_dir=str(runs), max_turns=1, dry_run=not live
    )
    exit_code = asyncio.run(_run_async(args, cfg))
    assert not recorder.posted
    (log,) = runs.glob("*.jsonl")
    assert [row["status"] for row in read_run(log) if row["type"] == "run_done"] == [status]
    assert f"result: {status} after 1 turn" in capsys.readouterr().out
    assert exit_code == code
