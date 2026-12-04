"""Kiosk locations, so an emergency alert can say where the patient is (T12 Part B).

Each kiosk sends its id (X-Kiosk-Id, set by VITE_KIOSK_ID or `?kiosk=` on the kiosk's start URL)
when a session starts; the API keeps only the id. The location names come from the
KIOSK_LOCATIONS setting: `id=name` pairs separated by `;`, for example
`kiosk-1=Main entrance, ground floor;kiosk-2=OPD block, first floor`. Not patient data.
"""

from __future__ import annotations

import re
from typing import Final

from app.config import read_env

KIOSK_ID: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9-]{1,32}$")
DEFAULT_LOCATIONS: Final[str] = (
    "kiosk-1=Main entrance kiosk, ground floor;kiosk-2=OPD block kiosk, first floor"
)


def kiosk_locations(raw: str | None = None) -> dict[str, str]:
    value = raw if raw is not None else (read_env("KIOSK_LOCATIONS") or DEFAULT_LOCATIONS)
    found: dict[str, str] = {}
    for pair in value.split(";"):
        kiosk, _, name = pair.partition("=")
        kiosk, name = kiosk.strip().lower(), name.strip()
        if KIOSK_ID.match(kiosk) and name:
            found[kiosk] = name
    return found


def location_name(kiosk_id: str | None, locations: dict[str, str]) -> str | None:
    """The location to show staff: the configured name, or the bare id if it is not listed."""
    if kiosk_id is None:
        return None
    return locations.get(kiosk_id, f"Kiosk {kiosk_id}")
