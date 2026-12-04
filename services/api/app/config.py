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

# Live models (CLAUDE.md §3). Claude was confirmed with a real call in T7; the OpenAI fallback needs
# one real call (`python -m app.llm.smoke --only fallback`) once OPENAI_API_KEY is set.
PRIMARY_MODEL: Final[str] = "anthropic/claude-haiku-5-5"
FALLBACK_MODEL: Final[str] = "openai/gpt-6-luna"
# Not on the live path; available as a config option (LLM_PRIMARY_MODEL / LLM_FALLBACK_MODEL).
GEMINI_MODEL: Final[str] = "gemini/gemini-3.8-flash"
LLM_TIMEOUT_S: Final[float] = 5.0  # per attempt

# Provider prefix -> the variable holding its API key.
_KEY_VARIABLES: Final[dict[str, str]] = {
    "anthropic/": "ANTHROPIC_API_KEY",
    "openai/": "OPENAI_API_KEY",
    "gemini/": "GEMINI_API_KEY",
}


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


def configured_models() -> tuple[str, str]:
    """(primary, fallback): the pinned models, or the LLM_PRIMARY_MODEL / LLM_FALLBACK_MODEL
    overrides. Needs no API key, so the console can show them even when the AI is off."""
    return (
        read_env("LLM_PRIMARY_MODEL") or PRIMARY_MODEL,
        read_env("LLM_FALLBACK_MODEL") or FALLBACK_MODEL,
    )


def key_variable(model: str) -> str:
    for prefix, name in _KEY_VARIABLES.items():
        if model.startswith(prefix):
            return name
    raise ConfigError(f"no API key configured for model {model}")


@dataclass(frozen=True)
class LLMSettings:
    """Only the keys of the two configured models are required; the others may be empty."""

    usd_inr_rate: float
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    gemini_api_key: str = ""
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
        primary = read_env("LLM_PRIMARY_MODEL") or PRIMARY_MODEL
        fallback = read_env("LLM_FALLBACK_MODEL") or FALLBACK_MODEL
        for model in (primary, fallback):
            _required(key_variable(model))
        return cls(
            usd_inr_rate=rate,
            anthropic_api_key=read_env("ANTHROPIC_API_KEY") or "",
            openai_api_key=read_env("OPENAI_API_KEY") or "",
            gemini_api_key=read_env("GEMINI_API_KEY") or "",
            primary_model=primary,
            fallback_model=fallback,
        )

    def api_key_for(self, model: str) -> str:
        keys = {
            "ANTHROPIC_API_KEY": self.anthropic_api_key,
            "OPENAI_API_KEY": self.openai_api_key,
            "GEMINI_API_KEY": self.gemini_api_key,
        }
        name = key_variable(model)
        if not keys[name]:
            raise ConfigError(f"{name} is not set")
        return keys[name]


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
