"""Pydantic schemas strictly aligned with docs/CONTRACTS.md."""

from typing import Literal
from pydantic import BaseModel, Field, field_validator


class ChunkPayload(BaseModel):
    """Payload schema stored in Qdrant and BM25 index (V1 18 fields + V2 extensions)."""

    chunk_id: str
    doc_type: Literal["regulation", "standard"]
    doc_id: str
    doc_name: str
    doc_number: str = ""
    issuer: str
    domain: str = ""
    category: str = ""
    effective_date: str = ""
    status: str = ""
    breadcrumb: str
    article_no: str = ""
    text: str
    raw_excerpt: str
    standard_no: str = ""
    official_url: str = ""
    source_url: str = ""
    keywords: list[str] = Field(default_factory=list)
    article_num: int = 0
    url_verified: bool = True
    text_hash: str = ""
    embed_model: str = ""


class HealthCounts(BaseModel):
    """Knowledge base counts returned by /api/health."""

    total_chunks: int = 0
    regulation_chunks: int = 0
    standard_chunks: int = 0
    regulations: int = 0
    standards: int = 0


class HealthResponse(BaseModel):
    """Response schema for GET /api/health."""

    status: str = "ok"
    kb_indexed: bool = False
    qdrant_collection: str = "fin_data_gov_kb"
    counts: HealthCounts


class RegulationCatalogItem(BaseModel):
    """Tier 1 regulation metadata entry for GET /api/kb/catalog."""

    doc_id: str
    doc_name: str
    doc_number: str = ""
    issuer: str
    domain: str = ""
    category: str = ""
    effective_date: str = ""
    status: str = ""
    source_url: str = ""
    chunk_count: int = 0


class StandardCatalogItem(BaseModel):
    """Tier 2 standard index card entry for GET /api/kb/catalog."""

    standard_id: str
    standard_no: str
    name: str
    issuer: str
    publish_date: str = ""
    implement_date: str = ""
    status: str = ""
    scope: str = ""
    summary: str = ""
    keywords: list[str] = Field(default_factory=list)
    official_url: str = ""
    url_verified: bool = True
    chunk_count: int = 0


class CatalogCounts(BaseModel):
    """Document and chunk totals in GET /api/kb/catalog."""

    regulations: int = 0
    standards: int = 0
    total_chunks: int = 0


class CatalogResponse(BaseModel):
    """Response schema for GET /api/kb/catalog."""

    regulations: list[RegulationCatalogItem]
    standards: list[StandardCatalogItem]
    issuers: list[str]
    counts: CatalogCounts


class ChatHistoryMessage(BaseModel):
    """Single conversation turn in chat history."""

    role: Literal["user", "assistant"]
    content: str


class ChatFilters(BaseModel):
    """Optional retrieval metadata filters."""

    doc_type: Literal["regulation", "standard"] | None = None
    issuer: str | None = None

    @field_validator("issuer", mode="before")
    @classmethod
    def normalize_issuer(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v


class ChatStreamRequest(BaseModel):
    """Request body for POST /api/chat/stream."""

    query: str
    history: list[ChatHistoryMessage] = Field(default_factory=list)
    filters: ChatFilters = Field(default_factory=ChatFilters)
    top_k: int | None = Field(default=None, ge=1, le=20)
    min_cosine: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped or len(stripped) > 2000:
            raise ValueError("query must be 1 to 2000 non-whitespace characters")
        return stripped


class CitationItem(BaseModel):
    """Single citation card emitted in SSE `citations` event."""

    index: int
    chunk_id: str
    doc_type: str
    doc_id: str
    doc_name: str
    doc_number: str = ""
    issuer: str
    category: str = ""
    effective_date: str = ""
    status: str = ""
    breadcrumb: str
    article_no: str = ""
    excerpt: str
    standard_no: str = ""
    official_url: str = ""
    source_url: str = ""
    keywords: list[str] = Field(default_factory=list)
    score: float
    article_num: int = 0
    url_verified: bool = True
    exact_match: bool = False
    cosine_score: float = 0.0


class RewriteEventData(BaseModel):
    """Payload for SSE `rewrite` event."""

    original_query: str
    rewritten_query: str
    was_rewritten: bool
    fallback_reason: str = ""


class CitationsEventData(BaseModel):
    """Payload for SSE `citations` event."""

    citations: list[CitationItem]


class TokenEventData(BaseModel):
    """Payload for SSE `token` event."""

    delta: str


class DoneEventData(BaseModel):
    """Payload for SSE `done` event."""

    finish_reason: str = "stop"
    has_coverage: bool
    citation_count: int
    confidence: float = 0.0
    need_human: bool = False
    invalid_citations_removed: list[str] = Field(default_factory=list)
    degraded_llm: bool = False


ErrorCode = Literal[
    "KB_NOT_INDEXED",
    "EMBEDDING_ERROR",
    "LLM_ERROR",
    "VALIDATION_ERROR",
    "INTERNAL_ERROR",
]


class ErrorEventData(BaseModel):
    """Payload for SSE `error` event."""

    code: ErrorCode
    message: str
