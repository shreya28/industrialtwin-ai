"""AI Copilot (milestone 10): conversations, grounded answers, diagnosis, maintenance help
and usage.

Every answer is built from allow-listed tools that call this API in-process as the caller
(see ``app/copilot/tools.py``), so a conversation can only ever contain what the user could
open in the interface. Conversations are private to their owner. When the history is read
again, an answer built from a site the user can no longer access is withheld.

Nothing here changes data outside the copilot's own tables: a work-order draft is returned
as an action, and the interface creates it through ``POST /work-orders`` only after the user
confirms it there.

Errors: 404 conversation or machine not visible · 429 too many copilot requests (with
``Retry-After``) · 422 invalid input.
"""

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import case, func, select

from app.api.access import Access, AccessDep, request_token
from app.api.deps import SessionDep
from app.auth.permissions import Permission
from app.copilot import agent
from app.copilot.agent import Answer, RateLimitedError
from app.copilot.diagnosis import diagnose
from app.copilot.llm import LLMProvider, make_provider
from app.copilot.tools import TOOLS, InternalApi, ToolContext, run_tool
from app.core.config import get_settings
from app.models.copilot import (
    AnswerMode,
    CopilotConversation,
    CopilotMessage,
    CopilotRole,
    CopilotUsage,
)
from app.schemas.copilot import (
    AskIn,
    ConversationCreate,
    ConversationOut,
    ConversationPatch,
    ConversationSummary,
    CopilotStatus,
    DiagnosisOut,
    ExchangeOut,
    MaintenanceOut,
    MessageOut,
    UsageBucket,
    UsageOut,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/copilot", tags=["copilot"])

DEFAULT_TITLE = "New conversation"
ERROR_TEXT = "The copilot could not answer this question. Try again."


def provider_for(request: Request) -> LLMProvider:
    """One provider per application (tests may set ``app.state.copilot_provider``)."""
    provider = getattr(request.app.state, "copilot_provider", None)
    if provider is None:
        provider = make_provider(get_settings())
        request.app.state.copilot_provider = provider
    return provider


@asynccontextmanager
async def tool_context(request: Request, access: Access) -> AsyncIterator[ToolContext]:
    token = request_token(request)
    if not token:  # current_access already required one; defensive
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required")
    api = InternalApi(request.app, token)
    try:
        yield ToolContext(api, access)
    finally:
        await api.aclose()


def _enabled() -> None:
    if not get_settings().copilot_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The copilot is disabled")


async def _limits(session: SessionDep, access: Access) -> bool:
    try:
        return await agent.check_limits(session, get_settings(), access.user.id)
    except RateLimitedError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many copilot requests; wait a minute and try again",
            headers={"Retry-After": str(exc.retry_after_s)},
        ) from exc


async def _tokens_today(session: SessionDep, user_id: uuid.UUID) -> int:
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
            CopilotUsage.created_at > datetime.now(UTC) - timedelta(days=1),
        )
    )
    return int(used or 0)


# --- status ---------------------------------------------------------------------------------


@router.get("/status", response_model=CopilotStatus)
async def copilot_status(request: Request, session: SessionDep, access: AccessDep) -> CopilotStatus:
    s = get_settings()
    provider = provider_for(request)
    configured = s.copilot_enabled and provider.configured()
    return CopilotStatus(
        enabled=s.copilot_enabled,
        provider=provider.name,
        configured=configured,
        mode="model" if configured else "grounded",
        model=s.copilot_model if configured else None,
        fast_model=s.copilot_fast_model if configured else None,
        server_side_fallback=configured and provider.name == "anthropic",
        requests_per_minute=s.copilot_requests_per_minute,
        daily_token_limit=s.copilot_daily_token_limit,
        tokens_used_today=await _tokens_today(session, access.user.id),
        max_tool_calls=s.copilot_max_tool_calls,
        tools=sorted(TOOLS),
    )


# --- conversations --------------------------------------------------------------------------


async def _owned(
    session: SessionDep, access: Access, conversation_id: uuid.UUID
) -> CopilotConversation:
    conv = await session.get(CopilotConversation, conversation_id)
    if (
        conv is None
        or conv.user_id != access.user.id
        or conv.organization_id != access.organization.id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conv


def _withheld(msg: CopilotMessage, access: Access) -> bool:
    visible = {str(s) for s in access.site_ids}
    return msg.role is CopilotRole.ASSISTANT and not set(msg.site_ids or []) <= visible


def message_out(msg: CopilotMessage, access: Access) -> MessageOut:
    if _withheld(msg, access):
        return MessageOut(
            id=msg.id,
            role=msg.role.value,
            created_at=msg.created_at,
            mode=msg.mode.value if msg.mode else None,
            content="This answer is hidden because it used data from a site you can no "
            "longer access.",
            sources=[],
            tool_calls=[],
            chart=None,
            actions=[],
            warnings=[],
            model=msg.model,
            error=None,
            withheld=True,
        )
    return MessageOut(
        id=msg.id,
        role=msg.role.value,
        content=msg.content,
        created_at=msg.created_at,
        mode=msg.mode.value if msg.mode else None,
        sources=msg.sources or [],
        tool_calls=msg.tool_calls or [],
        chart=msg.chart,
        actions=msg.actions or [],
        warnings=msg.warnings or [],
        model=msg.model,
        error=msg.error,
        site_ids=msg.site_ids or [],
    )


async def _summary(session: SessionDep, conv: CopilotConversation) -> ConversationSummary:
    count, last = (
        await session.execute(
            select(func.count(CopilotMessage.id), func.max(CopilotMessage.created_at)).where(
                CopilotMessage.conversation_id == conv.id
            )
        )
    ).one()
    return ConversationSummary(
        id=conv.id,
        title=conv.title,
        context=conv.context or {},
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=count,
        last_message_at=last,
    )


@router.get("/conversations", response_model=list[ConversationSummary])
async def list_conversations(
    session: SessionDep,
    access: AccessDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ConversationSummary]:
    counts = (
        select(
            CopilotMessage.conversation_id.label("cid"),
            func.count(CopilotMessage.id).label("n"),
            func.max(CopilotMessage.created_at).label("last"),
        )
        .group_by(CopilotMessage.conversation_id)
        .subquery()
    )
    query = (
        select(CopilotConversation, counts.c.n, counts.c.last)
        .outerjoin(counts, counts.c.cid == CopilotConversation.id)
        .where(
            CopilotConversation.user_id == access.user.id,
            CopilotConversation.organization_id == access.organization.id,
        )
        .order_by(CopilotConversation.updated_at.desc())
        .limit(limit)
    )
    if q:
        query = query.where(CopilotConversation.title.ilike(f"%{q.replace('%', '')}%"))
    rows = (await session.execute(query)).all()
    return [
        ConversationSummary(
            id=c.id,
            title=c.title,
            context=c.context or {},
            created_at=c.created_at,
            updated_at=c.updated_at,
            messages=n or 0,
            last_message_at=last,
        )
        for c, n, last in rows
    ]


@router.post("/conversations", response_model=ConversationSummary, status_code=201)
async def create_conversation(
    body: ConversationCreate, session: SessionDep, access: AccessDep
) -> ConversationSummary:
    _enabled()
    context = body.context.as_dict() if body.context else {}
    if (sid := context.get("site_id")) and uuid.UUID(sid) not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")
    conv = CopilotConversation(
        organization_id=access.organization.id,
        user_id=access.user.id,
        title=(body.title or DEFAULT_TITLE).strip() or DEFAULT_TITLE,
        context=context,
    )
    session.add(conv)
    await session.commit()
    await session.refresh(conv)
    return await _summary(session, conv)


async def _messages(session: SessionDep, conv: CopilotConversation) -> list[CopilotMessage]:
    return list(
        await session.scalars(
            select(CopilotMessage)
            .where(CopilotMessage.conversation_id == conv.id)
            .order_by(CopilotMessage.created_at, CopilotMessage.id)
        )
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> ConversationOut:
    conv = await _owned(session, access, conversation_id)
    msgs = await _messages(session, conv)
    summary = await _summary(session, conv)
    return ConversationOut(
        **summary.model_dump(), message_list=[message_out(m, access) for m in msgs]
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
async def rename_conversation(
    conversation_id: uuid.UUID, body: ConversationPatch, session: SessionDep, access: AccessDep
) -> ConversationSummary:
    conv = await _owned(session, access, conversation_id)
    conv.title = body.title.strip()
    await session.commit()
    await session.refresh(conv)
    return await _summary(session, conv)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> Response:
    conv = await _owned(session, access, conversation_id)
    await session.delete(conv)
    await session.commit()
    return Response(status_code=204)


# --- asking ---------------------------------------------------------------------------------


async def _answer(
    request: Request,
    session: SessionDep,
    access: Access,
    conv: CopilotConversation,
    question: str,
    page: dict[str, str],
    history: list[CopilotMessage],
) -> CopilotMessage:
    settings = get_settings()
    allow_model = await _limits(session, access)
    provider = provider_for(request)
    prior = [
        (m.role.value, m.content)
        for m in history
        if m.mode is not AnswerMode.ERROR and not _withheld(m, access)
    ]
    try:
        async with tool_context(request, access) as ctx:
            result = await agent.answer(
                ctx,
                provider,
                settings,
                question=question,
                history=prior,
                page=page or None,
                allow_model=allow_model,
            )
    except Exception:  # never lose the user's question to an unexpected failure
        logger.exception("copilot answer failed")
        result = Answer(text=ERROR_TEXT, mode=AnswerMode.ERROR, error_kind="internal")
    msg = CopilotMessage(
        conversation_id=conv.id,
        created_at=datetime.now(UTC),
        role=CopilotRole.ASSISTANT,
        content=result.text,
        mode=result.mode,
        sources=result.sources,
        tool_calls=result.tool_records,
        chart=result.chart,
        actions=result.actions,
        warnings=result.warnings,
        site_ids=result.site_ids,
        model=result.model,
        error=ERROR_TEXT if result.mode is AnswerMode.ERROR else None,
    )
    session.add(msg)
    agent.record_usage(
        session,
        settings,
        kind="chat",
        provider=provider.name,
        organization_id=access.organization.id,
        user_id=access.user.id,
        conversation_id=conv.id,
        answer=result,
    )
    if conv.title == DEFAULT_TITLE and not history:
        title, usage, model = await agent.title_for(provider, settings, question)
        conv.title = title
        if usage is not None:
            agent.record_usage(
                session,
                settings,
                kind="title",
                provider=provider.name,
                organization_id=access.organization.id,
                user_id=access.user.id,
                conversation_id=conv.id,
                answer=Answer(
                    text="", mode=AnswerMode.MODEL, model=model, usage=usage, llm_calls=1
                ),
            )
    conv.updated_at = datetime.now(UTC)
    return msg


@router.post("/conversations/{conversation_id}/messages", response_model=ExchangeOut)
async def ask(
    conversation_id: uuid.UUID,
    body: AskIn,
    request: Request,
    session: SessionDep,
    access: AccessDep,
) -> ExchangeOut:
    _enabled()
    conv = await _owned(session, access, conversation_id)
    history = await _messages(session, conv)
    question = body.content.strip()
    if not question:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ask a question")
    page = body.context.as_dict() if body.context else dict(conv.context or {})
    await _limits(session, access)  # refuse before storing anything when rate limited
    # Explicit times: both messages are written in one transaction, where now() is equal.
    user_msg = CopilotMessage(
        conversation_id=conv.id,
        role=CopilotRole.USER,
        content=question,
        created_at=datetime.now(UTC),
    )
    session.add(user_msg)
    await session.flush()
    reply = await _answer(request, session, access, conv, question, page, history)
    await session.commit()
    await session.refresh(user_msg)
    await session.refresh(reply)
    return ExchangeOut(
        conversation=await _summary(session, conv),
        user_message=message_out(user_msg, access),
        assistant_message=message_out(reply, access),
    )


@router.post("/conversations/{conversation_id}/retry", response_model=ExchangeOut)
async def retry(
    conversation_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> ExchangeOut:
    """Answer the last question again, replacing the answer after it."""
    _enabled()
    conv = await _owned(session, access, conversation_id)
    msgs = await _messages(session, conv)
    last_user = next(
        (i for i in range(len(msgs) - 1, -1, -1) if msgs[i].role is CopilotRole.USER), None
    )
    if last_user is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no question to retry")
    await _limits(session, access)
    for m in msgs[last_user + 1 :]:
        await session.delete(m)
    question = msgs[last_user]
    page = dict(conv.context or {})
    reply = await _answer(request, session, access, conv, question.content, page, msgs[:last_user])
    await session.commit()
    await session.refresh(reply)
    return ExchangeOut(
        conversation=await _summary(session, conv),
        user_message=message_out(question, access),
        assistant_message=message_out(reply, access),
    )


# --- diagnosis and maintenance --------------------------------------------------------------


@router.post("/machines/{machine_id}/diagnosis", response_model=DiagnosisOut)
async def machine_diagnosis(
    machine_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> DiagnosisOut:
    _enabled()
    allow_model = await _limits(session, access)
    provider = provider_for(request)
    async with tool_context(request, access) as ctx:
        if await ctx.machine_by_id(str(machine_id)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
        d, usage = await diagnose(
            ctx, provider, get_settings(), str(machine_id), allow_model=allow_model
        )
    agent.record_usage(
        session,
        get_settings(),
        kind="diagnosis",
        provider=provider.name,
        organization_id=access.organization.id,
        user_id=access.user.id,
        conversation_id=None,
        answer=usage,
    )
    await session.commit()
    return DiagnosisOut(
        **{
            k: getattr(d, k)
            for k in (
                "machine",
                "generated_at",
                "facts",
                "predictions",
                "unavailable",
                "freshness",
                "evidence_coverage",
                "coverage_reasons",
                "interpretation",
                "interpretation_note",
            )
        },
        mode="model" if d.interpretation else "grounded",
        sources=usage.sources,
    )


@router.get("/maintenance", response_model=MaintenanceOut)
async def maintenance_assistant(
    request: Request,
    access: AccessDep,
    site_id: uuid.UUID | None = None,
    machine_id: uuid.UUID | None = None,
) -> MaintenanceOut:
    """Recommended maintenance with its evidence beside the open work orders, so a user can
    see what is already planned before drafting anything."""
    _enabled()
    target: dict[str, Any] = {}
    if machine_id:
        target["machine"] = str(machine_id)
    elif site_id:
        target["site"] = str(site_id)
    async with tool_context(request, access) as ctx:
        if machine_id and await ctx.machine_by_id(str(machine_id)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
        if site_id and site_id not in access.sites:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")
        recs = await run_tool(ctx, "get_maintenance_recommendations", target)
        orders = await run_tool(ctx, "list_work_orders", {**target, "open": True, "limit": 50})
    unavailable = [f"{r.name}: {r.error}" for r in (recs, orders) if not r.ok]
    rdata = recs.output.data if recs.ok and recs.output else {"predictive": [], "operational": []}
    sources = []
    for r in (recs, orders):
        if r.ok and r.output:
            sources += [s.as_dict() for s in r.output.sources]
    return MaintenanceOut(
        predictive=rdata["predictive"],
        operational=rdata["operational"],
        open_work_orders=orders.output.data["work_orders"] if orders.ok and orders.output else [],
        can_create_work_orders=any(
            access.can(Permission.WORK_ORDERS_MANAGE, s) for s in access.site_ids
        ),
        sources=sources,
        unavailable=unavailable,
    )


@router.post("/maintenance/draft", response_model=dict[str, Any])
async def draft_work_order(
    body: dict[str, Any], request: Request, access: AccessDep
) -> dict[str, Any]:
    """Validate a work-order draft (for example from a recommendation) without creating it.
    The body takes the arguments of the ``propose_work_order`` tool."""
    _enabled()
    async with tool_context(request, access) as ctx:
        run = await run_tool(ctx, "propose_work_order", body)
    if not run.ok or run.output is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, run.error or "Invalid draft")
    assert run.output.action is not None
    return run.output.action


# --- usage ----------------------------------------------------------------------------------


@router.get("/usage", response_model=UsageOut)
async def usage(
    session: SessionDep,
    access: AccessDep,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    scope: Literal["me", "organization"] = "me",
) -> UsageOut:
    """Tokens, estimated cost, latency and errors. Organization-wide figures need
    ``org.manage``."""
    if scope == "organization":
        access.require(Permission.ORG_MANAGE)
        who = CopilotUsage.organization_id == access.organization.id
    else:
        who = CopilotUsage.user_id == access.user.id
    since = datetime.now(UTC) - timedelta(days=days)
    rows = (
        await session.execute(
            select(
                CopilotUsage.kind,
                CopilotUsage.mode,
                func.count(),
                func.sum(CopilotUsage.input_tokens),
                func.sum(CopilotUsage.output_tokens),
                func.sum(CopilotUsage.cache_read_tokens),
                func.sum(CopilotUsage.cache_write_tokens),
                func.sum(CopilotUsage.cost_usd),
                func.count(CopilotUsage.id).filter(
                    CopilotUsage.cost_usd.is_(None), CopilotUsage.llm_calls > 0
                ),
                func.avg(CopilotUsage.latency_ms),
                func.sum(
                    case(
                        (
                            CopilotUsage.error_kind.isnot(None)
                            & CopilotUsage.error_kind.notin_(agent.FALLBACK_REASONS),
                            1,
                        ),
                        else_=0,
                    )
                ),
            )
            .where(who, CopilotUsage.created_at > since)
            .group_by(CopilotUsage.kind, CopilotUsage.mode)
            .order_by(CopilotUsage.kind, CopilotUsage.mode)
        )
    ).all()
    buckets = []
    unpriced = 0
    for kind, mode, n, i, o, cr, cw, cost, missing, lat, errs in rows:
        unpriced += missing
        buckets.append(
            UsageBucket(
                kind=kind,
                mode=mode.value if hasattr(mode, "value") else str(mode),
                requests=n,
                input_tokens=i or 0,
                output_tokens=o or 0,
                cache_read_tokens=cr or 0,
                cache_write_tokens=cw or 0,
                cost_usd=round(cost, 4) if cost is not None else None,
                avg_latency_ms=int(lat or 0),
                errors=errs or 0,
            )
        )
    requests = sum(b.requests for b in buckets)
    costs = [b.cost_usd for b in buckets if b.cost_usd is not None]
    return UsageOut(
        scope=scope,
        days=days,
        requests=requests,
        tokens=sum(
            b.input_tokens + b.output_tokens + b.cache_read_tokens + b.cache_write_tokens
            for b in buckets
        ),
        cost_usd=round(sum(costs), 4) if costs else None,
        cost_note=(
            "Estimated from the configured list prices (COPILOT_PRICES), not an invoice."
            + (f" {unpriced} request(s) used a model with no configured price." if unpriced else "")
        ),
        errors=sum(b.errors for b in buckets),
        avg_latency_ms=int(sum(b.avg_latency_ms * b.requests for b in buckets) / requests)
        if requests
        else 0,
        by_kind=buckets,
        daily_token_limit=get_settings().copilot_daily_token_limit,
        tokens_used_today=await _tokens_today(session, access.user.id),
    )
