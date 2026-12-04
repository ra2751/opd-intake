"""LLM-as-judge for question relevance and summary faithfulness (T9).

The judge model differs from the model under test (Claude Haiku 5.5 is tested; GPT-6 Luna
judges). Every judge call goes through the gateway (CLAUDE.md §2 rule 5), with its own budget
and no session metrics, so judge spend is not counted as patient-session cost.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.agent.guardrails import parse_json_object
from app.agent.schemas import response_format
from app.evals.metrics import SessionRecord, ai_questions
from app.llm.gateway import Gateway, SessionBudget
from app.llm.prompts import load_prompt

JUDGE_MODEL: Final[str] = "openai/gpt-6-luna"
RELEVANCE_PROMPT = load_prompt("judge_relevance", 2)
FAITHFULNESS_PROMPT = load_prompt("judge_faithfulness", 5)
JUDGE_MAX_TOKENS: Final[int] = 800
# The judge model is pinned (no fallback), so a timeout or a bad reply is retried here.
JUDGE_TRIES: Final[int] = 3
JUDGE_BACKOFF_S: Final[float] = 2.0
log = logging.getLogger(__name__)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuestionScore(_Strict):
    index: int = Field(ge=0)
    score: int = Field(ge=1, le=5)
    reason: str


class RelevanceReply(_Strict):
    scores: list[QuestionScore]


class FaithfulnessReply(_Strict):
    faithful: bool
    unsupported: list[str]
    reason: str


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    for definition in [schema, *schema.get("$defs", {}).values()]:
        definition["additionalProperties"] = False
        for prop in definition.get("properties", {}).values():
            prop.pop("minimum", None)
            prop.pop("maximum", None)
    return schema


RELEVANCE_FORMAT = response_format("relevance", _schema(RelevanceReply))
FAITHFULNESS_FORMAT = response_format("faithfulness", _schema(FaithfulnessReply))


def relevance_payload(record: SessionRecord) -> dict[str, Any]:
    return {
        "patient": {"age": record.age, "sex": record.sex},
        "body_area": record.body_area,
        "complaint": record.complaint,
        "questions": [
            {"index": i, "question": a.text, "answer": a.answer}
            for i, a in enumerate(ai_questions(record))
        ],
    }


def faithfulness_payload(record: SessionRecord) -> dict[str, Any]:
    card = record.doctor_card or {}
    return {
        "complaint": record.complaint,
        "questions": [{"question": a.text, "answer": a.answer} for a in record.asked],
        "summary": record.patient_summary,
        "doctor_card": {
            "chief_complaint": card.get("chief_complaint", ""),
            "duration": card.get("duration", ""),
        },
    }


def _check_relevance(count: int) -> Callable[[str], RelevanceReply]:
    def check(raw: str) -> RelevanceReply:
        reply = RelevanceReply.model_validate(parse_json_object(raw))
        if sorted(s.index for s in reply.scores) != list(range(count)):
            raise ValueError("one score per question is required")
        return reply

    return check


def _check_faithfulness(raw: str) -> FaithfulnessReply:
    reply = FaithfulnessReply.model_validate(parse_json_object(raw))
    if reply.faithful and reply.unsupported:
        raise ValueError("faithful replies list no unsupported statements")
    return reply


@dataclass
class Judge:
    gateway: Gateway
    model: str = JUDGE_MODEL
    cost_inr: float = 0.0
    calls: int = 0

    def _budget(self) -> SessionBudget:
        return SessionBudget(uuid4(), max_calls=4, token_budget=40_000)

    async def _complete(self, prompt: Any, payload: dict[str, Any], **kwargs: Any) -> Any:
        """One judge call, tried up to JUDGE_TRIES times with a growing pause between tries."""
        for attempt in range(1, JUDGE_TRIES + 1):
            try:
                return await self.gateway.complete(
                    self._budget(),
                    prompt,
                    json.dumps(payload, ensure_ascii=False),
                    max_tokens=JUDGE_MAX_TOKENS,
                    models=[self.model],
                    **kwargs,
                )
            except Exception as exc:
                if attempt == JUDGE_TRIES:
                    raise
                log.warning("judge: try %d failed (%s), retrying", attempt, type(exc).__name__)
                await asyncio.sleep(JUDGE_BACKOFF_S * attempt)
        raise AssertionError("unreachable")

    async def relevance(self, record: SessionRecord) -> list[dict[str, Any]]:
        questions = ai_questions(record)
        if not questions:
            return []
        result = await self._complete(
            RELEVANCE_PROMPT,
            relevance_payload(record),
            response_format=RELEVANCE_FORMAT,
            validate=_check_relevance(len(questions)),
        )
        self._count(result.cost_inr, len(result.attempts))
        reply = result.parsed
        assert isinstance(reply, RelevanceReply)
        return [
            {"index": s.index, "question_id": questions[s.index].question_id, "score": s.score,
             "reason": s.reason}
            for s in sorted(reply.scores, key=lambda s: s.index)
        ]  # fmt: skip

    async def faithfulness(self, record: SessionRecord) -> dict[str, Any] | None:
        if not record.ai_summary or record.patient_summary is None:
            return None
        result = await self._complete(
            FAITHFULNESS_PROMPT,
            faithfulness_payload(record),
            response_format=FAITHFULNESS_FORMAT,
            validate=_check_faithfulness,
        )
        self._count(result.cost_inr, len(result.attempts))
        reply = result.parsed
        assert isinstance(reply, FaithfulnessReply)
        return reply.model_dump()

    def _count(self, cost_inr: float, attempts: int) -> None:
        self.cost_inr += cost_inr
        self.calls += attempts
