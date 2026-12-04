"""The local frontend server's scripted AI stand-in (app/devserver.py): free, predictable."""

import json
from typing import Any

from app.agent.schemas import DANGER_SCREEN_ID
from app.devserver import stand_in


def _payload(complaint: str, answered: int, offered: list[str]) -> dict[str, Any]:
    answers = [{"question_id": DANGER_SCREEN_ID, "answer": "None of these"}]
    answers += [{"question_id": f"q{i}", "answer": "No"} for i in range(answered)]
    return {
        "complaint": complaint,
        "answers": answers,
        "candidate_questions": [{"id": q} for q in offered],
    }


def test_asks_the_first_offered_question_and_leans_on_complaint_words() -> None:
    reply = json.loads(stand_in("m", "next_step", _payload("My knee hurts", 0, ["os_01", "os_02"])))
    assert reply["question_id"] == "os_01"
    assert reply["stop"] is False
    probs: dict[str, float] = reply["target_probs"]
    assert max(probs, key=lambda code: probs[code]) == "ORTHO"
    assert abs(sum(probs.values()) - 1.0) < 1e-9


def test_stops_after_two_answers_not_counting_the_checklist() -> None:
    one = json.loads(stand_in("m", "next_step", _payload("Chest feels tight", 1, ["c_01"])))
    assert one["stop"] is False
    two = json.loads(stand_in("m", "next_step", _payload("Chest feels tight", 2, ["c_01"])))
    assert two["stop"] is True
    assert "chief_complaint" not in two  # T12: the AI writes no card text


def test_stops_when_nothing_is_offered() -> None:
    reply = json.loads(stand_in("m", "next_step", _payload("Feeling unwell", 0, [])))
    assert reply["stop"] is True
