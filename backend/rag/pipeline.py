"""Multi-turn query rewrite, gated hybrid retrieval, post-check, and SSE streaming pipeline."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from openai import AsyncOpenAI
from pydantic import BaseModel

from backend.config import Settings, get_settings
from backend.ingest.embedder import EmbeddingError
from backend.logger import log_event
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
    build_degraded_evidence_answer,
    build_no_coverage_message,
    build_out_of_scope_message,
    build_rewrite_messages,
    build_standard_card_answer,
    needs_rewrite,
    validate_generated_citations,
)
from backend.rag.retriever import HybridRetriever, KBNotIndexedError, RetrievalOutcome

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
    """Rewrite follow-up query only when needed; fall back cleanly on error or empty rewrite."""
    if not needs_rewrite(request.query, request.history):
        return RewriteEventData(
            original_query=request.query,
            rewritten_query=request.query,
            was_rewritten=False,
            fallback_reason="",
        )

    try:
        client = llm_client or _create_llm_client(cfg)
        messages = build_rewrite_messages(request.query, request.history)
        resp = await client.chat.completions.create(
            model=cfg.LLM_MODEL,
            messages=messages,  # type: ignore[arg-type]
            temperature=0.0,
            max_tokens=200,
            stream=False,
        )
        rewritten = (resp.choices[0].message.content or "").strip()
    except Exception:
        return RewriteEventData(
            original_query=request.query,
            rewritten_query=request.query,
            was_rewritten=False,
            fallback_reason="rewritten_invalid",
        )

    if not rewritten:
        return RewriteEventData(
            original_query=request.query,
            rewritten_query=request.query,
            was_rewritten=False,
            fallback_reason="rewritten_invalid",
        )

    return RewriteEventData(
        original_query=request.query,
        rewritten_query=rewritten,
        was_rewritten=(rewritten != request.query),
        fallback_reason="",
    )


async def stream_chat(
    request: ChatStreamRequest,
    *,
    settings: Settings | None = None,
    retriever: HybridRetriever | None = None,
    llm_client: AsyncOpenAI | None = None,
    mock_embedding: bool = False,
) -> AsyncIterator[str]:
    """Run V2 RAG pipeline and yield formatted SSE frames."""
    cfg = settings or get_settings()
    active_retriever = retriever or HybridRetriever(cfg)

    def error_frame(code: ErrorCode, message: str) -> str:
        return format_sse("error", ErrorEventData(code=code, message=message))

    try:
        active_retriever.ensure_indexed()

        log_event(
            "chat_request",
            settings=cfg,
            query=request.query,
            history_turns=len(request.history),
            doc_type=request.filters.doc_type,
            issuer=request.filters.issuer,
            top_k=request.top_k,
            min_cosine=request.min_cosine,
        )

        # 1. Smart rewrite gate + quality comparison fallback
        rewrite_event = await rewrite_query(request, cfg=cfg, llm_client=llm_client)

        if rewrite_event.was_rewritten:
            rewritten_outcome = active_retriever.retrieve_with_meta(
                rewrite_event.rewritten_query,
                filters=request.filters,
                top_k=request.top_k,
                min_cosine=request.min_cosine,
                mock_embedding=mock_embedding,
            )
            orig_outcome = active_retriever.retrieve_with_meta(
                request.query,
                filters=request.filters,
                top_k=request.top_k,
                min_cosine=request.min_cosine,
                mock_embedding=mock_embedding,
            )

            orig_has_exact = any(c.exact_match for c in orig_outcome.citations)
            rewritten_has_exact = any(
                c.exact_match for c in rewritten_outcome.citations
            )

            if rewritten_outcome.out_of_scope and not orig_outcome.out_of_scope:
                outcome = orig_outcome
                rewrite_event = RewriteEventData(
                    original_query=request.query,
                    rewritten_query=request.query,
                    was_rewritten=False,
                    fallback_reason="rewritten_invalid",
                )
            elif (
                (not rewritten_outcome.citations and orig_outcome.citations)
                or (orig_has_exact and not rewritten_has_exact)
                or (
                    orig_outcome.citations
                    and rewritten_outcome.top1_cosine < orig_outcome.top1_cosine - 0.10
                )
            ):
                outcome = orig_outcome
                rewrite_event = RewriteEventData(
                    original_query=request.query,
                    rewritten_query=request.query,
                    was_rewritten=False,
                    fallback_reason="rewritten_worse",
                )
            else:
                outcome = rewritten_outcome
        else:
            outcome = active_retriever.retrieve_with_meta(
                request.query,
                filters=request.filters,
                top_k=request.top_k,
                min_cosine=request.min_cosine,
                mock_embedding=mock_embedding,
            )

        yield format_sse("rewrite", rewrite_event)
        log_event(
            "chat_rewrite",
            settings=cfg,
            original_query=rewrite_event.original_query,
            rewritten_query=rewrite_event.rewritten_query,
            was_rewritten=rewrite_event.was_rewritten,
            fallback_reason=rewrite_event.fallback_reason,
        )

        # 2. Emit citations
        citations = outcome.citations
        yield format_sse("citations", CitationsEventData(citations=citations))
        log_event(
            "chat_retrieval",
            settings=cfg,
            citation_count=len(citations),
            top1_cosine=outcome.top1_cosine,
            out_of_scope=outcome.out_of_scope,
            out_of_scope_titles=outcome.out_of_scope_titles,
            exact_match_count=sum(1 for c in citations if c.exact_match),
        )

        # 3a. Out-of-Scope Gate refusal
        if outcome.out_of_scope:
            refusal_text = build_out_of_scope_message(
                outcome.out_of_scope_titles,
                active_retriever.list_indexed_regulations(),
            )
            yield format_sse("token", TokenEventData(delta=refusal_text))
            yield format_sse(
                "done",
                DoneEventData(
                    finish_reason="stop",
                    has_coverage=False,
                    citation_count=0,
                    confidence=0.0,
                    need_human=False,
                ),
            )
            return

        # 3b. No coverage refusal path
        if not citations:
            refusal_text = build_no_coverage_message(request.filters)
            yield format_sse("token", TokenEventData(delta=refusal_text))
            yield format_sse(
                "done",
                DoneEventData(
                    finish_reason="stop",
                    has_coverage=False,
                    citation_count=0,
                    confidence=0.0,
                    need_human=False,
                ),
            )
            return

        # 4. Deterministic Standard-Card Template when citations are strictly standards
        if all(c.doc_type == "standard" for c in citations):
            card_text = build_standard_card_answer(
                rewrite_event.rewritten_query, citations
            )
            yield format_sse("token", TokenEventData(delta=card_text))
            conf = round(min(1.0, max(0.75, outcome.top1_cosine)), 4)
            yield format_sse(
                "done",
                DoneEventData(
                    finish_reason="stop",
                    has_coverage=True,
                    citation_count=len(citations),
                    confidence=conf,
                    need_human=False,
                    degraded_llm=False,
                ),
            )
            log_event(
                "chat_done",
                settings=cfg,
                mode="standard_card",
                citation_count=len(citations),
                confidence=conf,
            )
            return

        # 5. Streaming compliance answer via DeepSeek (with graceful degradation)
        messages = build_chat_messages(
            rewrite_event.rewritten_query,
            citations,
            request.history,
        )

        answer_parts: list[str] = []
        finish_reason = "stop"
        degraded_llm = False

        try:
            client = llm_client or _create_llm_client(cfg)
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
                    answer_parts.append(delta_content)
                    yield format_sse("token", TokenEventData(delta=delta_content))
        except Exception as exc:
            degraded_llm = True
            finish_reason = "degraded"
            log_event("chat_llm_degraded", settings=cfg, error=str(exc))
            degraded_text = build_degraded_evidence_answer(
                citations,
                already_started=bool(answer_parts),
            )
            answer_parts.append(degraded_text)
            yield format_sse("token", TokenEventData(delta=degraded_text))

        # 6. Post-generation citation audit
        full_answer = "".join(answer_parts)
        invalid_refs = validate_generated_citations(full_answer, citations)
        if invalid_refs:
            log_event(
                "invalid_citations_detected",
                settings=cfg,
                query=request.query,
                invalid_citations=invalid_refs,
            )

        has_exact = any(c.exact_match for c in citations)
        if has_exact:
            confidence = round(max(0.92, min(1.0, outcome.top1_cosine + 0.15)), 4)
        else:
            confidence = round(min(1.0, max(0.0, outcome.top1_cosine)), 4)

        need_human = bool(
            degraded_llm
            or invalid_refs
            or (not has_exact and outcome.top1_cosine < 0.35)
        )

        yield format_sse(
            "done",
            DoneEventData(
                finish_reason=finish_reason,
                has_coverage=True,
                citation_count=len(citations),
                confidence=confidence,
                need_human=need_human,
                invalid_citations_removed=invalid_refs,
                degraded_llm=degraded_llm,
            ),
        )
        log_event(
            "chat_done",
            settings=cfg,
            finish_reason=finish_reason,
            citation_count=len(citations),
            confidence=confidence,
            need_human=need_human,
            degraded_llm=degraded_llm,
            invalid_citations_removed=invalid_refs,
        )

    except KBNotIndexedError as exc:
        log_event("chat_error", settings=cfg, code="KB_NOT_INDEXED", message=str(exc))
        yield error_frame("KB_NOT_INDEXED", str(exc))
    except EmbeddingError as exc:
        log_event("chat_error", settings=cfg, code="EMBEDDING_ERROR", message=str(exc))
        yield error_frame("EMBEDDING_ERROR", str(exc))
    except LLMError as exc:
        log_event("chat_error", settings=cfg, code="LLM_ERROR", message=str(exc))
        yield error_frame("LLM_ERROR", str(exc))
    except Exception as exc:
        log_event("chat_error", settings=cfg, code="INTERNAL_ERROR", message=str(exc))
        yield error_frame("INTERNAL_ERROR", f"服务内部错误: {exc}")
