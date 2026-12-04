"""Kiosk intake service: check-in, consent, complaint, answers, confirm (CLAUDE.md §6, §7).

Check-in and the follow-up check happen before consent, outside the graph. The follow-up answer
is sent together with the consent answer, so if consent is declined nothing about the patient's
visit or symptoms is stored: the session is unlinked from the patient and only an anonymous
decline is counted. The graph (one thread per session) starts once consent is given.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import TypeAdapter

from app.agent.graph import AgentDeps, IntakeState
from app.agent.questionnaire import follow_up_target
from app.agent.schemas import (
    BODY_AREAS,
    FRONT_DESK_MESSAGE,
    NONE_OF_THESE,
    AnswerRequest,
    BookedStep,
    CheckInExisting,
    CheckInNew,
    CheckInResponse,
    ComplaintRequest,
    ConsentRequest,
    ConsentResponse,
    EmergencyStep,
    FollowUpPrompt,
    KioskStep,
    SlotOut,
)
from app.his_adapter.client import HisError

DEMO_OTP = "123456"  # simulated OTP (CLAUDE.md §6)
_STEP: TypeAdapter[KioskStep] = TypeAdapter(KioskStep)


class KioskError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise KioskError(422, "Please enter a 10-digit Indian mobile number.")
    return f"+91{digits}"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class IntakeService:
    deps: AgentDeps
    graph: CompiledStateGraph[IntakeState, None, IntakeState, IntakeState]

    # ---- check-in and consent (before the graph) ------------------------------------------

    async def check_in(self, request: CheckInExisting | CheckInNew) -> CheckInResponse:
        phone = normalize_phone(request.phone)
        try:
            async with self.deps.his() as his:
                if isinstance(request, CheckInExisting):
                    if request.otp != DEMO_OTP:
                        raise KioskError(401, "That code is not right. Please try again.")
                    patient = await his.get_patient(phone=phone)
                    if patient is None:
                        raise KioskError(404, "We could not find you. Please register as new.")
                else:
                    patient = await his.create_patient(
                        phone=phone,
                        name=request.name,
                        age=request.age,
                        sex=request.sex,
                        locality=request.locality,
                    )
                visits = await his.get_visit_history(patient.id)
        except HisError as exc:
            if exc.status == 409:
                raise KioskError(409, "This phone number is already registered.") from exc
            raise KioskError(503, FRONT_DESK_MESSAGE) from exc
        token = secrets.token_urlsafe(32)
        session_id = await self.deps.store.create_session(patient.id, _hash(token))
        target = follow_up_target(visits, self.deps.today())
        prompt = None
        if target is not None:
            name = self.deps.bank.targets.get(target, target)
            prompt = FollowUpPrompt(
                question=f"Is this a follow-up for your {name} visit?",
                options=["Yes", "No"],
                target=target,
            )
        return CheckInResponse(session_id=session_id, session_token=token, follow_up=prompt)

    async def _session(self, session_id: UUID, token: str | None) -> dict[str, Any]:
        row = await self.deps.store.get_session(session_id)
        stored = row.get("kiosk_token_hash") if row else None
        if row is None or not token or not stored or not hmac.compare_digest(stored, _hash(token)):
            raise KioskError(404, "Session not found.")
        return row

    async def consent(
        self, session_id: UUID, token: str | None, request: ConsentRequest
    ) -> ConsentResponse:
        row = await self._session(session_id, token)
        if row["status"] != "started":
            raise KioskError(409, "Consent was already answered for this session.")
        if not request.accepted:
            await self.deps.store.decline_consent(session_id)
            return ConsentResponse(status="declined", message=FRONT_DESK_MESSAGE)

        patient_id = str(row["patient_ref"])
        try:
            async with self.deps.his() as his:
                patient = await his.get_patient(patient_id=patient_id)
                visits = await his.get_visit_history(patient_id)
        except HisError as exc:
            raise KioskError(503, FRONT_DESK_MESSAGE) from exc
        if patient is None:
            raise KioskError(404, "Session not found.")
        target = follow_up_target(visits, self.deps.today())
        await self.deps.store.mark_consented(session_id)
        initial: IntakeState = {
            "session_id": str(session_id),
            "patient_id": patient_id,
            "age": patient.age,
            "sex": patient.sex,
            "follow_up_target": target,
            "follow_up_answer": request.follow_up_answer if target else None,
        }
        await self.graph.ainvoke(initial, self._config(session_id))
        return ConsentResponse(status="consented", body_areas=list(BODY_AREAS))

    # ---- the graph --------------------------------------------------------------------------

    @staticmethod
    def _config(session_id: UUID) -> Any:
        return {"configurable": {"thread_id": str(session_id)}}

    async def _waiting_for(self, session_id: UUID) -> dict[str, Any]:
        snapshot = await self.graph.aget_state(self._config(session_id))
        if not snapshot.interrupts:
            raise KioskError(409, "This session is not waiting for that.")
        value = snapshot.interrupts[0].value
        assert isinstance(value, dict)
        return value

    async def _resume(self, session_id: UUID, value: dict[str, Any]) -> KioskStep:
        result = await self.graph.ainvoke(Command(resume=value), self._config(session_id))
        interrupts = result.get("__interrupt__") or []
        if interrupts:
            payload = interrupts[0].value
            if payload.get("type") in ("question", "summary"):
                return _STEP.validate_python(payload)
        if result.get("status") == "emergency":
            return EmergencyStep()
        booking = result.get("booking")
        if result.get("status") == "booked" and booking:
            return self._booked(result, booking)
        raise KioskError(503, FRONT_DESK_MESSAGE)

    def _booked(self, state: dict[str, Any], booking: dict[str, Any]) -> BookedStep:
        target = str(state["routed_target"])
        slot = booking.get("slot")
        if slot:
            message = "You are booked. Please wait to be called by your token number."
        else:
            message = "Please show your token at the front desk; staff will give you a time."
        return BookedStep(
            token_no=booking["token_no"],
            routed_target=target,
            routed_target_name=self.deps.bank.targets.get(target, target),
            slot=SlotOut.model_validate(slot) if slot else None,
            qr_payload=booking["qr_payload"],
            message=message,
        )

    async def complaint(
        self, session_id: UUID, token: str | None, request: ComplaintRequest
    ) -> KioskStep:
        await self._session(session_id, token)
        waiting = await self._waiting_for(session_id)
        if waiting.get("type") != "complaint":
            raise KioskError(409, "The complaint was already given for this session.")
        return await self._resume(
            session_id, {"body_area": request.body_area, "text": request.text}
        )

    async def answer(
        self, session_id: UUID, token: str | None, request: AnswerRequest
    ) -> KioskStep:
        await self._session(session_id, token)
        waiting = await self._waiting_for(session_id)
        if waiting.get("type") != "question" or waiting.get("question_id") != request.question_id:
            raise KioskError(409, "That is not the question being asked now.")
        options = waiting.get("options")
        if waiting.get("multi_select"):
            selected = request.selected
            if request.answer is not None or not selected:
                raise KioskError(422, "Please tick the signs you have, or None of these.")
            if any(item not in (options or []) for item in selected) or len(set(selected)) != len(
                selected
            ):
                raise KioskError(422, "Please choose from the list shown.")
            if NONE_OF_THESE in selected and len(selected) > 1:  # "not sure" goes with signs
                raise KioskError(422, "None of these cannot be ticked with another sign.")
            return await self._resume(session_id, {"selected": selected})
        if request.answer is None or request.selected is not None:
            raise KioskError(422, "Please answer the question shown.")
        if options is not None and request.answer not in options:
            raise KioskError(422, "Please choose one of the answers shown.")
        return await self._resume(session_id, {"answer": request.answer})

    async def confirm(self, session_id: UUID, token: str | None) -> KioskStep:
        await self._session(session_id, token)
        waiting = await self._waiting_for(session_id)
        if waiting.get("type") != "summary":
            raise KioskError(409, "There is nothing to confirm yet.")
        return await self._resume(session_id, {"confirmed": True})
