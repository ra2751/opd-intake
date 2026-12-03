"""Async HTTP client for the simulated HIS (httpx). Never imports his_sim."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from types import TracebackType
from typing import Any, Literal, Self
from uuid import UUID

import httpx

Channel = Literal["pre_booked", "walk_in"]
# FHIR Appointment vocabulary, as the HIS returns it.
Status = Literal["booked", "arrived", "noshow", "fulfilled", "cancelled"]

IST = timezone(timedelta(hours=5, minutes=30))


class HisError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"HIS {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class SlotTakenError(HisError):
    """Booking a slot that already has a live appointment (HTTP 409)."""


class HisUnavailableError(HisError):
    """The HIS could not be reached or timed out. The kiosk falls back (CLAUDE.md §2, rule 7)."""

    def __init__(self, message: str) -> None:
        super().__init__(503, "unavailable", message)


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


@dataclass(frozen=True)
class VisitView:
    """Past visit: date, routing target, practitioner and status. No clinical content."""

    id: str
    date: date
    target: str
    practitioner_id: str
    practitioner_name: str
    status: str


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


def _visit(resource: dict[str, Any]) -> VisitView:
    start = datetime.fromisoformat(resource["start"])
    return VisitView(
        id=resource["id"],
        date=start.astimezone(IST).date(),
        target=resource["serviceCategory"][0]["text"],
        practitioner_id=resource["practitioner"]["reference"].split("/", 1)[1],
        practitioner_name=resource["practitioner"]["display"],
        status=resource["status"],
    )


class HisClient:
    """Tool-shaped functions over the simulated HIS. Use as an async context manager."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("HIS base URL must start with http:// or https://")
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/his",
            timeout=timeout_s,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._http.request(method, path, params=params, json=body)
        except httpx.TransportError as exc:
            raise HisUnavailableError(f"HIS not reachable: {type(exc).__name__}") from exc
        payload: dict[str, Any] = response.json() if response.content else {}
        if response.status_code >= 400:
            issue = (payload.get("issue") or [{}])[0]
            raise HisError(
                response.status_code,
                str(issue.get("code", "error")),
                str(issue.get("diagnostics", "")),
            )
        return payload

    # ---- tool-shaped functions -------------------------------------------------------------

    async def get_patient(
        self, patient_id: str | None = None, phone: str | None = None
    ) -> PatientView | None:
        if patient_id is not None:
            try:
                return _patient(await self._call("GET", f"/Patient/{UUID(patient_id)}"))
            except HisError as exc:
                if exc.status == 404:
                    return None
                raise
        if phone is None:
            raise ValueError("give patient_id or phone")
        bundle = await self._call("GET", "/Patient", params={"phone": phone})
        entries = bundle.get("entry", [])
        return _patient(entries[0]["resource"]) if entries else None

    async def create_patient(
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
        return _patient(await self._call("POST", "/Patient", body=body))

    async def find_slots(self, target: str, day: date) -> list[SlotView]:
        bundle = await self._call(
            "GET", "/Slot", params={"target": target, "date": day.isoformat()}
        )
        return [_slot(e["resource"]) for e in bundle.get("entry", [])]

    async def book_appointment(
        self, slot_id: str, patient_id: str, channel: Channel = "pre_booked"
    ) -> AppointmentView:
        body = {"slot_id": slot_id, "patient_id": patient_id, "channel": channel}
        try:
            return _appointment(await self._call("POST", "/Appointment", body=body))
        except HisError as exc:
            if exc.status == 409 and exc.code == "conflict" and "already booked" in exc.message:
                raise SlotTakenError(exc.status, exc.code, exc.message) from exc
            raise

    async def update_appointment(self, appointment_id: str, status: Status) -> AppointmentView:
        return _appointment(
            await self._call(
                "PATCH", f"/Appointment/{UUID(appointment_id)}", body={"status": status}
            )
        )

    async def get_visit_history(self, patient_id: str) -> list[VisitView]:
        """Past appointments only (slot start before now), newest first."""
        bundle = await self._call(
            "GET",
            "/Appointment",
            params={"patient": str(UUID(patient_id)), "past": "true"},
        )
        return [_visit(e["resource"]) for e in bundle.get("entry", [])]
