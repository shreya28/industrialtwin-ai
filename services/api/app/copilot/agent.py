"""The copilot's answer loop.

``answer`` runs the language model with the tools, or the grounded planner when no model
can be used, and returns everything the conversation stores: the text, the records it was
built from, the tool calls, any chart and confirmable actions, warnings, and usage.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.copilot import prompts
from app.copilot.llm import LLMError, LLMProvider, Usage, estimate_cost, parse_prices
from app.copilot.planner import answer_grounded
from app.copilot.tools import TOOLS, Source, ToolContext, ToolError, ToolRun, run_tool, text
from app.core.config import Settings
from app.models.copilot import AnswerMode, CopilotUsage

logger = logging.getLogger(__name__)

# Identifiers an answer may quote; each must appear in some tool result.
_REF = re.compile(r"\b(?:INC|WO|AR)-\d{1,9}\b")
_TAG = re.compile(r"\b[A-Z]{2,6}-[A-Z0-9]{1,8}\b")


class RateLimitedError(Exception):
    def __init__(self, retry_after_s: int) -> None:
        super().__init__("rate limited")
        self.retry_after_s = retry_after_s


# Reasons for answering from records alone that are not failures: no model is configured,
# or the daily token budget is used up. They are not counted as errors in usage.
FALLBACK_REASONS = ("not_configured", "budget")


@dataclass
class Answer:
    text: str
    mode: AnswerMode
    runs: list[ToolRun] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    model: str | None = None
    usage: Usage = field(default_factory=Usage)
    llm_calls: int = 0
    latency_ms: int = 0
    error_kind: str | None = None

    @property
    def sources(self) -> list[dict[str, Any]]:
        seen: dict[tuple[str, str], Source] = {}
        for run in self.runs:
            if run.ok and run.output:
                for s in run.output.sources:
                    seen.setdefault(s.key(), s)
        return [s.as_dict() for s in list(seen.values())[:60]]

    @property
    def site_ids(self) -> list[str]:
        ids: set[str] = set()
        for run in self.runs:
            if run.ok and run.output:
                ids |= run.output.site_ids
        return sorted(ids)

    @property
    def chart(self) -> dict[str, Any] | None:
        charts = [r.output.chart for r in self.runs if r.ok and r.output and r.output.chart]
        return charts[-1] if charts else None

    @property
    def actions(self) -> list[dict[str, Any]]:
        return [r.output.action for r in self.runs if r.ok and r.output and r.output.action][-3:]

    @property
    def tool_records(self) -> list[dict[str, Any]]:
        return [r.record() for r in self.runs]


# --- limits --------------------------------------------------------------------------------


async def check_limits(session: AsyncSession, settings: Settings, user_id: Any) -> bool:
    """Raise RateLimited when the user sent too many requests in the last minute. Return
    False when the daily token budget is spent (answer in grounded mode), True otherwise."""
    now = datetime.now(UTC)
    recent = await session.scalar(
        select(func.count())
        .select_from(CopilotUsage)
        .where(
            CopilotUsage.user_id == user_id,
            CopilotUsage.created_at > now - timedelta(minutes=1),
            CopilotUsage.kind != "title",
        )
    )
    if (recent or 0) >= settings.copilot_requests_per_minute:
        raise RateLimitedError(60)
    used = await session.scalar(
        select(
            func.coalesce(
                func.sum(
                    CopilotUsage.input_tokens
                    + CopilotUsage.output_tokens
                    + CopilotUsage.cache_read_tokens
                    + CopilotUsage.cache_write_tokens
                ),
                0,
            )
        ).where(
            CopilotUsage.user_id == user_id,
            CopilotUsage.created_at > now - timedelta(days=1),
        )
    )
    return int(used or 0) < settings.copilot_daily_token_limit


def record_usage(
    session: AsyncSession,
    settings: Settings,
    *,
    kind: str,
    provider: str,
    organization_id: Any,
    user_id: Any,
    conversation_id: Any,
    answer: Answer,
) -> CopilotUsage:
    cost = (
        estimate_cost(parse_prices(settings.copilot_prices), answer.model, answer.usage)
        if answer.model and answer.llm_calls
        else (0.0 if not answer.llm_calls else None)
    )
    row = CopilotUsage(
        organization_id=organization_id,
        user_id=user_id,
        conversation_id=conversation_id,
        kind=kind,
        provider=provider if answer.llm_calls else "none",
        model=answer.model,
        mode=answer.mode,
        error_kind=answer.error_kind,
        input_tokens=answer.usage.input_tokens,
        output_tokens=answer.usage.output_tokens,
        cache_read_tokens=answer.usage.cache_read_tokens,
        cache_write_tokens=answer.usage.cache_write_tokens,
        cost_usd=cost,
        latency_ms=answer.latency_ms,
        llm_calls=answer.llm_calls,
        tool_calls=len(answer.runs),
    )
    session.add(row)
    logger.info(
        "copilot %s mode=%s model=%s llm_calls=%d tools=%d tokens=%d cost=%s %dms error=%s",
        kind,
        answer.mode.value,
        answer.model,
        answer.llm_calls,
        len(answer.runs),
        answer.usage.total,
        cost,
        answer.latency_ms,
        answer.error_kind,
    )
    return row


# --- grounding -----------------------------------------------------------------------------


def _known_identifiers(runs: list[ToolRun]) -> set[str]:
    known: set[str] = set()
    for run in runs:
        if run.ok and run.output:
            blob = str(run.output.data)
            known |= set(_REF.findall(blob)) | set(_TAG.findall(blob))
            known |= {s.label.split(" ")[0] for s in run.output.sources}
    return known


def grounding_warnings(
    answer_text: str, runs: list[ToolRun], ctx_tags: set[str], question: str = ""
) -> list[str]:
    """Flag record identifiers in the answer that no tool returned (a likely invention).
    Identifiers the user typed are not flagged: the answer may say they were not found."""
    known = _known_identifiers(runs) | set(_REF.findall(question)) | set(_TAG.findall(question))
    mentioned = set(_REF.findall(answer_text))
    # Only treat tag-like words as machine references when they look like the fleet's tags.
    prefixes = {t.split("-")[0] for t in ctx_tags}
    mentioned |= {t for t in _TAG.findall(answer_text) if t.split("-")[0] in prefixes}
    unknown = sorted(mentioned - known)
    out = []
    if unknown:
        out.append(
            "The answer mentions " + ", ".join(unknown[:5]) + ", which none of the records "
            "consulted contain. Treat those references with caution."
        )
    return out


# --- the loop ------------------------------------------------------------------------------


def _history_messages(history: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Earlier turns as plain text (their tool results are not replayed; the model calls
    tools again for anything it needs, which also re-applies current permissions)."""
    messages: list[dict[str, Any]] = []
    for role, content in history[-12:]:
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages


async def _page_description(ctx: ToolContext, page: dict[str, str] | None) -> dict[str, str]:
    if not page:
        return {}
    out: dict[str, str] = {}
    if mid := page.get("machine_id"):
        m = await ctx.machine_by_id(mid)
        if m:
            out["machine"] = f"{m.tag} ({text(m.name, 60)})"
    if sid := page.get("site_id"):
        try:
            out["site"] = ctx.site_code_for(ctx.site(sid))
        except ToolError:
            logger.debug("page site %s is not accessible; not described", sid)
    for key in ("incident_id", "alert_id"):
        if value := page.get(key):
            out[key.removesuffix("_id")] = value
    if page.get("page"):
        out["page"] = text(page["page"], 40) or ""
    return out


async def _model_answer(
    ctx: ToolContext,
    provider: LLMProvider,
    settings: Settings,
    history: list[tuple[str, str]],
    question: str,
    page: dict[str, str] | None,
    answer: Answer,
) -> None:
    described = await _page_description(ctx, page)
    sites = sorted(f"{s.code} ({text(s.name, 40)})" for s in ctx.access.sites.values())
    system = prompts.SYSTEM + "\n\n" + prompts.context_note(ctx.now, described, sites)
    messages = _history_messages(history)
    messages.append({"role": "user", "content": question})
    if len(messages) > 1 and messages[-2]["role"] == "user":  # merge consecutive user turns
        last = messages.pop()
        messages[-1]["content"] += "\n\n" + last["content"]
    specs = [t.spec() for t in TOOLS.values()]
    tool_budget = settings.copilot_max_tool_calls
    while True:
        allow = tool_budget > 0
        completion = await provider.complete(
            model=settings.copilot_model,
            system=system,
            messages=messages,
            tools=specs,
            max_tokens=settings.copilot_max_tokens,
            effort=settings.copilot_effort,
            timeout_s=settings.copilot_timeout_s,
            allow_tools=allow,
        )
        answer.llm_calls += 1
        answer.usage.add(completion.usage)
        answer.model = completion.model
        if not completion.tool_calls or not allow:
            answer.text = completion.text
            if completion.stop_reason == "max_tokens":
                answer.warnings.append("The answer was cut off at the length limit.")
            return
        messages.append({"role": "assistant", "content": completion.content})
        results = []
        for call in completion.tool_calls:
            if tool_budget <= 0:
                content, is_error = '{"error":"tool budget for this question is used up"}', True
            else:
                tool_budget -= 1
                run = await run_tool(ctx, call.name, call.input)
                answer.runs.append(run)
                content, is_error = prompts.tool_result_text(run), not run.ok
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": content,
                    "is_error": is_error,
                }
            )
        messages.append({"role": "user", "content": results})


async def answer(
    ctx: ToolContext,
    provider: LLMProvider,
    settings: Settings,
    *,
    question: str,
    history: list[tuple[str, str]] | None = None,
    page: dict[str, str] | None = None,
    allow_model: bool = True,
) -> Answer:
    started = time.perf_counter()
    result = Answer(text="", mode=AnswerMode.MODEL)
    fallback_reason: str | None = None
    if not provider.configured():
        fallback_reason = "No language model is configured"
        result.error_kind = "not_configured"
    elif not allow_model:
        fallback_reason = "Your daily language-model budget is used up"
        result.error_kind = "budget"
    else:
        try:
            # The whole loop is bounded, not only each call.
            async with asyncio.timeout(settings.copilot_timeout_s * 3):
                await _model_answer(ctx, provider, settings, history or [], question, page, result)
            if not result.text.strip():
                raise LLMError("bad_request", "the model returned no answer")
        except (LLMError, TimeoutError) as exc:
            kind = exc.kind if isinstance(exc, LLMError) else "timeout"
            logger.warning("copilot model failed (%s); using grounded mode", kind)
            result.error_kind = kind
            fallback_reason = {
                "timeout": "The language model did not answer in time",
                "rate_limited": "The language-model provider is rate limiting requests",
                "refusal": "The language model declined this request",
            }.get(kind, "The language model is unavailable")
    if fallback_reason:
        plan, runs, rendered = await answer_grounded(ctx, question, page)
        result.mode = AnswerMode.GROUNDED
        result.runs.extend(runs)
        result.text = rendered
        result.warnings.insert(
            0,
            f"{fallback_reason}, so this answer lists the records found for the question "
            f"(matched as '{plan.intent.replace('_', ' ')}') without AI interpretation.",
        )
    else:
        tags = {m.tag for m in await ctx.machines()}
        result.warnings += grounding_warnings(result.text, result.runs, tags, question)
        if not result.runs:
            result.warnings.append("No records were consulted for this answer.")
    failed = [r for r in result.runs if not r.ok]
    if failed and all(not r.ok for r in result.runs) and result.mode is AnswerMode.GROUNDED:
        result.warnings.append("No data could be retrieved for this question.")
    result.latency_ms = int((time.perf_counter() - started) * 1000)
    return result


async def title_for(
    provider: LLMProvider, settings: Settings, question: str
) -> tuple[str, Usage | None, str | None]:
    """A short conversation title: by the fast model when available, else the question."""
    fallback = text(question, 80) or "New conversation"
    if not provider.configured():
        return fallback, None, None
    try:
        completion = await provider.complete(
            model=settings.copilot_fast_model,
            system=prompts.TITLE_SYSTEM,
            messages=[{"role": "user", "content": text(question, 500) or ""}],
            tools=[],
            max_tokens=40,
            effort="low",
            timeout_s=min(15.0, settings.copilot_timeout_s),
        )
    except LLMError:
        return fallback, None, None
    title = text(completion.text.strip().strip('"').splitlines()[0] if completion.text else "", 80)
    return title or fallback, completion.usage, completion.model
