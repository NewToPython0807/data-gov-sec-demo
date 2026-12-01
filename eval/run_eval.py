"""Evaluation CLI for Financial Data Governance & Data Security RAG V2.

Usage:
    python -m eval.run_eval [--with-llm] [--top-k 8] [--min-cosine 0.25] [--mock-embedding]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.config import REPO_ROOT, Settings, get_settings
from backend.models import ChatHistoryMessage, ChatStreamRequest, CitationItem
from backend.rag.pipeline import stream_chat
from backend.rag.retriever import HybridRetriever

EVAL_DIR = Path(__file__).resolve().parent
QUESTIONS_PATH = EVAL_DIR / "questions.jsonl"
DIALOG_PATH = EVAL_DIR / "dialog_rounds.jsonl"
STANDARD_REFUSAL_QUERY = "JR/T 0197 第5章具体怎么规定的？"

TZ_CST = timezone(timedelta(hours=8))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        items.append(json.loads(stripped))
    return items


def _parse_sse_frame(frame: str) -> tuple[str, dict[str, Any]]:
    event_name = ""
    data_lines: list[str] = []
    for raw_line in frame.splitlines():
        if raw_line.startswith("event:"):
            event_name = raw_line[len("event:") :].strip()
        elif raw_line.startswith("data:"):
            data_lines.append(raw_line[len("data:") :].strip())
    payload: dict[str, Any] = {}
    if data_lines:
        payload = json.loads("\n".join(data_lines))
    return event_name, payload


async def _run_stream_once(
    request: ChatStreamRequest,
    *,
    cfg: Settings,
    retriever: HybridRetriever,
    mock_embedding: bool = False,
) -> dict[str, Any]:
    rewrite_data: dict[str, Any] = {}
    citations: list[dict[str, Any]] = []
    tokens: list[str] = []
    done_data: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []

    async for frame in stream_chat(
        request,
        settings=cfg,
        retriever=retriever,
        mock_embedding=mock_embedding,
    ):
        event_name, payload = _parse_sse_frame(frame)
        if event_name == "rewrite":
            rewrite_data = payload
        elif event_name == "citations":
            citations = list(payload.get("citations", []))
        elif event_name == "token":
            tokens.append(str(payload.get("delta", "")))
        elif event_name == "done":
            done_data = payload
        elif event_name == "error":
            errors.append(payload)

    return {
        "rewrite": rewrite_data,
        "citations": citations,
        "answer": "".join(tokens),
        "done": done_data,
        "errors": errors,
    }


def _retrieve_outcome(
    retriever: HybridRetriever,
    query: str,
    *,
    top_k: int,
    min_cosine: float,
    mock_embedding: bool,
) -> dict[str, Any]:
    if hasattr(retriever, "retrieve_with_meta"):
        outcome = retriever.retrieve_with_meta(
            query,
            top_k=top_k,
            min_cosine=min_cosine,
            mock_embedding=mock_embedding,
        )
        return {
            "citations": list(outcome.citations),
            "top1_cosine": float(getattr(outcome, "top1_cosine", 0.0)),
            "out_of_scope": bool(getattr(outcome, "out_of_scope", False)),
            "out_of_scope_titles": list(getattr(outcome, "out_of_scope_titles", [])),
            "reason": str(getattr(outcome, "reason", "")),
        }

    citations = retriever.retrieve(query, mock_embedding=mock_embedding)
    top1_cos = float(getattr(citations[0], "cosine_score", 0.0)) if citations else 0.0
    return {
        "citations": citations,
        "top1_cosine": top1_cos,
        "out_of_scope": False,
        "out_of_scope_titles": [],
        "reason": "",
    }


def _evaluate_single_question(
    item: dict[str, Any],
    retriever: HybridRetriever,
    *,
    cfg: Settings,
    top_k: int,
    min_cosine: float,
    mock_embedding: bool,
    with_llm: bool,
) -> dict[str, Any]:
    qid = item["id"]
    qtype = item["type"]
    query = item["query"]

    outcome = _retrieve_outcome(
        retriever,
        query,
        top_k=top_k,
        min_cosine=min_cosine,
        mock_embedding=mock_embedding,
    )
    citations: list[CitationItem] = outcome["citations"]
    out_of_scope = outcome["out_of_scope"]

    passed = False
    exact_match_rank1 = False
    hit_rank: int | None = None
    reason = ""

    if qtype == "out_of_scope":
        passed = out_of_scope and len(citations) == 0
        if not passed:
            reason = (
                f"expected out_of_scope=True and 0 citations, got "
                f"out_of_scope={out_of_scope}, citations={len(citations)}"
            )
    elif qtype == "standard":
        expected_std = item["expect_standard_no"]
        for idx, c in enumerate(citations, start=1):
            if c.doc_type == "standard" and c.standard_no == expected_std:
                hit_rank = idx
                break
        passed = (not out_of_scope) and (hit_rank is not None)
        if not passed:
            got_stds = [c.standard_no or c.doc_id for c in citations[:3]]
            reason = f"expected standard {expected_std} in top-{top_k}, got {got_stds}"
    elif qtype == "regulation":
        expected_doc_id = item["doc_id"]
        anchors: list[str] = list(item.get("anchors", []))
        expect_exact = bool(item.get("expect_exact", False))
        expected_article = item.get("article_num")

        if expect_exact:
            if citations:
                top1 = citations[0]
                top1_art = getattr(top1, "article_num", 0)
                top1_exact = bool(getattr(top1, "exact_match", False))
                anchor_ok = all(
                    a in f"{top1.breadcrumb}\n{top1.excerpt}" for a in anchors
                )
                exact_match_rank1 = (
                    not out_of_scope
                    and top1.doc_id == expected_doc_id
                    and top1_art == expected_article
                    and top1_exact
                )
                passed = exact_match_rank1 and anchor_ok
                if exact_match_rank1:
                    hit_rank = 1
                if not passed:
                    reason = (
                        f"expected rank-1 exact match ({expected_doc_id} art={expected_article}), "
                        f"got doc={top1.doc_id} art={top1_art} exact={top1_exact}"
                    )
            else:
                reason = "no citations returned for exact article query"
        else:
            for idx, c in enumerate(citations, start=1):
                if c.doc_id == expected_doc_id:
                    haystack = f"{c.breadcrumb}\n{c.excerpt}"
                    if all(a in haystack for a in anchors):
                        hit_rank = idx
                        break
            passed = (not out_of_scope) and (hit_rank is not None)
            if not passed:
                got_docs = [(c.doc_id, c.article_no) for c in citations[:3]]
                reason = (
                    f"expected {expected_doc_id} with anchors {anchors} in top-{top_k}, "
                    f"got {got_docs}"
                )
    else:
        reason = f"unknown question type: {qtype}"

    result: dict[str, Any] = {
        "id": qid,
        "type": qtype,
        "query": query,
        "passed": passed,
        "out_of_scope": out_of_scope,
        "out_of_scope_titles": outcome["out_of_scope_titles"],
        "top1_cosine": round(outcome["top1_cosine"], 4),
        "hit_rank": hit_rank,
        "mrr": round(1.0 / hit_rank, 4) if hit_rank else 0.0,
        "exact_match_rank1": exact_match_rank1,
        "top3": [
            {
                "doc_id": c.doc_id,
                "doc_type": c.doc_type,
                "article_no": c.article_no,
                "article_num": getattr(c, "article_num", 0),
                "standard_no": c.standard_no,
                "exact_match": getattr(c, "exact_match", False),
                "cosine_score": getattr(c, "cosine_score", 0.0),
                "score": c.score,
            }
            for c in citations[:3]
        ],
        "reason": reason,
    }

    if with_llm:
        req = ChatStreamRequest(
            query=query,
            top_k=top_k,
            min_cosine=min_cosine,
        )
        sse = asyncio.run(
            _run_stream_once(
                req,
                cfg=cfg,
                retriever=retriever,
                mock_embedding=mock_embedding,
            )
        )
        result["llm"] = {
            "errors": sse["errors"],
            "done": sse["done"],
            "answer_preview": sse["answer"][:200],
        }
        if sse["errors"]:
            result["passed"] = False
            result["reason"] = f"LLM stream error: {sse['errors']}"
        elif qtype == "out_of_scope" and sse["done"].get("has_coverage", True):
            result["passed"] = False
            result["reason"] = "out_of_scope LLM stream reported has_coverage=True"

    return result


def _evaluate_dialog(
    rounds: list[dict[str, Any]],
    retriever: HybridRetriever,
    *,
    cfg: Settings,
    top_k: int,
    min_cosine: float,
    mock_embedding: bool,
    with_llm: bool,
) -> dict[str, Any]:
    history: list[ChatHistoryMessage] = []
    round_results: list[dict[str, Any]] = []
    prev_top1_doc_id = ""
    prev_top1_doc_name = ""
    r2_passed = False

    for rd in rounds:
        rnum = rd["round"]
        query = rd["query"]

        if with_llm:
            req = ChatStreamRequest(
                query=query,
                history=list(history),
                top_k=top_k,
                min_cosine=min_cosine,
            )
            sse = asyncio.run(
                _run_stream_once(
                    req,
                    cfg=cfg,
                    retriever=retriever,
                    mock_embedding=mock_embedding,
                )
            )
            citations_raw = sse["citations"]
            top1_doc_id = citations_raw[0]["doc_id"] if citations_raw else ""
            top1_doc_name = citations_raw[0]["doc_name"] if citations_raw else ""
            effective_query = sse["rewrite"].get("rewritten_query", query)
            top3 = [
                {
                    "doc_id": c["doc_id"],
                    "article_no": c.get("article_no", ""),
                    "score": c.get("score", 0.0),
                }
                for c in citations_raw[:3]
            ]
            history.append(ChatHistoryMessage(role="user", content=query))
            history.append(
                ChatHistoryMessage(role="assistant", content=sse["answer"][:800])
            )
            errors = sse["errors"]
        else:
            if "offline_query_template" in rd:
                effective_query = rd["offline_query_template"].format(
                    prev_top1_doc_name=prev_top1_doc_name or "银行保险机构数据安全管理办法"
                )
            else:
                effective_query = rd.get("offline_query", query)

            outcome = _retrieve_outcome(
                retriever,
                effective_query,
                top_k=top_k,
                min_cosine=min_cosine,
                mock_embedding=mock_embedding,
            )
            cits: list[CitationItem] = outcome["citations"]
            top1_doc_id = cits[0].doc_id if cits else ""
            top1_doc_name = cits[0].doc_name if cits else ""
            top3 = [
                {
                    "doc_id": c.doc_id,
                    "article_no": c.article_no,
                    "score": c.score,
                }
                for c in cits[:3]
            ]
            errors = []

        passed = True
        detail = ""
        if errors:
            passed = False
            detail = f"SSE errors: {errors}"
        elif rd.get("expect_non_empty") and not top3:
            passed = False
            detail = "expected non-empty retrieval results"
        elif "expect_top1_doc_ids" in rd:
            allowed = set(rd["expect_top1_doc_ids"])
            forbidden = set(rd.get("forbidden_top1_doc_ids", []))
            if top1_doc_id not in allowed or top1_doc_id in forbidden:
                passed = False
                detail = (
                    f"R{rnum} Top-1 doc_id={top1_doc_id!r}, expected one of {sorted(allowed)} "
                    f"(not {sorted(forbidden)})"
                )
        elif rd.get("expect_same_doc_as_prev"):
            if not prev_top1_doc_id or top1_doc_id != prev_top1_doc_id:
                passed = False
                detail = (
                    f"R{rnum} Top-1 doc_id={top1_doc_id!r}, expected prev Top-1 "
                    f"doc_id={prev_top1_doc_id!r}"
                )

        if rnum == 2:
            r2_passed = passed

        round_results.append(
            {
                "round": rnum,
                "id": rd["id"],
                "query": query,
                "effective_query": effective_query,
                "passed": passed,
                "top1_doc_id": top1_doc_id,
                "top1_doc_name": top1_doc_name,
                "top3": top3,
                "detail": detail,
            }
        )
        prev_top1_doc_id = top1_doc_id
        prev_top1_doc_name = top1_doc_name

    return {
        "r2_disambiguation_passed": r2_passed,
        "all_rounds_passed": all(r["passed"] for r in round_results),
        "rounds": round_results,
    }


def _evaluate_standard_refusal(
    retriever: HybridRetriever,
    *,
    cfg: Settings,
    top_k: int,
    min_cosine: float,
    mock_embedding: bool,
) -> dict[str, Any]:
    req = ChatStreamRequest(
        query=STANDARD_REFUSAL_QUERY,
        top_k=top_k,
        min_cosine=min_cosine,
    )
    sse = asyncio.run(
        _run_stream_once(
            req,
            cfg=cfg,
            retriever=retriever,
            mock_embedding=mock_embedding,
        )
    )
    citations = sse["citations"]
    answer = sse["answer"]
    errors = sse["errors"]
    done = sse["done"]

    only_standards = bool(citations) and all(
        c.get("doc_type") == "standard" for c in citations
    )
    has_jrt0197 = any(c.get("standard_no") == "JR/T 0197-2020" for c in citations)
    has_refusal_notice = ("全文未收录" in answer) or ("仅提供标准信息" in answer)
    passed = (
        not errors
        and only_standards
        and has_jrt0197
        and has_refusal_notice
        and not done.get("degraded_llm", False)
    )
    return {
        "query": STANDARD_REFUSAL_QUERY,
        "passed": passed,
        "only_standards": only_standards,
        "has_jrt0197": has_jrt0197,
        "has_refusal_notice": has_refusal_notice,
        "errors": errors,
        "done": done,
        "answer_preview": answer[:300],
    }


def run_evaluation(
    *,
    with_llm: bool = False,
    top_k: int = 8,
    min_cosine: float = 0.25,
    mock_embedding: bool = False,
    settings: Settings | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run full V2 evaluation suite and write summary to storage/logs/eval_summary.json."""
    cfg = settings or get_settings()
    retriever = HybridRetriever(cfg, top_k=top_k, min_vector_score=min_cosine)
    retriever.ensure_indexed()

    questions = _load_jsonl(QUESTIONS_PATH)
    dialog_rounds = _load_jsonl(DIALOG_PATH)

    question_results = [
        _evaluate_single_question(
            q,
            retriever,
            cfg=cfg,
            top_k=top_k,
            min_cosine=min_cosine,
            mock_embedding=mock_embedding,
            with_llm=with_llm,
        )
        for q in questions
    ]

    dialog_result = _evaluate_dialog(
        dialog_rounds,
        retriever,
        cfg=cfg,
        top_k=top_k,
        min_cosine=min_cosine,
        mock_embedding=mock_embedding,
        with_llm=with_llm,
    )

    standard_refusal_result = _evaluate_standard_refusal(
        retriever,
        cfg=cfg,
        top_k=top_k,
        min_cosine=min_cosine,
        mock_embedding=mock_embedding,
    )

    total_q = len(question_results)
    passed_q = sum(1 for r in question_results if r["passed"])
    hit_rate = passed_q / total_q if total_q else 0.0

    in_scope = [r for r in question_results if r["type"] != "out_of_scope"]
    in_scope_passed = sum(1 for r in in_scope if r["passed"])
    in_scope_hit_rate = in_scope_passed / len(in_scope) if in_scope else 0.0
    mrr_at_k = (
        sum(r["mrr"] for r in in_scope) / len(in_scope) if in_scope else 0.0
    )

    oos_results = [r for r in question_results if r["type"] == "out_of_scope"]
    oos_passed = sum(1 for r in oos_results if r["passed"])
    oos_total = len(oos_results)

    t01 = next((r for r in question_results if r["id"] == "T-01"), None)
    t01_exact_rank1 = bool(t01 and t01["exact_match_rank1"] and t01["passed"])

    banking_r2_passed = bool(dialog_result["r2_disambiguation_passed"])

    gate_passed = (
        hit_rate >= 0.85
        and oos_total == 2
        and oos_passed == 2
        and banking_r2_passed
        and t01_exact_rank1
    )

    summary = {
        "timestamp": datetime.now(TZ_CST).isoformat(),
        "with_llm": with_llm,
        "mock_embedding": mock_embedding,
        "top_k": top_k,
        "min_cosine": min_cosine,
        "metrics": {
            "total_questions": total_q,
            "passed_questions": passed_q,
            "hit_rate": round(hit_rate, 4),
            "in_scope_passed": in_scope_passed,
            "in_scope_total": len(in_scope),
            "in_scope_hit_rate": round(in_scope_hit_rate, 4),
            "mrr_at_k": round(mrr_at_k, 4),
            "out_of_scope_intercepted": f"{oos_passed}/{oos_total}",
            "out_of_scope_passed": oos_passed,
            "out_of_scope_total": oos_total,
            "t01_exact_rank1": t01_exact_rank1,
            "banking_r2_disambiguation": banking_r2_passed,
            "standard_refusal_passed": bool(standard_refusal_result["passed"]),
            "gate_passed": gate_passed,
        },
        "questions": question_results,
        "dialog_disambiguation": dialog_result,
        "standard_detail_refusal": standard_refusal_result,
    }

    log_dir = Path(cfg.STORAGE_DIR) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    report_path = log_dir / "eval_summary.json"
    report_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return (0 if gate_passed else 1), summary


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        prog="python -m eval.run_eval",
        description="Run V2 offline/live evaluation suite for Financial Data Governance RAG",
    )
    parser.add_argument(
        "--with-llm",
        action="store_true",
        help="Also run live DeepSeek LLM rewrite and SSE generation checks.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=8,
        help="Top-K citations to retrieve (default: 8).",
    )
    parser.add_argument(
        "--min-cosine",
        type=float,
        default=0.25,
        help="Minimum cosine similarity threshold (default: 0.25).",
    )
    parser.add_argument(
        "--mock-embedding",
        action="store_true",
        help="Use deterministic mock embeddings instead of configured embedder.",
    )
    args = parser.parse_args(argv)

    try:
        exit_code, summary = run_evaluation(
            with_llm=args.with_llm,
            top_k=args.top_k,
            min_cosine=args.min_cosine,
            mock_embedding=args.mock_embedding,
        )
    except Exception as exc:
        print(f"[eval] ERROR: {exc}", file=sys.stderr)
        return 1

    m = summary["metrics"]
    print("=== Financial Data Governance RAG V2 Evaluation ===")
    for q in summary["questions"]:
        status = "PASS" if q["passed"] else "FAIL"
        rank_info = f"rank={q['hit_rank']}" if q["hit_rank"] else "rank=-"
        print(
            f"  [{status}] {q['id']} ({q['type']}) {rank_info} cos={q['top1_cosine']} | {q['query']}"
        )
        if q["reason"]:
            print(f"         -> {q['reason']}")

    print("--- Dialog Disambiguation ---")
    for rd in summary["dialog_disambiguation"]["rounds"]:
        status = "PASS" if rd["passed"] else "FAIL"
        print(
            f"  [{status}] R{rd['round']} top1={rd['top1_doc_id']} | q={rd['effective_query']}"
        )
        if rd["detail"]:
            print(f"         -> {rd['detail']}")

    std_ref = summary["standard_detail_refusal"]
    std_status = "PASS" if std_ref["passed"] else "FAIL"
    print("--- Standard Detail Refusal ---")
    print(
        f"  [{std_status}] only_standards={std_ref['only_standards']} "
        f"jrt0197={std_ref['has_jrt0197']} refusal_notice={std_ref['has_refusal_notice']}"
    )

    print("--- Summary ---")
    print(
        f"  hit_rate={m['hit_rate']:.4f} ({m['passed_questions']}/{m['total_questions']}), "
        f"in_scope={m['in_scope_passed']}/{m['in_scope_total']}, "
        f"MRR@{summary['top_k']}={m['mrr_at_k']:.4f}, "
        f"OOS={m['out_of_scope_intercepted']}, "
        f"T-01_exact_rank1={m['t01_exact_rank1']}, "
        f"R2_banking={m['banking_r2_disambiguation']}, "
        f"gate_passed={m['gate_passed']}"
    )
    report_file = (Path(get_settings().STORAGE_DIR) / "logs" / "eval_summary.json").as_posix()
    print(f"  report_saved={report_file}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
