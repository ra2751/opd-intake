"""LLM gateway unit tests. Providers are mocked: no network calls and no cost in CI."""

import asyncio
import functools
import re
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import litellm
import pytest
from litellm.exceptions import InternalServerError, RateLimitError
from litellm.exceptions import Timeout as LiteLLMTimeout

from app.config import (
    FALLBACK_MODEL,
    GEMINI_MODEL,
    PRIMARY_MODEL,
    ConfigError,
    LangfuseSettings,
    LLMSettings,
)
from app.llm.gateway import (
    CallCapExceeded,
    Gateway,
    LLMUnavailable,
    MetricsUpdate,
    SessionBudget,
    TokenBudgetExceeded,
    TraceRecord,
)
from app.llm.prompts import load_prompt
from app.llm.redaction import KnownPII
from app.llm.tracing import LangfuseTracer

SETTINGS = LLMSettings(anthropic_api_key="a-test", openai_api_key="o-test", usd_inr_rate=85.0)
FAST = LLMSettings(
    anthropic_api_key="a-test", openai_api_key="o-test", usd_inr_rate=85.0, timeout_s=0.05
)


def _rate_limited() -> Exception:
    return RateLimitError("429", llm_provider="anthropic", model=PRIMARY_MODEL)


def _server_error() -> Exception:
    return InternalServerError("500", llm_provider="anthropic", model=PRIMARY_MODEL)


PROMPT = load_prompt("smoke", 1)
PII = KnownPII(name="Ramesh Kumar", phone="+91 98450 12345", locality="Jayanagar")
PII_TEXT = (
    "I am Ramesh Kumar from Jayanagar, call 98450-12345 or +919845012345 or 9845012345. "
    "Ramesh's chest pain for 2 days, age 45."
)


def _response(text: str = "OK", tokens_in: int = 20, tokens_out: int = 3) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=tokens_in, completion_tokens=tokens_out),
    )


class FakeProvider:
    """Records every request payload. Behaviours: 'ok', 'slow', 'empty' or an exception."""

    def __init__(self, *behaviours: object) -> None:
        self.behaviours = list(behaviours)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        behaviour = self.behaviours.pop(0) if self.behaviours else "ok"
        if behaviour == "slow":
            await asyncio.sleep(1)
        if isinstance(behaviour, BaseException):
            raise behaviour
        if behaviour == "empty":
            return _response(text="", tokens_in=49, tokens_out=17)
        return _response()

    @property
    def models(self) -> list[str]:
        return [c["model"] for c in self.calls]


class FakeTracer:
    def __init__(self, fail: bool = False) -> None:
        self.records: list[TraceRecord] = []
        self.fail = fail

    def record(self, record: TraceRecord) -> str | None:
        if self.fail:
            raise RuntimeError("tracing down")
        self.records.append(record)
        return "trace-123"


class FakeMetrics:
    def __init__(self, fail: bool = False) -> None:
        self.updates: list[MetricsUpdate] = []
        self.fail = fail

    async def record(self, update: MetricsUpdate) -> None:
        if self.fail:
            raise RuntimeError("db down")
        self.updates.append(update)


def _gateway(
    provider: FakeProvider,
    settings: LLMSettings = SETTINGS,
    tracer: FakeTracer | None = None,
    metrics: FakeMetrics | None = None,
) -> Gateway:
    return Gateway(
        settings,
        completion_fn=provider,
        cost_fn=lambda _r: 0.001,
        tracer=tracer or FakeTracer(),
        metrics=metrics or FakeMetrics(),
        rules_version="3",
    )


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---- PII never reaches the provider or the trace ------------------------------------------


def _assert_no_pii(content: str) -> None:
    lowered = content.lower()
    for word in ("ramesh", "kumar", "jayanagar"):
        assert word not in lowered, (word, content)
    assert "98450" not in re.sub(r"\D", "", content), content


def test_name_phone_and_locality_never_reach_the_provider_payload() -> None:
    provider = FakeProvider()
    tracer = FakeTracer()
    result = _run(
        _gateway(provider, tracer=tracer).complete(
            SessionBudget(uuid4()), PROMPT, PII_TEXT, pii=PII
        )
    )
    assert result.text == "OK"
    sent = provider.calls[0]["messages"]
    for message in sent:
        _assert_no_pii(message["content"])
    user = sent[-1]["content"]
    assert "[NAME]" in user and "[PHONE]" in user and "[PLACE]" in user
    assert "chest pain" in user and "45" in user  # symptom text and age survive
    for message in tracer.records[0].messages:
        _assert_no_pii(message["content"])
    assert set(tracer.records[0].redacted_entities) == {"LOCATION", "PERSON", "PHONE_NUMBER"}


def test_pii_is_redacted_on_fallback_attempts_too() -> None:
    provider = FakeProvider(_server_error(), _server_error(), "ok")
    _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, PII_TEXT, pii=PII))
    assert len(provider.calls) == 3
    for call in provider.calls:
        for message in call["messages"]:
            _assert_no_pii(message["content"])


def test_each_provider_gets_its_own_key() -> None:
    provider = FakeProvider(_server_error(), _server_error(), "ok")
    _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "cough"))
    assert [c["api_key"] for c in provider.calls] == ["a-test", "a-test", "o-test"]


# ---- caps raise typed errors ----------------------------------------------------------------


def test_call_cap_raises_typed_error_before_any_provider_call() -> None:
    provider = FakeProvider()
    metrics = FakeMetrics()
    session = SessionBudget(uuid4(), calls=8)
    with pytest.raises(CallCapExceeded):
        _run(_gateway(provider, metrics=metrics).complete(session, PROMPT, "cough"))
    assert provider.calls == []
    assert metrics.updates[-1].cap_hit is True


def test_ninth_call_in_a_session_is_refused() -> None:
    provider = FakeProvider()
    gateway = _gateway(provider)
    session = SessionBudget(uuid4())
    for _ in range(8):
        _run(gateway.complete(session, PROMPT, "cough"))
    with pytest.raises(CallCapExceeded):
        _run(gateway.complete(session, PROMPT, "cough"))
    assert len(provider.calls) == 8


def test_cap_reached_during_retries_raises_cap_error_not_unavailable() -> None:
    provider = FakeProvider(_server_error(), _server_error())
    session = SessionBudget(uuid4(), max_calls=2)
    with pytest.raises(CallCapExceeded):
        _run(_gateway(provider).complete(session, PROMPT, "cough"))
    assert len(provider.calls) == 2


def test_token_budget_raises_typed_error_before_the_call() -> None:
    provider = FakeProvider()
    metrics = FakeMetrics()
    session = SessionBudget(uuid4(), token_budget=100)
    with pytest.raises(TokenBudgetExceeded):
        _run(_gateway(provider, metrics=metrics).complete(session, PROMPT, "cough"))
    assert provider.calls == []
    assert metrics.updates[-1].cap_hit is True


def test_tokens_accumulate_against_the_budget() -> None:
    session = SessionBudget(uuid4())
    _run(_gateway(FakeProvider()).complete(session, PROMPT, "cough"))
    assert session.tokens == 23 and session.calls == 1


# ---- retry and fallback ---------------------------------------------------------------------


def test_plan_is_haiku_then_gpt_luna_with_a_5_second_timeout() -> None:
    assert (PRIMARY_MODEL, FALLBACK_MODEL) == ("anthropic/claude-haiku-5-5", "openai/gpt-6-luna")
    assert SETTINGS.timeout_s == 5.0


@pytest.mark.parametrize("error", [_rate_limited, _server_error], ids=["429", "500"])
def test_a_fast_error_is_retried_once_on_the_same_model(error: Any) -> None:
    provider = FakeProvider(error(), "ok")
    result = _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "cough"))
    assert provider.models == [PRIMARY_MODEL, PRIMARY_MODEL]
    assert result.fallback_used is False and result.model == PRIMARY_MODEL


def test_two_fast_errors_move_to_the_fallback() -> None:
    provider = FakeProvider(_rate_limited(), _server_error(), "ok")
    metrics = FakeMetrics()
    result = _run(
        _gateway(provider, metrics=metrics).complete(SessionBudget(uuid4()), PROMPT, "cough")
    )
    assert result.attempts == (PRIMARY_MODEL, PRIMARY_MODEL, FALLBACK_MODEL)
    assert result.fallback_used is True and result.model == FALLBACK_MODEL
    assert metrics.updates[-1].llm_calls == 3 and metrics.updates[-1].fallback_used is True


def test_a_provider_timeout_goes_straight_to_the_fallback() -> None:
    provider = FakeProvider(LiteLLMTimeout("t", PRIMARY_MODEL, "anthropic"))
    result = _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "cough"))
    assert result.attempts == (PRIMARY_MODEL, FALLBACK_MODEL)


def test_the_hard_timeout_goes_straight_to_the_fallback() -> None:
    provider = FakeProvider("slow", "ok")
    result = _run(_gateway(provider, settings=FAST).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert result.attempts == (PRIMARY_MODEL, FALLBACK_MODEL)
    assert all(c["timeout"] == FAST.timeout_s for c in provider.calls)


def test_any_other_error_goes_straight_to_the_fallback() -> None:
    provider = FakeProvider(RuntimeError("bad request"))
    result = _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert result.attempts == (PRIMARY_MODEL, FALLBACK_MODEL)


def test_the_fallback_also_gets_one_retry_after_a_fast_error() -> None:
    provider = FakeProvider(RuntimeError("down"), _rate_limited(), "ok")
    result = _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert result.attempts == (PRIMARY_MODEL, FALLBACK_MODEL, FALLBACK_MODEL)


def test_all_attempts_fail_raises_llm_unavailable() -> None:
    provider = FakeProvider(*[_server_error() for _ in range(4)])
    metrics = FakeMetrics()
    with pytest.raises(LLMUnavailable):
        _run(_gateway(provider, metrics=metrics).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert provider.models == [PRIMARY_MODEL, PRIMARY_MODEL, FALLBACK_MODEL, FALLBACK_MODEL]
    assert metrics.updates[-1].llm_calls == 4
    assert metrics.updates[-1].fallback_used is True
    assert metrics.updates[-1].cap_hit is False


def test_models_override_tries_each_model_once() -> None:
    provider = FakeProvider(RuntimeError("down"))
    with pytest.raises(LLMUnavailable):
        _run(
            _gateway(provider).complete(
                SessionBudget(uuid4()), PROMPT, "x", models=[FALLBACK_MODEL]
            )
        )
    assert provider.models == [FALLBACK_MODEL]


# ---- cost, prompt version, resilience -------------------------------------------------------


def test_prompt_version_is_logged_in_trace_and_metrics() -> None:
    tracer, metrics = FakeTracer(), FakeMetrics()
    result = _run(
        _gateway(FakeProvider(), tracer=tracer, metrics=metrics).complete(
            SessionBudget(uuid4()), PROMPT, "cough"
        )
    )
    assert result.prompt_id == "smoke.v1"
    assert tracer.records[0].prompt_id == "smoke.v1"
    assert metrics.updates[-1].prompt_version == "smoke.v1"
    assert metrics.updates[-1].rules_version == "3"


def test_cost_in_rupees_is_usd_cost_times_rate() -> None:
    result = _run(_gateway(FakeProvider()).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert result.cost_usd == 0.001
    assert result.cost_inr == pytest.approx(0.085)


@pytest.mark.parametrize("model", [PRIMARY_MODEL, FALLBACK_MODEL])
def test_litellm_prices_both_models_offline(model: str) -> None:
    # LiteLLM's mock_response never contacts the provider; the price comes from the bundled map.
    gateway = Gateway(
        SETTINGS,
        completion_fn=functools.partial(litellm.acompletion, mock_response="OK"),
        rules_version="3",
    )
    result = _run(gateway.complete(SessionBudget(uuid4()), PROMPT, "x", models=[model]))
    assert result.cost_known is True
    assert result.cost_usd > 0
    assert result.cost_inr == pytest.approx(result.cost_usd * 85.0, abs=1e-6)


def test_tracing_failure_does_not_break_the_call() -> None:
    result = _run(
        _gateway(FakeProvider(), tracer=FakeTracer(fail=True)).complete(
            SessionBudget(uuid4()), PROMPT, "x"
        )
    )
    assert result.text == "OK" and result.trace_id is None


def test_metrics_failure_does_not_break_the_call() -> None:
    result = _run(
        _gateway(FakeProvider(), metrics=FakeMetrics(fail=True)).complete(
            SessionBudget(uuid4()), PROMPT, "x"
        )
    )
    assert result.text == "OK"


# ---- Langfuse client configuration ----------------------------------------------------------


class FakeLangfuse:
    instances: list["FakeLangfuse"] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.observations: list[dict[str, Any]] = []
        FakeLangfuse.instances.append(self)

    @staticmethod
    def create_trace_id() -> str:
        return "a" * 32

    def start_observation(self, **kwargs: Any) -> Any:
        self.observations.append(kwargs)
        return SimpleNamespace(end=lambda: None)


def test_langfuse_host_is_passed_explicitly_from_langfuse_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://langfuse.example.test/")
    tracer = LangfuseTracer(LangfuseSettings.from_env(), factory=FakeLangfuse)
    client = FakeLangfuse.instances[-1]
    assert client.kwargs["base_url"] == "https://langfuse.example.test"
    assert "host" not in client.kwargs
    assert tracer is not None


def test_langfuse_observation_carries_cost_in_rupees_and_prompt_version() -> None:
    settings = LangfuseSettings("pk", "sk", "https://langfuse.example.test")
    tracer = LangfuseTracer(settings, factory=FakeLangfuse)
    record = TraceRecord(
        session_id="s-1",
        prompt_id="smoke.v1",
        model=PRIMARY_MODEL,
        attempts=(PRIMARY_MODEL,),
        messages=({"role": "user", "content": "[NAME] has a cough"},),
        output="OK",
        tokens_in=20,
        tokens_out=3,
        cost_usd=0.0001,
        cost_inr=0.0085,
        latency_ms=420,
        fallback_used=False,
        redacted_entities=("PERSON",),
    )
    assert tracer.record(record) == "a" * 32
    observation = FakeLangfuse.instances[-1].observations[-1]
    assert observation["as_type"] == "generation"
    assert observation["version"] == "smoke.v1"
    assert observation["cost_details"] == {"total": 0.0001}
    assert observation["metadata"]["cost_inr"] == "0.008500"
    assert observation["metadata"]["prompt_version"] == "smoke.v1"


# ---- empty replies and provider parameters --------------------------------------------------


def test_empty_reply_goes_to_the_fallback_and_its_billed_usage_is_kept() -> None:
    provider = FakeProvider("empty", "ok")
    metrics = FakeMetrics()
    session = SessionBudget(uuid4())
    result = _run(_gateway(provider, metrics=metrics).complete(session, PROMPT, "cough"))
    assert result.text == "OK"
    assert provider.models == [PRIMARY_MODEL, FALLBACK_MODEL]
    update = metrics.updates[-1]
    assert (update.llm_calls, update.tokens_in, update.tokens_out) == (2, 69, 20)
    assert update.cost_inr == pytest.approx(0.17)  # two billed replies at $0.001 each
    assert session.tokens == 89


def test_empty_replies_from_both_models_raise_llm_unavailable() -> None:
    provider = FakeProvider("empty", "empty")
    metrics = FakeMetrics()
    with pytest.raises(LLMUnavailable):
        _run(_gateway(provider, metrics=metrics).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert provider.models == [PRIMARY_MODEL, FALLBACK_MODEL]
    assert metrics.updates[-1].tokens_out == 34


def test_each_provider_gets_its_thinking_turned_off() -> None:
    provider = FakeProvider(RuntimeError("down"), "ok")
    _run(_gateway(provider).complete(SessionBudget(uuid4()), PROMPT, "cough"))
    claude, luna = provider.calls
    assert claude["thinking"] == {"type": "disabled"} and "reasoning_effort" not in claude
    assert luna["reasoning_effort"] == "none" and "thinking" not in luna
    gemini = FakeProvider()
    settings = LLMSettings(gemini_api_key="g-test", usd_inr_rate=85.0, primary_model=GEMINI_MODEL)
    _run(_gateway(gemini, settings=settings).complete(SessionBudget(uuid4()), PROMPT, "x"))
    assert gemini.calls[0]["reasoning_effort"] == "none"


def test_a_missing_key_for_a_configured_model_is_an_error() -> None:
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        LLMSettings(anthropic_api_key="a", usd_inr_rate=85.0).api_key_for(FALLBACK_MODEL)


def test_a_reply_the_validator_rejects_counts_as_a_failed_attempt() -> None:
    provider = FakeProvider()  # every reply is "OK"
    seen: list[str] = []

    def validate(raw: str) -> str:
        seen.append(raw)
        if len(seen) < 2:
            raise ValueError("not the fixed schema")
        return raw.lower()

    metrics = FakeMetrics()
    result = _run(
        _gateway(provider, metrics=metrics).complete(
            SessionBudget(uuid4()), PROMPT, "cough", validate=validate
        )
    )
    assert provider.models == [PRIMARY_MODEL, FALLBACK_MODEL]  # no retry on the same model
    assert result.parsed == "ok" and result.fallback_used is True
    assert metrics.updates[-1].llm_calls == 2 and metrics.updates[-1].tokens_in == 40


def test_all_replies_rejected_raises_llm_unavailable() -> None:
    def reject(raw: str) -> str:
        raise ValueError("diagnosis-like text")

    with pytest.raises(LLMUnavailable):
        _run(
            _gateway(FakeProvider()).complete(SessionBudget(uuid4()), PROMPT, "x", validate=reject)
        )


def test_temperature_goes_only_to_models_that_accept_it() -> None:
    provider = FakeProvider("ok", "ok", "ok")
    budget = SessionBudget(uuid4())
    gw = _gateway(provider)
    _run(gw.complete(budget, PROMPT, "knee pain", temperature=0, models=[FALLBACK_MODEL]))
    _run(gw.complete(budget, PROMPT, "knee pain", temperature=0, models=[PRIMARY_MODEL]))
    _run(gw.complete(budget, PROMPT, "knee pain", models=[FALLBACK_MODEL]))
    assert provider.calls[0]["temperature"] == 0  # GPT-6 Luna accepts it
    assert "temperature" not in provider.calls[1]  # Claude Haiku 5.5: default sampling only
    assert "temperature" not in provider.calls[2]
