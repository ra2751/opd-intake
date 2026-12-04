"""Learning-loop endpoints (T10b; doctor reasons T12).

- Doctor: "Right clinic?" thumbs up/down on the doctor card. A thumbs-down needs a one-tap
  reason; "Wrong clinic" also needs the correct clinic; an optional note is PII-redacted.
- Staff: mark a red-flag alert as a false alarm (feeds the queue; never loosens a rule).
- Reviewer (manager, doctor as clinician, admin): the learning queue and the review action.
- Manager: data for the Learning panel.
Every write is audited.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.learning import queue
from app.learning.queue import LearningError
from app.questions.bank import load_bank

router = APIRouter(tags=["learning"])
Doctor = Annotated[Actor, Depends(require_roles("doctor"))]
Staff = Annotated[Actor, Depends(require_roles("front_desk", "doctor", "manager"))]
Reviewer = Annotated[Actor, Depends(require_roles("manager", "doctor", "admin"))]
Manager = Annotated[Actor, Depends(require_roles("manager", "admin"))]
TARGETS = frozenset(load_bank().targets)


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def _http(exc: LearningError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thumbs_up: bool
    reason_code: (
        Literal[
            "wrong_clinic", "summary_wrong", "questions_not_useful", "should_be_urgent", "other"
        ]
        | None
    ) = None
    correct_target: str | None = None
    note: str | None = Field(default=None, max_length=300)

    @field_validator("correct_target")
    @classmethod
    def _known_target(cls, value: str | None) -> str | None:
        if value is not None and value not in TARGETS:
            raise ValueError(f"must be one of {sorted(TARGETS)}")
        return value


class FalseAlarm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=300)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correct_target: str
    note: str | None = Field(default=None, max_length=500)

    @field_validator("correct_target")
    @classmethod
    def _known_target(cls, value: str) -> str:
        if value not in TARGETS:
            raise ValueError(f"must be one of {sorted(TARGETS)}")
        return value


@router.post("/api/doctor/sessions/{session_id}/feedback", status_code=201)
async def doctor_feedback(
    request: Request, session_id: UUID, body: Feedback, actor: Doctor
) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            fid = await queue.record_doctor_feedback(
                conn, session_id, actor, body.thumbs_up, body.reason_code,
                body.correct_target, body.note,
            )  # fmt: skip
    except LearningError as exc:
        raise _http(exc) from exc
    return {"feedback_id": fid, "session_id": str(session_id), "thumbs_up": body.thumbs_up}


@router.post("/api/staff/red-flag-events/{event_id}/false-alarm")
async def false_alarm(
    request: Request, event_id: int, body: FalseAlarm, actor: Staff
) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            return await queue.mark_false_alarm(conn, event_id, actor, body.reason)
    except LearningError as exc:
        raise _http(exc) from exc


@router.get("/api/learning/queue")
async def learning_queue(
    request: Request,
    _actor: Reviewer,
    status: Annotated[Literal["pending", "reviewed"] | None, Query()] = "pending",
    reason: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    if reason is not None and reason not in queue.REASONS:
        raise HTTPException(422, f"reason must be one of {sorted(queue.REASONS)}")
    async with _engine(request).connect() as conn:
        items = await queue.list_queue(conn, status, reason, limit=limit)
    return {"items": items, "count": len(items)}


@router.post("/api/learning/queue/{session_id}/review")
async def review(
    request: Request, session_id: UUID, body: Review, actor: Reviewer
) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            return await queue.review(conn, session_id, actor, body.correct_target, body.note)
    except LearningError as exc:
        raise _http(exc) from exc


@router.get("/api/manager/learning")
async def learning_panel(
    request: Request, _actor: Manager, weeks: Annotated[int, Query(ge=1, le=52)] = 8
) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        return await queue.learning_panel(conn, weeks)
