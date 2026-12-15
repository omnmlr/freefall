"""A text-only heuristic cannot say what a screenshot shows."""

import asyncio

import pytest

from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider
from test_brain import make
from test_live import local_session


@pytest.mark.parametrize(
    ("dry_run", "verify", "status"),
    [(False, True, "unverified"), (True, True, "done"), (False, False, "done")],
)
def test_local_verification_has_no_verdict_and_does_not_repeat_the_request(dry_run, verify, status):
    brain, planner, backend, _ = make(
        'done "label is visible"\n', decider=LocalDecider(), dry_run=dry_run, verify_done=verify
    )
    result = asyncio.run(brain.run("check the label"))
    assert result.status == status
    assert result.verified_p is None
    assert result.summary == "label is visible"
    assert len(planner.calls) == 1 and not backend.posted
    if status == "unverified":
        assert "no verdict" in result.error


def test_an_actual_probability_at_the_threshold_still_counts():
    brain, *_ = make('done "label is visible"\n', decider=FakeDecider({"step_done": 0.5}), dry_run=False)
    result = asyncio.run(brain.run("check the label"))
    assert result.status == "done" and result.verified_p == 0.5


def test_live_check_does_not_answer_yes_to_opposite_questions_with_the_local_decider():
    async def run():
        session, _ = local_session()
        try:
            await session.live_start()
            for colour in ("black", "white"):
                result = await session.live.tool_check(f"Is the entire image {colour}?")
                assert result["ok"] is False and "answer" not in result

            session.live.decider = FakeDecider({"check": 0.5})
            result = await session.live.tool_check("Is the entire image black?")
            assert result == {"ok": True, "answer": "yes", "probability": 0.5}
        finally:
            await session.close()

    asyncio.run(run())
