"""Hybrid Qdrant vector + rank_bm25/jieba retrieval with RRF fusion and V2 precision gates."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.ingest.embedder import embed_query
from backend.ingest.store import (
    BM25_FILENAME,
    COLLECTION_NAME,
    build_qdrant_filter,
    load_bm25_index,
    open_qdrant_client,
    tokenize_zh,
)
from backend.models import ChatFilters, CitationItem
from backend.textutil import (
    DOC_ALIASES,
    ENTITY_DOC_PREFERENCE,
    cn_to_int,
    normalize_title,
    resolve_title,
)

DEFAULT_RRF_K = 60
DEFAULT_CANDIDATE_K = 20
DEFAULT_TOP_K = 8
MIN_VECTOR_SCORE_NO_BM25 = 0.25

_TITLE_IN_GUILLEMETS_RE = re.compile(r"《([^》]{2,40})》")
_ARTICLE_REF_RE = re.compile(r"第([0-9一二两三四五六七八九十百千零〇]+)条")
_STD_CODE_RE = re.compile(r"([A-Za-z]{2,4}/T\s*\d{2,5}(?:[—\-－]\d{2,4})?)", re.IGNORECASE)
_STD_ONLY_INTENT_RE = re.compile(r"(?:哪个(?:国家|行业)?标准|什么(?:国家|行业)?标准|第\s*[0-9一二三四五六七八九十百.]+\s*[章节条款])")
_REG_MENTION_HINT_RE = re.compile(r"(?:法规|法律|条例|办法|指引|法条|监管规定|法规和标准)")
_PBOC_EXPLICIT_NORM_NAMES = (
    "中国人民银行业务领域数据安全管理办法",
    "人行业务领域数据安全管理办法",
    "人民银行业务领域数据安全管理办法",
    "人行数据安全管理办法",
    "人民银行数据安全管理办法",
)

_BM25_CACHE_LOCK = threading.Lock()
_BM25_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


class KBNotIndexedError(RuntimeError):
    """Raised when Qdrant collection or BM25 index is missing/empty."""


@dataclass
class RetrievalOutcome:
    """Structured retrieval result including coverage/gate metadata."""

    citations: list[CitationItem] = field(default_factory=list)
    top1_cosine: float = 0.0
    out_of_scope: bool = False
    out_of_scope_titles: list[str] = field(default_factory=list)
    reason: str = ""


def invalidate_cache() -> None:
    """Clear the in-process BM25 index cache."""
    with _BM25_CACHE_LOCK:
        _BM25_CACHE.clear()


def _load_bm25_cached(storage_dir: str | Path) -> dict[str, Any] | None:
    """Load BM25 index from cache keyed by (resolved_path, mtime_ns, size)."""
    index_path = (Path(storage_dir) / BM25_FILENAME).resolve()
    if not index_path.exists():
        return None
    stat = index_path.stat()
    path_str = str(index_path)
    cache_key = (path_str, stat.st_mtime_ns, stat.st_size)

    with _BM25_CACHE_LOCK:
        cached = _BM25_CACHE.get(cache_key)
        if cached is not None:
            return cached

    loaded = load_bm25_index(storage_dir)
    if loaded is None:
        return None

    with _BM25_CACHE_LOCK:
        stale_keys = [k for k in _BM25_CACHE if k[0] == path_str and k != cache_key]
        for k in stale_keys:
            _BM25_CACHE.pop(k, None)
        _BM25_CACHE[cache_key] = loaded
    return loaded


def _build_dynamic_alias_map(
    payloads: list[dict[str, Any]],
) -> tuple[dict[str, str], set[str]]:
    """Build normalized alias -> doc_id map and indexed doc_id set from KB payloads."""
    alias_map: dict[str, str] = dict(DOC_ALIASES)
    indexed_doc_ids: set[str] = set()

    for p in payloads:
        did = str(p.get("doc_id", "")).strip()
        if not did:
            continue
        indexed_doc_ids.add(did)

        dname = str(p.get("doc_name", "")).strip()
        if dname:
            norm_name = normalize_title(dname)
            if norm_name:
                alias_map.setdefault(norm_name, did)
            if p.get("doc_type") == "standard" and " " in dname:
                _, suffix = dname.split(" ", 1)
                norm_suffix = normalize_title(suffix)
                if len(norm_suffix) >= 4:
                    alias_map.setdefault(norm_suffix, did)

        std_no = str(p.get("standard_no", "")).strip()
        if std_no:
            norm_std = normalize_title(std_no)
            if norm_std:
                alias_map.setdefault(norm_std, did)

    return alias_map, indexed_doc_ids


def _identify_doc_ids_from_query(
    query: str,
    alias_map: dict[str, str],
    indexed_doc_ids: set[str],
) -> set[str]:
    """Identify target doc_ids mentioned explicitly in query (with or without 《》)."""
    found: set[str] = set()
    for raw_title in _TITLE_IN_GUILLEMETS_RE.findall(query):
        did = resolve_title(raw_title, alias_map)
        if did and did in indexed_doc_ids:
            found.add(did)

    norm_query = normalize_title(query).lower()
    if norm_query:
        for alias in sorted(alias_map.keys(), key=len, reverse=True):
            norm_alias = normalize_title(alias).lower()
            if len(norm_alias) < 3:
                continue
            if norm_alias in norm_query:
                did = alias_map[alias]
                if did in indexed_doc_ids:
                    found.add(did)
    return found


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
        bm25_data = _load_bm25_cached(self.settings.STORAGE_DIR)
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

    def list_indexed_regulations(self) -> list[str]:
        """Return sorted display names of indexed Tier-1 regulations."""
        bm25_data = _load_bm25_cached(self.settings.STORAGE_DIR)
        if not bm25_data or not bm25_data.get("payloads"):
            return []
        seen: dict[str, str] = {}
        for p in bm25_data["payloads"]:
            if p.get("doc_type") == "regulation":
                did = str(p.get("doc_id", ""))
                dname = str(p.get("doc_name", ""))
                if did and dname and did not in seen:
                    seen[did] = f"《{dname}》"
        return list(seen.values())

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

    def retrieve_with_meta(
        self,
        query: str,
        *,
        filters: ChatFilters | None = None,
        top_k: int | None = None,
        min_cosine: float | None = None,
        mock_embedding: bool = False,
    ) -> RetrievalOutcome:
        """Run V2 gated hybrid retrieval (OOS gate + exact article + vector + BM25 + entity disambiguation)."""
        bm25_data = self.ensure_indexed()
        payloads: list[dict[str, Any]] = bm25_data["payloads"]

        doc_type = filters.doc_type if filters else None
        issuer = filters.issuer if filters else None
        effective_top_k = top_k if top_k is not None else self.top_k
        effective_min_cosine = (
            min_cosine if min_cosine is not None else self.min_vector_score
        )

        # 1. Pre-retrieval Out-of-Scope Gate for explicitly named 《...》 titles
        alias_map, indexed_doc_ids = _build_dynamic_alias_map(payloads)
        named_titles = _TITLE_IN_GUILLEMETS_RE.findall(query)
        unresolved_titles: list[str] = []
        seen_unresolved: set[str] = set()
        for raw_title in named_titles:
            resolved_id = resolve_title(raw_title, alias_map)
            if resolved_id is None or resolved_id not in indexed_doc_ids:
                if raw_title not in seen_unresolved:
                    seen_unresolved.add(raw_title)
                    unresolved_titles.append(raw_title)

        if unresolved_titles:
            return RetrievalOutcome(
                citations=[],
                top1_cosine=0.0,
                out_of_scope=True,
                out_of_scope_titles=unresolved_titles,
                reason="out_of_scope_title",
            )

        # 2. Vector + BM25 retrieval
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

        # 3. Third Retrieval Path: Exact Article Match (第X条 + identifiable doc_id)
        identified_doc_ids = _identify_doc_ids_from_query(
            query, alias_map, indexed_doc_ids
        )
        article_nums = {
            num
            for raw_num in _ARTICLE_REF_RE.findall(query)
            if (num := cn_to_int(raw_num)) is not None and num > 0
        }
        exact_match_ids: set[str] = set()
        if identified_doc_ids and article_nums:
            for p in payloads:
                if doc_type and p.get("doc_type") != doc_type:
                    continue
                if issuer and p.get("issuer") != issuer:
                    continue
                p_doc_id = str(p.get("doc_id", ""))
                p_art_num = int(p.get("article_num", 0) or 0)
                if p_art_num == 0 and p.get("article_no"):
                    p_art_num = cn_to_int(str(p.get("article_no", ""))) or 0
                if p_doc_id in identified_doc_ids and p_art_num in article_nums:
                    cid = p["chunk_id"]
                    exact_match_ids.add(cid)
                    payload_map.setdefault(cid, p)
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0

        # 4. Standard-identifier boost & pure standard-lookup isolation
        std_codes_in_query: list[str] = []
        for raw_code in _STD_CODE_RE.findall(query):
            norm_code = re.sub(r"\s+", "", raw_code).replace("—", "-").replace("－", "-").upper()
            std_codes_in_query.append(norm_code)
        has_dcmm = "dcmm" in query.lower()

        matched_std_cids: set[str] = set()
        if std_codes_in_query or has_dcmm:
            for p in payloads:
                if p.get("doc_type") != "standard":
                    continue
                if doc_type and p.get("doc_type") != doc_type:
                    continue
                if issuer and p.get("issuer") != issuer:
                    continue
                p_std_no = re.sub(r"\s+", "", str(p.get("standard_no", ""))).upper()
                p_name_upper = str(p.get("doc_name", "")).upper()
                p_kws_upper = " ".join(str(k) for k in p.get("keywords", [])).upper()
                is_match = False
                for code in std_codes_in_query:
                    base_code = code.split("-")[0]
                    if p_std_no and (code == p_std_no or base_code == p_std_no.split("-")[0]):
                        is_match = True
                        break
                if has_dcmm and ("DCMM" in p_name_upper or "DCMM" in p_kws_upper):
                    is_match = True
                if is_match:
                    cid = p["chunk_id"]
                    matched_std_cids.add(cid)
                    payload_map.setdefault(cid, p)
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 0.5

        is_pure_standard_query = bool(
            matched_std_cids
            and not identified_doc_ids
            and _STD_ONLY_INTENT_RE.search(query)
            and not _REG_MENTION_HINT_RE.search(query)
        )

        # 5. Regulatory Subject Disambiguation (ENTITY_DOC_PREFERENCE)
        norm_query = normalize_title(query)
        explicitly_names_pboc_ds = "pboc_ds_2025" in identified_doc_ids or any(
            name in norm_query for name in _PBOC_EXPLICIT_NORM_NAMES
        )
        if not explicitly_names_pboc_ds:
            preferred_doc_ids: set[str] = set()
            for entity_terms, pref_docs in ENTITY_DOC_PREFERENCE.items():
                if any(term in query for term in entity_terms):
                    preferred_doc_ids.update(pref_docs)

            if preferred_doc_ids:
                dampen_pboc = (
                    "pboc_ds_2025" not in preferred_doc_ids
                    and (
                        "nfra_ds_2024" in preferred_doc_ids
                        or "cbirc_dg_2018" in preferred_doc_ids
                    )
                )
                for cid in list(rrf_scores.keys()):
                    did = str(payload_map[cid].get("doc_id", ""))
                    if did in preferred_doc_ids:
                        rrf_scores[cid] += 0.008
                    elif dampen_pboc and did == "pboc_ds_2025":
                        rrf_scores[cid] -= 0.004

        # 6. Coverage & relevance filtering
        qualified_ids = [
            cid
            for cid in rrf_scores
            if (
                cid in exact_match_ids
                or cid in matched_std_cids
                or bm25_score_map.get(cid, 0.0) > 0.0
                or vec_score_map.get(cid, 0.0) >= effective_min_cosine
            )
            and (not is_pure_standard_query or cid in matched_std_cids)
        ]

        if not qualified_ids:
            return RetrievalOutcome(
                citations=[],
                top1_cosine=0.0,
                out_of_scope=False,
                out_of_scope_titles=[],
                reason="no_qualified_hits",
            )

        qualified_ids.sort(
            key=lambda cid: (
                1 if cid in exact_match_ids else 0,
                rrf_scores[cid],
                bm25_score_map.get(cid, 0.0),
                vec_score_map.get(cid, 0.0),
            ),
            reverse=True,
        )

        citations: list[CitationItem] = []
        for idx, cid in enumerate(qualified_ids[:effective_top_k], start=1):
            p = payload_map[cid]
            art_num = int(p.get("article_num", 0) or 0)
            if art_num == 0 and p.get("article_no"):
                art_num = cn_to_int(str(p.get("article_no", ""))) or 0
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
                    article_num=art_num,
                    url_verified=bool(p.get("url_verified", True)),
                    exact_match=(cid in exact_match_ids),
                    cosine_score=round(vec_score_map.get(cid, 0.0), 6),
                )
            )

        top1_cosine = round(max((c.cosine_score for c in citations), default=0.0), 6)
        return RetrievalOutcome(
            citations=citations,
            top1_cosine=top1_cosine,
            out_of_scope=False,
            out_of_scope_titles=[],
            reason="ok",
        )

    def retrieve(
        self,
        query: str,
        *,
        filters: ChatFilters | None = None,
        top_k: int | None = None,
        min_cosine: float | None = None,
        mock_embedding: bool = False,
    ) -> list[CitationItem]:
        """Run hybrid vector + BM25 search and fuse rankings via RRF (backward-compatible API)."""
        return self.retrieve_with_meta(
            query,
            filters=filters,
            top_k=top_k,
            min_cosine=min_cosine,
            mock_embedding=mock_embedding,
        ).citations
