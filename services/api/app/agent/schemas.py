"""Fixed schemas: LLM replies, the doctor card, and the kiosk API (CLAUDE.md §6, §7).

Strictly operational (CLAUDE.md §2, rule 1): no field here names or means a diagnosis, an
assessment, a likely condition or an urgency. Every model forbids extra fields, so an LLM reply
that adds one is rejected by the output guardrails.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

# The 8 routing targets, in the question bank's order (checked against the bank in tests).
TARGETS: Final[tuple[str, ...]] = (
    "GM",
    "ORTHO",
    "CARDIO",
    "NEURO_STROKE",
    "NEURO_EPILEPSY",
    "NEURO_MOVEMENT",
    "NEURO_HEADACHE",
    "NEURO_NEUROMUSCULAR",
)
FALLBACK_TARGET: Final[str] = "GM"
BodyArea = Literal["head", "chest", "abdomen", "back", "arm", "leg", "general"]
BODY_AREAS: Final[tuple[str, ...]] = ("head", "chest", "abdomen", "back", "arm", "leg", "general")

MAX_TEXT_CHARS: Final[int] = 500
MAX_QUESTIONS: Final[int] = 6  # 5 from the bank + 1 free-form (CLAUDE.md §2, rule 6)
EARLY_STOP_PROBABILITY: Final[float] = 0.80

FREE_TEXT_ID: Final[str] = "free_text"
FREE_TEXT_QUESTION: Final[str] = (
    "Is there anything else about how you feel that you would like to tell us?"
)
COMPLAINT_QUESTION: Final[str] = "What is the main problem that brings you here today?"
FOLLOW_UP_ID: Final[str] = "follow_up"
EMERGENCY_MESSAGE: Final[str] = (
    "Please stay where you are. A staff member is coming to help you now. "
    "If you feel worse, tell the nearest staff member straight away."
)
FRONT_DESK_MESSAGE: Final[str] = "Please go to the front desk; our staff will help you."


def clean_text(value: object) -> object:
    """Input guardrail: drop control and format characters, collapse spaces, trim."""
    if not isinstance(value, str):
        return value
    kept = []
    for char in value:
        category = unicodedata.category(char)
        if category in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp"):
            kept.append(" " if char in "\t\n\r  " else "")
        else:
            kept.append(char)
    return " ".join("".join(kept).split())


PatientText = Annotated[
    str,
    BeforeValidator(clean_text),
    StringConstraints(min_length=1, max_length=MAX_TEXT_CHARS),
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- LLM replies ------------------------------------------------------------------------------


class TargetProbs(_Strict):
    GM: float = Field(ge=0, le=1)
    ORTHO: float = Field(ge=0, le=1)
    CARDIO: float = Field(ge=0, le=1)
    NEURO_STROKE: float = Field(ge=0, le=1)
    NEURO_EPILEPSY: float = Field(ge=0, le=1)
    NEURO_MOVEMENT: float = Field(ge=0, le=1)
    NEURO_HEADACHE: float = Field(ge=0, le=1)
    NEURO_NEUROMUSCULAR: float = Field(ge=0, le=1)

    def as_dict(self) -> dict[str, float]:
        return {code: float(getattr(self, code)) for code in TARGETS}


class NextStepReply(_Strict):
    """next_step: the next question id (or "" when stopping), probabilities, and stop."""

    question_id: str = Field(max_length=20)
    target_probs: TargetProbs
    stop: bool


class DoctorCardDraft(_Strict):
    """The two doctor-card fields the LLM writes; code fills in the rest."""

    chief_complaint: str = Field(min_length=1, max_length=200)
    duration: str = Field(max_length=60)  # "" when the patient did not say


class SummaryReply(_Strict):
    patient_summary: str = Field(min_length=1, max_length=600)
    doctor_card: DoctorCardDraft


def _probs_schema() -> dict[str, object]:
    return {
        "type": "object",
        "properties": {code: {"type": "number"} for code in TARGETS},
        "required": list(TARGETS),
        "additionalProperties": False,
    }


NEXT_STEP_JSON_SCHEMA: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "question_id": {"type": "string"},
        "target_probs": _probs_schema(),
        "stop": {"type": "boolean"},
    },
    "required": ["question_id", "target_probs", "stop"],
    "additionalProperties": False,
}

SUMMARY_JSON_SCHEMA: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "patient_summary": {"type": "string"},
        "doctor_card": {
            "type": "object",
            "properties": {"chief_complaint": {"type": "string"}, "duration": {"type": "string"}},
            "required": ["chief_complaint", "duration"],
            "additionalProperties": False,
        },
    },
    "required": ["patient_summary", "doctor_card"],
    "additionalProperties": False,
}


def response_format(name: str, schema: dict[str, object]) -> dict[str, object]:
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}


# ---- doctor card ------------------------------------------------------------------------------


class AnswerItem(_Strict):
    question: str
    answer: str


class DoctorCard(_Strict):
    """Only these fields (CLAUDE.md §7). No clinical judgement of any kind."""

    chief_complaint: str
    duration: str | None
    answers: list[AnswerItem]
    red_flag_result: str
    routed_target: str
    confidence: float | None
    confirmed_by: str | None


DOCTOR_CARD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "chief_complaint",
        "duration",
        "answers",
        "red_flag_result",
        "routed_target",
        "confidence",
        "confirmed_by",
    }
)


# ---- kiosk API --------------------------------------------------------------------------------

Phone = Annotated[str, BeforeValidator(clean_text), StringConstraints(min_length=10, max_length=16)]


class CheckInExisting(_Strict):
    kind: Literal["existing"]
    phone: Phone
    otp: Annotated[str, StringConstraints(min_length=6, max_length=6)]


class CheckInNew(_Strict):
    kind: Literal["new"]
    phone: Phone
    name: Annotated[
        str, BeforeValidator(clean_text), StringConstraints(min_length=1, max_length=80)
    ]
    age: int = Field(ge=0, le=120)
    sex: Literal["female", "male", "other"]
    locality: (
        Annotated[str, BeforeValidator(clean_text), StringConstraints(max_length=80)] | None
    ) = None


CheckInRequest = Annotated[CheckInExisting | CheckInNew, Field(discriminator="kind")]


class FollowUpPrompt(_Strict):
    question: str
    options: list[str]
    target: str


class CheckInResponse(_Strict):
    session_id: UUID
    session_token: str
    follow_up: FollowUpPrompt | None


class ConsentRequest(_Strict):
    accepted: bool
    # The follow-up answer is sent with consent, so nothing is stored if consent is declined.
    follow_up_answer: Literal["yes", "no"] | None = None


class ConsentResponse(_Strict):
    status: Literal["consented", "declined"]
    message: str | None = None
    body_areas: list[str] = Field(default_factory=list)


class ComplaintRequest(_Strict):
    body_area: BodyArea
    text: PatientText


class AnswerRequest(_Strict):
    question_id: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    answer: PatientText


QuestionKind = Literal["bank", "free_text", "fixed", "follow_up_screen"]


class QuestionStep(_Strict):
    type: Literal["question"] = "question"
    question_id: str
    text: str
    options: list[str] | None  # None: free-text answer
    kind: QuestionKind
    number: int
    max_questions: int = MAX_QUESTIONS


class EmergencyStep(_Strict):
    type: Literal["emergency"] = "emergency"
    message: str = EMERGENCY_MESSAGE


class SummaryStep(_Strict):
    type: Literal["summary"] = "summary"
    patient_summary: str
    routed_target: str
    routed_target_name: str
    needs_review: bool


class SlotOut(_Strict):
    id: str
    start: datetime
    practitioner_name: str


class BookedStep(_Strict):
    type: Literal["booked"] = "booked"
    token_no: str
    routed_target: str
    routed_target_name: str
    slot: SlotOut | None
    qr_payload: str
    message: str


KioskStep = Annotated[
    QuestionStep | EmergencyStep | SummaryStep | BookedStep, Field(discriminator="type")
]
