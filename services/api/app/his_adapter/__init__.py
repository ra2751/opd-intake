"""Tool-shaped client for the simulated HIS. Talks to it only over HTTP and never imports his_sim.

These functions are the future MCP tool list (BUILD_PLAN T4).
"""

from app.his_adapter.client import (
    AppointmentView,
    HisClient,
    HisError,
    HisUnavailableError,
    PatientView,
    SlotTakenError,
    SlotView,
    VisitView,
)

__all__ = [
    "AppointmentView",
    "HisClient",
    "HisError",
    "HisUnavailableError",
    "PatientView",
    "SlotTakenError",
    "SlotView",
    "VisitView",
]
