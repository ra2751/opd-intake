"""Appointment status: database values (CLAUDE.md §5) and FHIR names, with allowed transitions."""

from typing import Final

DB_TO_FHIR: Final[dict[str, str]] = {
    "booked": "booked",
    "arrived": "arrived",
    "no_show": "noshow",
    "completed": "fulfilled",
    "cancelled": "cancelled",
}
FHIR_TO_DB: Final[dict[str, str]] = {fhir: db for db, fhir in DB_TO_FHIR.items()}

# Database values. Final states (completed, no_show, cancelled) have no outgoing transitions.
TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "booked": frozenset({"arrived", "cancelled", "no_show"}),
    "arrived": frozenset({"completed"}),
}


def is_allowed(current_db: str, target_db: str) -> bool:
    return target_db in TRANSITIONS.get(current_db, frozenset())
