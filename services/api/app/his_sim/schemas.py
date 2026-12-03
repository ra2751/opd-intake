"""Request bodies for the simulated HIS."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Sex = Literal["female", "male", "other"]
Band = Literal["near", "mid", "far"]
Channel = Literal["pre_booked", "walk_in"]
# FHIR Appointment vocabulary on the wire; mapped to database values in status.py.
Status = Literal["booked", "arrived", "noshow", "fulfilled", "cancelled"]


class PatientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(pattern=r"^\+91[6-9]\d{9}$")
    name: str = Field(min_length=1, max_length=120)
    age: int | None = Field(default=None, ge=0, le=130)
    sex: Sex | None = None
    locality: str | None = Field(default=None, max_length=120)
    distance_band: Band | None = None


class AppointmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_id: UUID
    patient_id: UUID
    channel: Channel = "pre_booked"


class AppointmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
