"""FastAPI application entry point. Routers are mounted here as they are built."""

from fastapi import FastAPI

from app import __version__

app = FastAPI(title="OPD Intake API", version=__version__)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
