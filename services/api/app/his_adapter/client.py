"""HTTP client for the simulated HIS (standard library only; no new dependency)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

Channel = Literal["pre_booked", "walk_in"]
Status = Literal["booked", "arrived", "no_show", "completed", "cancelled"]


class HisError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"HIS {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class SlotTakenError(HisError):
    """Booking a slot that already has a live appointment (HTTP 409)."""


@dataclass(frozen=True)
class PatientView:
    id: str
    name: str
    phone: str
    age: int | None
    sex: str | None
    locality: str | None
    distance_band: str | None


@dataclass(frozen=True)
class SlotView:
    id: str
    start: datetime
    end: datetime
    practitioner_id: str
    practitioner_name: str
    target: str


@dataclass(frozen=True)
class AppointmentView:
    id: str
    status: str
    slot_id: str
    patient_id: str
    channel: str
    start: datetime
    reminder_sent: bool


def _ext(resource: dict[str, Any], url: str) -> Any:
    for item in resource.get("extension", []):
        if item.get("url") == url:
            return item.get("valueInteger", item.get("valueCode"))
    return None


def _patient(resource: dict[str, Any]) -> PatientView:
    return PatientView(
        id=resource["id"],
        name=resource["name"][0]["text"],
        phone=resource["telecom"][0]["value"],
        age=_ext(resource, "age"),
        sex=resource.get("gender"),
        locality=(resource.get("address") or [{}])[0].get("district"),
        distance_band=_ext(resource, "distanceBand"),
    )


def _slot(resource: dict[str, Any]) -> SlotView:
    return SlotView(
        id=resource["id"],
        start=datetime.fromisoformat(resource["start"]),
        end=datetime.fromisoformat(resource["end"]),
        practitioner_id=resource["schedule"]["reference"].split("/", 1)[1],
        practitioner_name=resource["schedule"]["display"],
        target=resource["serviceCategory"][0]["text"],
    )


def _appointment(resource: dict[str, Any]) -> AppointmentView:
    return AppointmentView(
        id=resource["id"],
        status=resource["status"],
        slot_id=resource["slot"][0]["reference"].split("/", 1)[1],
        patient_id=resource["participant"][0]["actor"]["reference"].split("/", 1)[1],
        channel=resource["channel"],
        start=datetime.fromisoformat(resource["start"]),
        reminder_sent=resource["reminderSent"],
    )


class HisClient:
    def __init__(self, base_url: str, timeout_s: float = 8.0) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("HIS base URL must start with http:// or https://")
        self._base = base_url.rstrip("/") + "/his"
        self._timeout = timeout_s

    def _call(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = self._base + path
        if query:
            url += "?" + urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = Request(
            url,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                raw = response.read()
        except HTTPError as exc:
            payload = _safe_json(exc.read())
            issue = (payload.get("issue") or [{}])[0]
            code = str(issue.get("code", "error"))
            message = str(issue.get("diagnostics", ""))
            raise HisError(exc.code, code, message) from exc
        return _safe_json(raw)

    # ---- tool-shaped functions -------------------------------------------------------------

    def get_patient(
        self, patient_id: str | None = None, phone: str | None = None
    ) -> PatientView | None:
        if patient_id is not None:
            try:
                return _patient(self._call("GET", f"/Patient/{quote(patient_id)}"))
            except HisError as exc:
                if exc.status == 404:
                    return None
                raise
        if phone is None:
            raise ValueError("give patient_id or phone")
        bundle = self._call("GET", "/Patient", query={"phone": phone})
        entries = bundle.get("entry", [])
        return _patient(entries[0]["resource"]) if entries else None

    def create_patient(
        self,
        *,
        phone: str,
        name: str,
        age: int | None = None,
        sex: str | None = None,
        locality: str | None = None,
        distance_band: str | None = None,
    ) -> PatientView:
        body = {
            "phone": phone,
            "name": name,
            "age": age,
            "sex": sex,
            "locality": locality,
            "distance_band": distance_band,
        }
        return _patient(self._call("POST", "/Patient", body=body))

    def find_slots(self, target: str, day: date) -> list[SlotView]:
        bundle = self._call("GET", "/Slot", query={"target": target, "date": day.isoformat()})
        return [_slot(e["resource"]) for e in bundle.get("entry", [])]

    def book_appointment(
        self, slot_id: str, patient_id: str, channel: Channel = "pre_booked"
    ) -> AppointmentView:
        body = {"slot_id": slot_id, "patient_id": patient_id, "channel": channel}
        try:
            return _appointment(self._call("POST", "/Appointment", body=body))
        except HisError as exc:
            if exc.status == 409 and exc.code == "conflict":
                raise SlotTakenError(exc.status, exc.code, exc.message) from exc
            raise

    def update_appointment(self, appointment_id: str, status: Status) -> AppointmentView:
        return _appointment(
            self._call("PATCH", f"/Appointment/{quote(appointment_id)}", body={"status": status})
        )


def _safe_json(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    value = json.loads(raw)
    return value if isinstance(value, dict) else {}
