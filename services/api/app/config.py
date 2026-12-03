"""Settings read from the environment, else the repo .env file (CLAUDE.md §10).

Plain dataclasses, no extra dependency. Values are never logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
ENV_FILE: Final[Path] = REPO_ROOT / ".env"

# Model names confirmed against the providers' model lists and one real call each (T7).
PRIMARY_MODEL: Final[str] = "gemini/gemini-3.8-flash"
FALLBACK_MODEL: Final[str] = "anthropic/claude-haiku-5-5"
LLM_TIMEOUT_S: Final[float] = 8.0


class ConfigError(RuntimeError):
    """A required setting is missing or invalid."""


def read_env(name: str) -> str | None:
    """Return the variable from the environment, else the repo .env file, else None."""
    value = os.environ.get(name)
    if value:
        return value
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip() or None
    return None


def _required(name: str) -> str:
    value = read_env(name)
    if not value:
        raise ConfigError(f"{name} is not set")
    return value


@dataclass(frozen=True)
class LLMSettings:
    gemini_api_key: str
    anthropic_api_key: str
    usd_inr_rate: float
    primary_model: str = PRIMARY_MODEL
    fallback_model: str = FALLBACK_MODEL
    timeout_s: float = LLM_TIMEOUT_S

    @classmethod
    def from_env(cls) -> LLMSettings:
        raw_rate = _required("USD_INR_RATE")
        try:
            rate = float(raw_rate)
        except ValueError as exc:
            raise ConfigError("USD_INR_RATE must be a number") from exc
        if rate <= 0:
            raise ConfigError("USD_INR_RATE must be positive")
        return cls(
            gemini_api_key=_required("GEMINI_API_KEY"),
            anthropic_api_key=_required("ANTHROPIC_API_KEY"),
            usd_inr_rate=rate,
        )

    def api_key_for(self, model: str) -> str:
        if model.startswith("gemini/"):
            return self.gemini_api_key
        if model.startswith("anthropic/"):
            return self.anthropic_api_key
        raise ConfigError(f"no API key configured for model {model}")


@dataclass(frozen=True)
class LangfuseSettings:
    public_key: str
    secret_key: str
    base_url: str

    @classmethod
    def from_env(cls) -> LangfuseSettings:
        return cls(
            public_key=_required("LANGFUSE_PUBLIC_KEY"),
            secret_key=_required("LANGFUSE_SECRET_KEY"),
            base_url=_required("LANGFUSE_BASE_URL").rstrip("/"),
        )
