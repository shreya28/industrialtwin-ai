"""Provider-independent language-model service.

The rest of the copilot talks to ``LLMProvider``: one ``complete`` call that takes a system
prompt, messages and tool specs and returns normalised text, tool calls and token usage.
``AnthropicProvider`` implements it with the official Anthropic SDK; another provider only
has to implement the same method. Messages use the Messages API content-block shape
(``text``, ``tool_use``, ``tool_result``), which an adapter for another provider translates.

Credentials come only from the environment (``ANTHROPIC_API_KEY``); nothing is hardcoded and
the key never leaves the SDK client. Failures are mapped to ``LLMError`` kinds so the caller
can fall back to grounded mode instead of failing the request.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.core.config import Settings
from app.core.observability import LLM_LATENCY, LLM_REQUESTS, LLM_TOKENS

logger = logging.getLogger(__name__)

ErrorKind = Literal[
    "not_configured", "timeout", "rate_limited", "unavailable", "auth", "bad_request", "refusal"
]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class LLMError(Exception):
    def __init__(self, kind: ErrorKind, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    model: str
    usage: Usage
    latency_ms: int
    # The assistant turn exactly as returned, to append to the next request unchanged
    # (thinking blocks included: they must be passed back as they came).
    content: list[dict[str, Any]] = field(default_factory=list)


class LLMProvider(Protocol):
    name: str

    def configured(self) -> bool: ...

    async def complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        max_tokens: int,
        effort: Effort,
        timeout_s: float,
        allow_tools: bool = True,
    ) -> Completion: ...


class NoProvider:
    """Copilot without a language model: everything runs in grounded fallback mode."""

    name = "none"

    def configured(self) -> bool:
        return False

    async def complete(self, **_: Any) -> Completion:
        raise LLMError("not_configured", "no language-model provider is configured")


class AnthropicProvider:
    name = "anthropic"
    # Server-side refusal fallback (opt-in): if the model declines on policy grounds, the API
    # re-runs the request on a fallback model it chooses, inside the same call.
    BETAS = ("server-side-fallback-2026-07-01",)

    def __init__(self, api_key: str | None) -> None:
        self._api_key = api_key
        self._client: Any = None

    def configured(self) -> bool:
        return bool(self._api_key)

    def _sdk(self) -> Any:
        if self._client is None:
            import anthropic

            # One retry for transient errors; the copilot's own timeout bounds the total.
            self._client = anthropic.AsyncAnthropic(api_key=self._api_key, max_retries=1)
        return self._client

    async def complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        max_tokens: int,
        effort: Effort,
        timeout_s: float,
        allow_tools: bool = True,
    ) -> Completion:
        """One model call, with its outcome, latency and token use recorded as metrics."""
        started = time.perf_counter()
        try:
            completion = await self._complete(
                model=model,
                system=system,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                effort=effort,
                timeout_s=timeout_s,
                allow_tools=allow_tools,
            )
        except LLMError as exc:
            LLM_REQUESTS.labels(model, exc.kind).inc()
            raise
        except Exception:
            LLM_REQUESTS.labels(model, "error").inc()
            raise
        finally:
            LLM_LATENCY.labels(model).observe(time.perf_counter() - started)
        LLM_REQUESTS.labels(model, "ok").inc()
        u = completion.usage
        for kind, count in (
            ("input", u.input_tokens),
            ("output", u.output_tokens),
            ("cache_read", u.cache_read_tokens),
            ("cache_write", u.cache_write_tokens),
        ):
            if count:
                LLM_TOKENS.labels(model, kind).inc(count)
        return completion

    async def _complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        max_tokens: int,
        effort: Effort,
        timeout_s: float,
        allow_tools: bool = True,
    ) -> Completion:
        if not self._api_key:
            raise LLMError("not_configured", "ANTHROPIC_API_KEY is not set")
        import anthropic

        params: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
            "output_config": {"effort": effort},
            # Tools and the system prompt are stable, so the prefix is cached across turns.
            "cache_control": {"type": "ephemeral"},
            "betas": list(self.BETAS),
            "fallbacks": "default",
            "timeout": timeout_s,
        }
        if tools:
            params["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in tools
            ]
            if not allow_tools:  # tools stay defined (history has tool calls) but unusable
                params["tool_choice"] = {"type": "none"}
        started = time.perf_counter()
        try:
            response = await self._sdk().beta.messages.create(**params)
        except anthropic.APITimeoutError as exc:
            raise LLMError("timeout", "the model did not answer in time") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("rate_limited", "the provider is rate limiting requests") from exc
        except anthropic.AuthenticationError as exc:
            raise LLMError("auth", "the API key was rejected") from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError("auth", "the API key may not use this model") from exc
        except anthropic.BadRequestError as exc:
            raise LLMError("bad_request", _safe_message(exc)) from exc
        except anthropic.NotFoundError as exc:
            raise LLMError("bad_request", f"model {model!r} not found") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError("unavailable", f"provider error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("unavailable", "could not reach the provider") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            raise LLMError("refusal", "the model declined this request")
        u = response.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        texts: list[str] = []
        calls: list[ToolCall] = []
        for block in response.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(block.id, block.name, dict(block.input or {})))
        return Completion(
            text="\n".join(t for t in texts if t).strip(),
            tool_calls=calls,
            stop_reason=str(response.stop_reason),
            model=response.model,
            usage=usage,
            latency_ms=latency_ms,
            content=[b.to_dict() for b in response.content],
        )


def _safe_message(exc: Exception) -> str:
    """Provider error text without request echoes (it can quote prompt content)."""
    message = getattr(exc, "message", "") or str(exc)
    return message.split("\n", 1)[0][:200]


def make_provider(settings: Settings) -> LLMProvider:
    if not settings.copilot_enabled or settings.copilot_provider == "none":
        return NoProvider()
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
    return AnthropicProvider(key)


# --- cost estimate -----------------------------------------------------------------------


@dataclass(frozen=True)
class Price:
    input: float  # USD per million tokens
    output: float
    cache_read: float


def parse_prices(spec: str) -> dict[str, Price]:
    prices: dict[str, Price] = {}
    for item in spec.split(","):
        if "=" not in item:
            continue
        model, values = item.split("=", 1)
        try:
            parts = [float(v) for v in values.split("/")]
        except ValueError:
            logger.warning("Ignoring malformed COPILOT_PRICES entry for %s", model.strip())
            continue
        if len(parts) < 2:
            continue
        prices[model.strip()] = Price(parts[0], parts[1], parts[2] if len(parts) > 2 else parts[0])
    return prices


def estimate_cost(prices: dict[str, Price], model: str, usage: Usage) -> float | None:
    """Estimated USD from list prices, or None when the model has no configured price.

    Cache writes are priced at 1.25x input (5-minute cache). The served model is used, so a
    server-side fallback to another model is priced as that model."""
    price = prices.get(model)
    if price is None:
        return None
    total = (
        usage.input_tokens * price.input
        + usage.cache_write_tokens * price.input * 1.25
        + usage.cache_read_tokens * price.cache_read
        + usage.output_tokens * price.output
    )
    return round(total / 1_000_000, 6)
