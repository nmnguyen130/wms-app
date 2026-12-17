import json
import time
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.ai.models import AIConversation, AIMessage
from app.modules.ai.providers import LLMMessage, get_ai_provider
from app.modules.ai.schemas import (
    ConversationCreateRequest,
    ConversationRead,
    CopilotSendMessageResponse,
    MessageRead,
)
from app.modules.ai.services.copilot_tools import allowed_tool_specs, execute_copilot_tool
from app.modules.ai.services.guardrails import (
    check_ai_rate_limit,
    check_token_budget,
    log_ai_usage,
    redact_sensitive_text,
)
from app.security.rbac import Principal

_SYSTEM_PROMPT = (
    "You are the WMS 2026 Operational Copilot. Answer concisely using ONLY verified data "
    "from your read-only warehouse tools. Never invent quantities, SKUs, or document codes. "
    "You cannot modify inventory directly; always guide users to the proper WMS workflow."
)


async def create_conversation(
    db: AsyncSession,
    warehouse_id: int,
    user_id: int,
    body: ConversationCreateRequest,
) -> ConversationRead:
    conv = AIConversation(
        warehouse_id=warehouse_id,
        user_id=user_id,
        title=(body.title or "Warehouse Copilot Session").strip(),
        status="ACTIVE",
    )
    db.add(conv)
    await db.flush()
    return ConversationRead.model_validate(conv)


async def list_conversations(
    db: AsyncSession, warehouse_id: int, user_id: int, params: PageParams
) -> Page[ConversationRead]:
    stmt = select(AIConversation).where(
        AIConversation.warehouse_id == warehouse_id,
        AIConversation.user_id == user_id,
        AIConversation.status == "ACTIVE",
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(AIConversation.updated_at.desc(), AIConversation.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ConversationRead.model_validate(r) for r in rows], total, params)


async def _get_owned_conversation(
    db: AsyncSession, warehouse_id: int, conversation_id: int, user_id: int
) -> AIConversation:
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.warehouse_id == warehouse_id,
                AIConversation.id == conversation_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        raise NotFoundError(f"Conversation {conversation_id} not found")
    if conv.user_id != user_id:
        raise ForbiddenError("Cannot access another user's conversation")
    return conv


async def list_messages(
    db: AsyncSession,
    warehouse_id: int,
    conversation_id: int,
    user_id: int,
    params: PageParams,
) -> Page[MessageRead]:
    await _get_owned_conversation(db, warehouse_id, conversation_id, user_id)
    stmt = select(AIMessage).where(
        AIMessage.warehouse_id == warehouse_id,
        AIMessage.conversation_id == conversation_id,
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(AIMessage.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([MessageRead.model_validate(r) for r in rows], total, params)


async def archive_conversation(
    db: AsyncSession, warehouse_id: int, conversation_id: int, user_id: int
) -> ConversationRead:
    conv = await _get_owned_conversation(db, warehouse_id, conversation_id, user_id)
    conv.status = "ARCHIVED"
    await db.flush()
    return ConversationRead.model_validate(conv)


async def _disabled_fallback_answer(
    db: AsyncSession, warehouse_id: int, principal: Principal, content: str
) -> tuple[str, list[dict[str, Any]]]:
    lower = content.lower()
    tool_trace: list[dict[str, Any]] = []
    allowed_names = {t.name for t in allowed_tool_specs(principal, warehouse_id)}

    if "exception" in lower and "get_open_exceptions" in allowed_names:
        res = await execute_copilot_tool(
            db, warehouse_id, principal, "get_open_exceptions", {"limit": 5}
        )
        tool_trace.append({"name": "get_open_exceptions", "args": {"limit": 5}})
        return (
            "LLM provider is currently disabled (`AI_PROVIDER=disabled`). "
            f"Deterministic lookup — Open exceptions: {json.dumps(res['exceptions'])}",
            tool_trace,
        )
    if (
        "work" in lower or "queue" in lower or "overdue" in lower
    ) and "get_work_queue_summary" in allowed_names:
        res = await execute_copilot_tool(db, warehouse_id, principal, "get_work_queue_summary", {})
        tool_trace.append({"name": "get_work_queue_summary", "args": {}})
        return (
            "LLM provider is currently disabled (`AI_PROVIDER=disabled`). "
            f"Deterministic lookup — Work queue: {json.dumps(res['summary'])}",
            tool_trace,
        )
    if ("expir" in lower or "lot" in lower) and "get_expiring_lots" in allowed_names:
        res = await execute_copilot_tool(
            db, warehouse_id, principal, "get_expiring_lots", {"within_days": 30}
        )
        tool_trace.append({"name": "get_expiring_lots", "args": {"within_days": 30}})
        return (
            "LLM provider is currently disabled (`AI_PROVIDER=disabled`). "
            f"Deterministic lookup — Expiring lots (30d): {json.dumps(res['lots'])}",
            tool_trace,
        )
    return (
        "LLM provider is currently disabled (`AI_PROVIDER=disabled`). "
        "Configure `AI_PROVIDER` and `AI_API_KEY` to enable conversational Copilot responses, "
        "or use the Pillar A analytics endpoints "
        "(`/forecasts/demand`, `/putaway/recommend`, `/anomalies/scan`, `/work/sla-risk`).",
        tool_trace,
    )


async def send_message(
    db: AsyncSession,
    warehouse_id: int,
    conversation_id: int,
    principal: Principal,
    content: str,
) -> CopilotSendMessageResponse:
    conv = await _get_owned_conversation(db, warehouse_id, conversation_id, principal.id)
    if conv.status != "ACTIVE":
        raise ConflictError("Cannot post to an archived conversation")

    await check_ai_rate_limit(warehouse_id, principal.id, "copilot", settings.AI_RATE_LIMIT_COPILOT)
    await check_token_budget(warehouse_id)

    user_msg = AIMessage(
        warehouse_id=warehouse_id,
        conversation_id=conversation_id,
        role="USER",
        content=redact_sensitive_text(content),
    )
    db.add(user_msg)
    await db.flush()

    provider = get_ai_provider()
    t0 = time.monotonic()

    if provider is None:
        answer_text, tool_trace = await _disabled_fallback_answer(
            db, warehouse_id, principal, content
        )
        latency = int((time.monotonic() - t0) * 1000)
        assistant_msg = AIMessage(
            warehouse_id=warehouse_id,
            conversation_id=conversation_id,
            role="ASSISTANT",
            content=answer_text,
            tool_calls=tool_trace or None,
            model="disabled",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=latency,
        )
        db.add(assistant_msg)
        await db.flush()
        await log_ai_usage(
            db,
            warehouse_id=warehouse_id,
            actor_id=principal.id,
            feature="COPILOT",
            provider="disabled",
            model="disabled",
            status="SUCCESS",
            latency_ms=latency,
        )
        return CopilotSendMessageResponse(
            user_message=MessageRead.model_validate(user_msg),
            assistant_message=MessageRead.model_validate(assistant_msg),
            fallback_mode=True,
        )

    history = (
        (
            await db.execute(
                select(AIMessage)
                .where(AIMessage.conversation_id == conversation_id)
                .order_by(AIMessage.id.desc())
                .limit(12)
            )
        )
        .scalars()
        .all()
    )
    llm_messages: list[LLMMessage] = [LLMMessage(role="system", content=_SYSTEM_PROMPT)]
    for h in reversed(history):
        if h.role == "USER":
            llm_messages.append(LLMMessage(role="user", content=h.content))
        elif h.role == "ASSISTANT":
            llm_messages.append(LLMMessage(role="assistant", content=h.content))

    tools = allowed_tool_specs(principal, warehouse_id)
    total_prompt = 0
    total_comp = 0
    tool_trace: list[dict[str, Any]] = []
    final_content = ""
    model_used = settings.AI_MODEL

    for _ in range(5):
        resp = await provider.complete(
            llm_messages,
            tools=tools or None,
            max_tokens=settings.AI_MAX_OUTPUT_TOKENS,
        )
        total_prompt += resp.prompt_tokens
        total_comp += resp.completion_tokens
        model_used = resp.model

        if not resp.tool_calls:
            final_content = resp.content
            break

        llm_messages.append(
            LLMMessage(role="assistant", content=resp.content, tool_calls=resp.tool_calls)
        )
        for tc in resp.tool_calls:
            t_tool = time.monotonic()
            try:
                result = await execute_copilot_tool(
                    db, warehouse_id, principal, tc.name, tc.arguments
                )
            except Exception as exc:
                result = {"error": str(exc)}
            dur = int((time.monotonic() - t_tool) * 1000)
            tool_trace.append({"name": tc.name, "args": tc.arguments, "duration_ms": dur})
            tool_json = json.dumps(result, default=str)
            db.add(
                AIMessage(
                    warehouse_id=warehouse_id,
                    conversation_id=conversation_id,
                    role="TOOL",
                    content=tool_json[:4000],
                    model=model_used,
                )
            )
            llm_messages.append(
                LLMMessage(
                    role="tool",
                    content=tool_json,
                    tool_call_id=tc.id,
                    tool_name=tc.name,
                )
            )
    else:
        final_content = "Reached maximum tool-call steps; please refine your question."

    latency = int((time.monotonic() - t0) * 1000)
    assistant_msg = AIMessage(
        warehouse_id=warehouse_id,
        conversation_id=conversation_id,
        role="ASSISTANT",
        content=final_content,
        tool_calls=tool_trace or None,
        model=model_used,
        prompt_tokens=total_prompt,
        completion_tokens=total_comp,
        latency_ms=latency,
    )
    db.add(assistant_msg)
    await db.flush()

    await log_ai_usage(
        db,
        warehouse_id=warehouse_id,
        actor_id=principal.id,
        feature="COPILOT",
        provider=provider.name,
        model=model_used,
        status="SUCCESS",
        prompt_tokens=total_prompt,
        completion_tokens=total_comp,
        latency_ms=latency,
    )
    return CopilotSendMessageResponse(
        user_message=MessageRead.model_validate(user_msg),
        assistant_message=MessageRead.model_validate(assistant_msg),
        fallback_mode=False,
    )


async def stream_copilot_events(result: CopilotSendMessageResponse) -> AsyncIterator[str]:
    """Emit SSE events for streaming clients."""
    if result.assistant_message.tool_calls:
        for tc in result.assistant_message.tool_calls:
            yield f"event: tool_call\ndata: {json.dumps(tc)}\n\n"
    text = result.assistant_message.content
    chunk_size = 40
    for i in range(0, len(text), chunk_size):
        chunk = text[i : i + chunk_size]
        yield f"event: token\ndata: {json.dumps({'text': chunk})}\n\n"
    done_payload = {
        "message_id": result.assistant_message.id,
        "fallback_mode": result.fallback_mode,
        "model": result.assistant_message.model,
    }
    yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
