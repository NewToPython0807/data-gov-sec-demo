"""Multi-turn query rewrite, hybrid retrieval, and SSE streaming pipeline."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from openai import AsyncOpenAI
from pydantic import BaseModel

from backend.config import Settings, get_settings
from backend.ingest.embedder import EmbeddingError
from backend.models import (
    ChatStreamRequest,
    CitationsEventData,
    DoneEventData,
    ErrorCode,
    ErrorEventData,
    RewriteEventData,
    TokenEventData,
)
from backend.rag.prompts import (
    build_chat_messages,
    build_no_coverage_message,
    build_rewrite_messages,
)
from backend.rag.retriever import HybridRetriever, KBNotIndexedError

PLACEHOLDER_LLM_KEYS = {"", "your_deepseek_api_key_here", "changeme"}


class LLMError(RuntimeError):
    """Raised when LLM API key is missing or chat/rewrite request fails."""


def format_sse(event: str, data: BaseModel | dict[str, Any]) -> str:
    """Format a single SSE frame with single-line JSON payload."""
    payload = (
        data.model_dump_json()
        if isinstance(data, BaseModel)
        else json.dumps(data, ensure_ascii=False)
    )
    return f"event: {event}\ndata: {payload}\n\n"


def _create_llm_client(cfg: Settings) -> AsyncOpenAI:
    api_key = (cfg.LLM_API_KEY or "").strip()
    if api_key in PLACEHOLDER_LLM_KEYS:
        raise LLMError("LLM_API_KEY 未配置，请在 .env 中设置有效的 DeepSeek API Key。")
    return AsyncOpenAI(
        api_key=api_key,
        base_url=cfg.LLM_BASE_URL,
        timeout=60.0,
    )


async def rewrite_query(
    request: ChatStreamRequest,
    *,
    cfg: Settings,
    llm_client: AsyncOpenAI | None = None,
) -> RewriteEventData:
    """Rewrite follow-up query when history is non-empty; bypass LLM on single-turn."""
    if not request.history:
        return RewriteEventData(
            original_query=request.query,
            rewritten_query=request.query,
            was_rewritten=False,
        )

    client = llm_client or _create_llm_client(cfg)
    messages = build_rewrite_messages(request.query, request.history)
    try:
        resp = await client.chat.completions.create(
            model=cfg.LLM_MODEL,
            messages=messages,  # type: ignore[arg-type]
            temperature=0.0,
            max_tokens=200,
            stream=False,
        )
        rewritten = (resp.choices[0].message.content or "").strip()
    except Exception as exc:
        raise LLMError(f"多轮 Query 改写失败: {exc}") from exc

    if not rewritten:
        rewritten = request.query

    return RewriteEventData(
        original_query=request.query,
        rewritten_query=rewritten,
        was_rewritten=(rewritten != request.query),
    )


async def stream_chat(
    request: ChatStreamRequest,
    *,
    settings: Settings | None = None,
    retriever: HybridRetriever | None = None,
    llm_client: AsyncOpenAI | None = None,
    mock_embedding: bool = False,
) -> AsyncIterator[str]:
    """Run RAG pipeline and yield formatted SSE frames."""
    cfg = settings or get_settings()
    active_retriever = retriever or HybridRetriever(cfg)

    def error_frame(code: ErrorCode, message: str) -> str:
        return format_sse("error", ErrorEventData(code=code, message=message))

    try:
        # Fail fast if KB is not indexed before spending LLM tokens on rewrite.
        active_retriever.ensure_indexed()

        # 1. Multi-turn query rewrite (or passthrough if history is empty)
        rewrite_event = await rewrite_query(request, cfg=cfg, llm_client=llm_client)
        yield format_sse("rewrite", rewrite_event)

        # 2. Hybrid retrieval + RRF fusion
        citations = active_retriever.retrieve(
            rewrite_event.rewritten_query,
            filters=request.filters,
            mock_embedding=mock_embedding,
        )
        yield format_sse("citations", CitationsEventData(citations=citations))

        # 3. No coverage refusal path
        if not citations:
            refusal_text = build_no_coverage_message(request.filters)
            yield format_sse("token", TokenEventData(delta=refusal_text))
            yield format_sse(
                "done",
                DoneEventData(
                    finish_reason="stop",
                    has_coverage=False,
                    citation_count=0,
                ),
            )
            return

        # 4. Streaming compliance answer via DeepSeek
        client = llm_client or _create_llm_client(cfg)
        messages = build_chat_messages(
            rewrite_event.rewritten_query,
            citations,
            request.history,
        )

        finish_reason = "stop"
        try:
            stream = await client.chat.completions.create(
                model=cfg.LLM_MODEL,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
                stream=True,
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
                delta_content = getattr(choice.delta, "content", None)
                if delta_content:
                    yield format_sse("token", TokenEventData(delta=delta_content))
        except Exception as exc:
            raise LLMError(f"LLM 流式生成失败: {exc}") from exc

        yield format_sse(
            "done",
            DoneEventData(
                finish_reason=finish_reason,
                has_coverage=True,
                citation_count=len(citations),
            ),
        )

    except KBNotIndexedError as exc:
        yield error_frame("KB_NOT_INDEXED", str(exc))
    except EmbeddingError as exc:
        yield error_frame("EMBEDDING_ERROR", str(exc))
    except LLMError as exc:
        yield error_frame("LLM_ERROR", str(exc))
    except Exception as exc:
        yield error_frame("INTERNAL_ERROR", f"服务内部错误: {exc}")
