"""A rejected completion is still a turn for the planner's repeated-step guard."""

import asyncio

from freefall.decide.fake import FakeDecider
from test_brain import _clicks, _live, _screen_moves_after_each_action

ATTEMPT = 'click 746 519\ndone "panel opened"\n'


def test_rejected_done_does_not_keep_replaying_the_same_action():
    brain, provider, backend, _ = _live(ATTEMPT)
    result = asyncio.run(brain.run("open the panel"))
    assert result.status == "stuck" and result.turns == 3
    assert result.verified_p == 0.1 and _clicks(backend) == 2
    assert "unverified" in result.error and not result.summary
    assert len(provider.calls) == 3
    prompt = provider.calls[2]["messages"][1].content
    assert "exactly the same actions" in prompt and "not done yet" in prompt


def test_a_rejected_done_and_a_normal_turn_share_the_repeat_count():
    script = [ATTEMPT, "click 746 519\n", ATTEMPT]
    brain, provider, backend, _ = _live(script)
    result = asyncio.run(brain.run("open the panel"))
    assert result.status == "stuck" and result.turns == 3
    assert _clicks(backend) == 2 and len(provider.calls) == 3


def test_progressing_pages_are_not_stuck_just_because_verification_failed():
    brain, provider, backend, _ = _live(ATTEMPT, max_turns=4)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("advance to the last panel"))
    assert result.status == "unverified" and _clicks(backend) == 4
    assert not any("exactly the same actions" in c["messages"][1].content for c in provider.calls)


def test_a_new_action_after_the_warning_can_still_finish():
    class PanelDecider(FakeDecider):
        verdicts = iter([0.1, 0.1, 0.9])

        async def decide(self, questions, **kwargs):
            if questions[0].name == "step_done":
                self.answers["step_done"] = next(self.verdicts)
            return await super().decide(questions, **kwargs)

    scripts = [ATTEMPT, ATTEMPT, 'click 100 200\ndone "second panel opened"\n']
    brain, provider, backend, _ = _live(scripts, decider=PanelDecider(), early_done_threshold=None)
    result = asyncio.run(brain.run("open the panel"))
    assert "exactly the same actions" in provider.calls[2]["messages"][1].content
    assert result.status == "done" and result.verified_p == 0.9
    assert result.turns == 3 and _clicks(backend) == 3


def test_a_blocked_retry_without_a_final_done_does_not_echo_typed_text():
    # A client can stop a turn at the skipped action, before its done line.
    line = 'type "fixture sample"\n'
    attempt = line + 'done "entered"\n'
    brain, _, backend, _ = _live([attempt, attempt, line])
    result = asyncio.run(brain.run("fill the demo field"))
    assert result.status == "stuck" and result.turns == 3
    assert "unverified" in result.error and "fixture sample" not in result.error
    assert sum(e.kind == "unicode" for e in backend.posted) == 2
