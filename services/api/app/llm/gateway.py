"""LLM gateway: the only module that calls an LLM provider (CLAUDE.md §2, rule 5).

Per call:
1. Redact PII from the user text (rule 4). Only the redacted text is sent or traced.
2. Check the session caps before every provider attempt (rule 6): at most 8 provider calls and
   a token budget. Exceeding either raises a typed error and records cap_hit.
3. Attempt order (rule 7): the primary model, then the fallback model (a different provider).
   Each attempt has a hard timeout (5 s). What happens after a failed attempt:
   - a fast provider error (rate limit, server error, dropped connection): retry the same model
     once;
   - a timeout: go straight to the fallback model (no retry on the slow provider);
   - an empty reply, a reply the caller's `validate` function rejects (output guardrails), or any
     other error: go straight to the fallback model (a model that broke the rules on this input
     is likely to do it again; the other provider is the better second chance).
   So at most 4 attempts (2 per model). If all fail, raise LLMUnavailable so the caller can use
   the fixed questionnaire.
4. Cost in rupees: LiteLLM's USD cost times USD_INR_RATE.
5. Trace with the prompt version (Langfuse) and upsert app.ai_session_metrics.

Every provider attempt counts toward the call cap, including failed ones, and the tokens and cost
of an empty reply are counted because they are billed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol
from uuid import UUID

# Use the price list bundled with LiteLLM: no network fetch at import, and costs are reproducible.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
import litellm  # noqa: E402
from litellm import exceptions as provider_errors  # noqa: E402

from app.config import LLMSettings  # noqa: E402
from app.llm.prompts import Prompt  # noqa: E402
from app.llm.redaction import KnownPII, redact  # noqa: E402
from app.safety.rules import load_rules  # noqa: E402

litellm.suppress_debug_info = True
log = logging.getLogger(__name__)

MAX_CALLS_PER_SESSION: Final[int] = 8
TRIES_PER_MODEL: Final[int] = 2  # the second try only after a fast provider error
TOKEN_BUDGET_PER_SESSION: Final[int] = 16_000
DEFAULT_MAX_OUTPUT_TOKENS: Final[int] = 400
_CHARS_PER_TOKEN: Final[int] = 4  # rough estimate for the pre-call budget check

# Hidden "thinking" tokens count against max_tokens. When the model thinks for long, the JSON
# reply is cut off (finish_reason=length) and arrives empty or half-written.
# - Claude Haiku 5.5 thinks by default (adaptive, effort "medium"). thinking={"type": "disabled"}
#   turns it off; the API allows that at effort "high" or below. LiteLLM 1.112.1 passes it through
#   unchanged (checked offline).
# - OpenAI GPT-6 Luna is a reasoning model; reasoning_effort="none" turns reasoning off (LiteLLM
#   1.112.1 accepts it for gpt-6-luna; "minimal" is rejected).
# - Gemini 3.x Flash always thinks. reasoning_effort="none" maps to thinkingLevel "low" with
#   thoughts not returned: its cheapest and fastest setting.
# Other providers get no extra parameters.
_PROVIDER_PARAMS: Final[dict[str, dict[str, Any]]] = {
    "anthropic/": {"thinking": {"type": "disabled"}},
    "openai/": {"reasoning_effort": "none"},
    "gemini/": {"reasoning_effort": "none"},
}
# Models that accept only their default sampling: Claude Haiku 5.5 returns 400 for a
# non-default temperature, so the gateway leaves it out for them.
_DEFAULT_SAMPLING_ONLY: Final[tuple[str, ...]] = ("anthropic/",)


def accepts_temperature(model: str) -> bool:
    return not model.startswith(_DEFAULT_SAMPLING_ONLY)


class LLMError(Exception):
    """Base class for gateway errors."""


class CallCapExceeded(LLMError):
    """The session has used its maximum number of provider calls."""


class TokenBudgetExceeded(LLMError):
    """The next call would take the session over its token budget."""


class LLMUnavailable(LLMError):
    """Every attempt failed; the caller should fall back to the fixed questionnaire."""


class EmptyReply(LLMError):
    """The provider answered but returned no text."""


class InvalidReply(LLMError):
    """The reply failed the caller's output checks (format, values or content)."""


# Quick failures worth one more try on the same provider. Checked after timeouts, because
# litellm.Timeout is a kind of APIConnectionError.
_TIMEOUTS: Final = (TimeoutError, provider_errors.Timeout)
_FAST_ERRORS: Final = (
    provider_errors.RateLimitError,
    provider_errors.InternalServerError,
    provider_errors.ServiceUnavailableError,
    provider_errors.BadGatewayError,
    provider_errors.APIConnectionError,
)


def retry_same_model(exc: BaseException) -> bool:
    """True for a fast provider error (one retry); False means move to the next model."""
    return not isinstance(exc, _TIMEOUTS) and isinstance(exc, _FAST_ERRORS)


@dataclass
class SessionBudget:
    session_id: UUID
    max_calls: int = MAX_CALLS_PER_SESSION
    token_budget: int = TOKEN_BUDGET_PER_SESSION
    calls: int = 0
    tokens: int = 0


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    attempts: tuple[str, ...]
    fallback_used: bool
    tokens_in: int
    tokens_out: int
    cost_usd: float
    cost_inr: float
    cost_known: bool
    latency_ms: int
    prompt_id: str
    trace_id: str | None
    parsed: object = None  # what `validate` returned, when one was given


@dataclass(frozen=True)
class TraceRecord:
    session_id: str
    prompt_id: str
    model: str
    attempts: tuple[str, ...]
    messages: tuple[dict[str, str], ...]
    output: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    cost_inr: float
    latency_ms: int
    fallback_used: bool
    redacted_entities: tuple[str, ...]


class Tracer(Protocol):
    def record(self, record: TraceRecord) -> str | None: ...


class NullTracer:
    def record(self, record: TraceRecord) -> str | None:
        return None


@dataclass(frozen=True)
class MetricsUpdate:
    session_id: UUID
    model: str | None
    llm_calls: int
    tokens_in: int
    tokens_out: int
    cost_inr: float
    latency_ms: int | None
    fallback_used: bool
    cap_hit: bool
    prompt_version: str
    rules_version: str


class MetricsSink(Protocol):
    async def record(self, update: MetricsUpdate) -> None: ...


class NullMetrics:
    async def record(self, update: MetricsUpdate) -> None:
        return None


CompletionFn = Callable[..., Awaitable[Any]]
CostFn = Callable[[Any], float]


def litellm_cost_usd(response: Any) -> float:
    return float(litellm.completion_cost(completion_response=response))


async def provider_completion(**kwargs: Any) -> Any:
    """The real provider call (LiteLLM), for wrappers that measure it (app.agent.demo)."""
    return await litellm.acompletion(**kwargs)


async def priced_mock_completion(model: str, messages: list[dict[str, str]], reply: str) -> Any:
    """A LiteLLM response carrying `reply`, priced from the bundled price list. No network, no
    cost: for scripted runs (app.agent.demo and tests) that stand in for a provider."""
    return await litellm.acompletion(
        model=model, messages=messages, mock_response=reply, api_key="scripted"
    )


def provider_params(model: str) -> dict[str, Any]:
    for prefix, params in _PROVIDER_PARAMS.items():
        if model.startswith(prefix):
            return dict(params)
    return {}


@dataclass(frozen=True)
class _Reply:
    text: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    cost_known: bool


@dataclass
class _Spend:
    """Billed usage across all attempts of one complete() call."""

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    def add(self, reply: _Reply) -> None:
        self.tokens_in += reply.tokens_in
        self.tokens_out += reply.tokens_out
        self.cost_usd += reply.cost_usd


class Gateway:
    def __init__(
        self,
        settings: LLMSettings,
        *,
        completion_fn: CompletionFn | None = None,
        cost_fn: CostFn | None = None,
        tracer: Tracer | None = None,
        metrics: MetricsSink | None = None,
        rules_version: str | None = None,
    ) -> None:
        self._settings = settings
        self._completion: CompletionFn = completion_fn or litellm.acompletion
        self._cost: CostFn = cost_fn or litellm_cost_usd
        self._tracer: Tracer = tracer or NullTracer()
        self._metrics: MetricsSink = metrics or NullMetrics()
        self._rules_version = rules_version or str(load_rules().version)

    async def complete(
        self,
        session: SessionBudget,
        prompt: Prompt,
        user_text: str,
        *,
        pii: KnownPII | None = None,
        max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
        response_format: dict[str, Any] | None = None,
        models: Sequence[str] | None = None,
        validate: Callable[[str], object] | None = None,
        temperature: float | None = None,
        first: str | None = None,
    ) -> LLMResult:
        """Send one prompt. `models` overrides the attempt plan (each model tried once).
        `temperature` (e.g. 0 for steadier routing) is sent to the models that accept it.
        `first` (the admin's model switch, app.settings.active_model) puts that configured model
        before the other one; a model that is not configured is ignored.

        `validate` checks each reply; if it raises, that attempt failed and the next model runs.
        """
        redaction = redact(user_text, pii)
        messages = (
            {"role": "system", "content": prompt.text},
            {"role": "user", "content": redaction.text},
        )
        plan = list(models) if models else self.plan(first)
        tries_per_model = 1 if models else TRIES_PER_MODEL
        estimate = (len(prompt.text) + len(redaction.text)) // _CHARS_PER_TOKEN + max_tokens
        attempts: list[str] = []
        spend = _Spend()
        last_error: BaseException | None = None

        for model in plan:
            for try_no in range(1, tries_per_model + 1):
                if session.calls >= session.max_calls:
                    await self._record_failure(session, prompt, attempts, plan, spend, cap_hit=True)
                    raise CallCapExceeded(f"session reached {session.max_calls} LLM calls")
                if session.tokens + estimate > session.token_budget:
                    await self._record_failure(session, prompt, attempts, plan, spend, cap_hit=True)
                    raise TokenBudgetExceeded(
                        f"session token budget {session.token_budget} would be exceeded"
                    )
                session.calls += 1
                attempts.append(model)
                started = time.perf_counter()
                try:
                    async with asyncio.timeout(self._settings.timeout_s):
                        response = await self._completion(
                            model=model,
                            messages=[dict(m) for m in messages],
                            api_key=self._settings.api_key_for(model),
                            timeout=self._settings.timeout_s,
                            max_tokens=max_tokens,
                            num_retries=0,
                            **provider_params(model),
                            **({"response_format": response_format} if response_format else {}),
                            **(
                                {"temperature": temperature}
                                if temperature is not None and accepts_temperature(model)
                                else {}
                            ),
                        )
                except Exception as exc:  # any provider failure
                    last_error = exc
                    retry = retry_same_model(exc) and try_no < tries_per_model
                    log.warning(
                        "LLM attempt failed: model=%s error=%s next=%s",
                        model,
                        type(exc).__name__,
                        "retry" if retry else "next model",
                    )
                    if retry:
                        continue
                    break
                latency_ms = int((time.perf_counter() - started) * 1000)
                reply = self._read(model, response)
                session.tokens += reply.tokens_in + reply.tokens_out
                spend.add(reply)
                if not reply.text.strip():
                    last_error = EmptyReply(f"{model} returned no text")
                    log.warning(
                        "LLM attempt failed: model=%s error=EmptyReply next=next model", model
                    )
                    break
                parsed: object = None
                if validate is not None:
                    try:
                        parsed = validate(reply.text)
                    except Exception as exc:  # output guardrail: move to the next model
                        last_error = InvalidReply(f"{model}: {exc}")
                        log.warning(
                            "LLM attempt failed: model=%s error=InvalidReply next=next model", model
                        )
                        break
                return await self._finish(
                    session,
                    prompt,
                    model,
                    attempts,
                    plan,
                    messages,
                    redaction.entities,
                    reply,
                    spend,
                    latency_ms,
                    parsed,
                )

        await self._record_failure(session, prompt, attempts, plan, spend, cap_hit=False)
        raise LLMUnavailable(f"all LLM attempts failed: {attempts}") from last_error

    @property
    def configured_models(self) -> tuple[str, str]:
        return (self._settings.primary_model, self._settings.fallback_model)

    def plan(self, first: str | None = None) -> list[str]:
        """The attempt order: primary then fallback, or the admin's choice first."""
        primary, fallback = self.configured_models
        if first == fallback:
            return [fallback, primary]
        return [primary, fallback]

    def _read(self, model: str, response: Any) -> _Reply:
        text = response.choices[0].message.content or ""
        usage = getattr(response, "usage", None)
        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        try:
            cost_usd, cost_known = self._cost(response), True
        except Exception as exc:  # an unknown price must not dead-end the kiosk
            log.error("LLM cost lookup failed: model=%s error=%s", model, type(exc).__name__)
            cost_usd, cost_known = 0.0, False
        return _Reply(text, tokens_in, tokens_out, cost_usd, cost_known)

    def _inr(self, usd: float) -> float:
        return round(usd * self._settings.usd_inr_rate, 6)

    async def _finish(
        self,
        session: SessionBudget,
        prompt: Prompt,
        model: str,
        attempts: list[str],
        plan: list[str],
        messages: tuple[dict[str, str], ...],
        entities: tuple[str, ...],
        reply: _Reply,
        spend: _Spend,
        latency_ms: int,
        parsed: object,
    ) -> LLMResult:
        fallback_used = model != plan[0]
        cost_inr = self._inr(reply.cost_usd)
        trace_id: str | None = None
        try:
            trace_id = self._tracer.record(
                TraceRecord(
                    session_id=str(session.session_id),
                    prompt_id=prompt.id,
                    model=model,
                    attempts=tuple(attempts),
                    messages=messages,
                    output=reply.text,
                    tokens_in=reply.tokens_in,
                    tokens_out=reply.tokens_out,
                    cost_usd=reply.cost_usd,
                    cost_inr=cost_inr,
                    latency_ms=latency_ms,
                    fallback_used=fallback_used,
                    redacted_entities=entities,
                )
            )
        except Exception as exc:  # tracing must never break a call
            log.error("LLM trace failed: error=%s", type(exc).__name__)

        await self._safe_metrics(
            MetricsUpdate(
                session_id=session.session_id,
                model=model,
                llm_calls=len(attempts),
                tokens_in=spend.tokens_in,
                tokens_out=spend.tokens_out,
                cost_inr=self._inr(spend.cost_usd),
                latency_ms=latency_ms,
                fallback_used=fallback_used,
                cap_hit=False,
                prompt_version=prompt.id,
                rules_version=self._rules_version,
            )
        )
        return LLMResult(
            text=reply.text,
            model=model,
            attempts=tuple(attempts),
            fallback_used=fallback_used,
            tokens_in=reply.tokens_in,
            tokens_out=reply.tokens_out,
            cost_usd=reply.cost_usd,
            cost_inr=cost_inr,
            cost_known=reply.cost_known,
            latency_ms=latency_ms,
            prompt_id=prompt.id,
            trace_id=trace_id,
            parsed=parsed,
        )

    async def _record_failure(
        self,
        session: SessionBudget,
        prompt: Prompt,
        attempts: list[str],
        plan: list[str],
        spend: _Spend,
        *,
        cap_hit: bool,
    ) -> None:
        await self._safe_metrics(
            MetricsUpdate(
                session_id=session.session_id,
                model=attempts[-1] if attempts else None,
                llm_calls=len(attempts),
                tokens_in=spend.tokens_in,
                tokens_out=spend.tokens_out,
                cost_inr=self._inr(spend.cost_usd),
                latency_ms=None,
                fallback_used=any(m != plan[0] for m in attempts),
                cap_hit=cap_hit,
                prompt_version=prompt.id,
                rules_version=self._rules_version,
            )
        )

    async def _safe_metrics(self, update: MetricsUpdate) -> None:
        try:
            await self._metrics.record(update)
        except Exception as exc:  # a metrics write must never break a call
            log.error("LLM metrics write failed: error=%s", type(exc).__name__)
