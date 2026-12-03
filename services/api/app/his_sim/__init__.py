"""Simulated HIS (FHIR R4-style) mounted at /his. The agent reaches it only over HTTP."""

from app.his_sim.routes import router

__all__ = ["router"]
