"""Hybrid Qdrant vector + rank_bm25/jieba retrieval with RRF fusion."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.ingest.embedder import embed_query
from backend.ingest.store import (
    COLLECTION_NAME,
    build_qdrant_filter,
    load_bm25_index,
    open_qdrant_client,
    tokenize_zh,
)
from backend.models import ChatFilters, CitationItem

DEFAULT_RRF_K = 60
DEFAULT_CANDIDATE_K = 20
DEFAULT_TOP_K = 8
MIN_VECTOR_SCORE_NO_BM25 = 0.25


class KBNotIndexedError(RuntimeError):
    """Raised when Qdrant collection or BM25 index is missing/empty."""


class HybridRetriever:
    """Performs hybrid Qdrant vector + BM25 lexical search with RRF fusion."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        rrf_k: int = DEFAULT_RRF_K,
        candidate_k: int = DEFAULT_CANDIDATE_K,
        top_k: int = DEFAULT_TOP_K,
        min_vector_score: float = MIN_VECTOR_SCORE_NO_BM25,
    ) -> None:
        self.settings = settings or get_settings()
        self.rrf_k = rrf_k
        self.candidate_k = candidate_k
        self.top_k = top_k
        self.min_vector_score = min_vector_score

    def ensure_indexed(self) -> dict[str, Any]:
        """Verify both BM25 index and Qdrant collection are populated, returning BM25 data."""
        bm25_data = load_bm25_index(self.settings.STORAGE_DIR)
        if not bm25_data or not bm25_data.get("payloads"):
            raise KBNotIndexedError(
                "知识库尚未完成向量与 BM25 索引构建，请先执行 python -m backend.ingest.run。"
            )

        qdrant_path = Path(self.settings.QDRANT_PATH)
        if not qdrant_path.exists():
            raise KBNotIndexedError(
                "Qdrant 向量目录不存在，请先执行 python -m backend.ingest.run。"
            )

        with open_qdrant_client(qdrant_path) as client:
            if not client.collection_exists(COLLECTION_NAME):
                raise KBNotIndexedError(
                    f"Qdrant 集合 '{COLLECTION_NAME}' 尚未创建，请先执行 python -m backend.ingest.run。"
                )
            count = client.count(collection_name=COLLECTION_NAME, exact=True).count
            if count == 0:
                raise KBNotIndexedError(
                    f"Qdrant 集合 '{COLLECTION_NAME}' 为空，请先执行 python -m backend.ingest.run。"
                )

        return bm25_data

    def _bm25_search(
        self,
        query: str,
        bm25_data: dict[str, Any],
        *,
        doc_type: str | None = None,
        issuer: str | None = None,
    ) -> list[tuple[dict[str, Any], float]]:
        """Score all chunks with BM25Okapi, filter by metadata, and return top-K positive hits."""
        query_tokens = tokenize_zh(query)
        if not query_tokens:
            return []

        bm25 = bm25_data["bm25"]
        payloads: list[dict[str, Any]] = bm25_data["payloads"]
        scores = bm25.get_scores(query_tokens)

        scored: list[tuple[dict[str, Any], float]] = []
        for payload, score in zip(payloads, scores):
            if doc_type and payload.get("doc_type") != doc_type:
                continue
            if issuer and payload.get("issuer") != issuer:
                continue
            f_score = float(score)
            if f_score > 0.0:
                scored.append((payload, f_score))

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[: self.candidate_k]

    def _vector_search(
        self,
        query: str,
        *,
        doc_type: str | None = None,
        issuer: str | None = None,
        mock_embedding: bool = False,
    ) -> list[tuple[dict[str, Any], float]]:
        """Embed query and retrieve top-K candidates from Qdrant local collection."""
        query_vec = embed_query(query, mock=mock_embedding, settings=self.settings)
        qdrant_filter = build_qdrant_filter(doc_type=doc_type, issuer=issuer)

        with open_qdrant_client(self.settings.QDRANT_PATH) as client:
            if hasattr(client, "query_points"):
                response = client.query_points(
                    collection_name=COLLECTION_NAME,
                    query=query_vec,
                    query_filter=qdrant_filter,
                    limit=self.candidate_k,
                    with_payload=True,
                )
                points = response.points
            else:
                points = client.search(
                    collection_name=COLLECTION_NAME,
                    query_vector=query_vec,
                    query_filter=qdrant_filter,
                    limit=self.candidate_k,
                    with_payload=True,
                )

        results: list[tuple[dict[str, Any], float]] = []
        for pt in points:
            if pt.payload:
                results.append((dict(pt.payload), float(pt.score)))
        return results

    def retrieve(
        self,
        query: str,
        *,
        filters: ChatFilters | None = None,
        mock_embedding: bool = False,
    ) -> list[CitationItem]:
        """Run hybrid vector + BM25 search and fuse rankings via RRF."""
        bm25_data = self.ensure_indexed()

        doc_type = filters.doc_type if filters else None
        issuer = filters.issuer if filters else None

        bm25_hits = self._bm25_search(query, bm25_data, doc_type=doc_type, issuer=issuer)
        vec_hits = self._vector_search(
            query,
            doc_type=doc_type,
            issuer=issuer,
            mock_embedding=mock_embedding,
        )

        bm25_score_map: dict[str, float] = {}
        vec_score_map: dict[str, float] = {}
        payload_map: dict[str, dict[str, Any]] = {}
        rrf_scores: dict[str, float] = {}

        for rank, (payload, score) in enumerate(vec_hits, start=1):
            cid = payload["chunk_id"]
            payload_map[cid] = payload
            vec_score_map[cid] = score
            if score >= 0.15:
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (self.rrf_k + rank)

        for rank, (payload, score) in enumerate(bm25_hits, start=1):
            cid = payload["chunk_id"]
            payload_map.setdefault(cid, payload)
            bm25_score_map[cid] = score
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (self.rrf_k + rank)

        # Coverage & relevance filtering:
        # Keep candidates that either had positive lexical (BM25) overlap OR high semantic similarity.
        qualified_ids = [
            cid
            for cid in rrf_scores
            if bm25_score_map.get(cid, 0.0) > 0.0
            or vec_score_map.get(cid, 0.0) >= self.min_vector_score
        ]

        if not qualified_ids:
            return []

        qualified_ids.sort(
            key=lambda cid: (
                rrf_scores[cid],
                bm25_score_map.get(cid, 0.0),
                vec_score_map.get(cid, 0.0),
            ),
            reverse=True,
        )

        citations: list[CitationItem] = []
        for idx, cid in enumerate(qualified_ids[: self.top_k], start=1):
            p = payload_map[cid]
            citations.append(
                CitationItem(
                    index=idx,
                    chunk_id=cid,
                    doc_type=p.get("doc_type", "regulation"),
                    doc_id=p.get("doc_id", ""),
                    doc_name=p.get("doc_name", ""),
                    doc_number=p.get("doc_number", ""),
                    issuer=p.get("issuer", ""),
                    category=p.get("category", ""),
                    effective_date=p.get("effective_date", ""),
                    status=p.get("status", ""),
                    breadcrumb=p.get("breadcrumb", ""),
                    article_no=p.get("article_no", ""),
                    excerpt=p.get("raw_excerpt", ""),
                    standard_no=p.get("standard_no", ""),
                    official_url=p.get("official_url", ""),
                    source_url=p.get("source_url", ""),
                    keywords=list(p.get("keywords", [])),
                    score=round(rrf_scores[cid], 6),
                )
            )
        return citations
