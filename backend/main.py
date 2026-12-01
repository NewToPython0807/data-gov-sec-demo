"""FastAPI entry point serving static SPA, KB metadata endpoints, and SSE chat."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.config import REPO_ROOT, Settings, get_settings
from backend.ingest.chunker import parse_regulation_file, parse_standards_file
from backend.ingest.run import load_manifest
from backend.ingest.store import COLLECTION_NAME, load_bm25_index
from backend.models import (
    CatalogCounts,
    CatalogResponse,
    ChatStreamRequest,
    HealthCounts,
    HealthResponse,
    RegulationCatalogItem,
    StandardCatalogItem,
)
from backend.rag.pipeline import stream_chat

FRONTEND_DIR = REPO_ROOT / "frontend"
DATA_DIR = REPO_ROOT / "data"

app = FastAPI(
    title="金融数据治理与数据安全合规助手",
    version="2.0.0",
    description="Financial Data Governance & Data Security Knowledge Base RAG Assistant (V2)",
)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


def _load_source_catalog_raw(data_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    base = data_dir or DATA_DIR
    reg_items: list[dict] = []
    reg_dir = base / "regulations"
    if reg_dir.exists():
        for md_path in sorted(reg_dir.glob("*.md")):
            try:
                meta, _ = parse_regulation_file(md_path)
                reg_items.append(meta)
            except Exception:
                continue

    std_items: list[dict] = []
    std_path = base / "standards" / "standards.json"
    if std_path.exists():
        try:
            std_items = parse_standards_file(std_path)
        except Exception:
            std_items = []

    return reg_items, std_items


def _compute_chunk_stats(
    cfg: Settings,
) -> tuple[bool, dict[str, int], int, int]:
    """Compute KB index readiness and per-doc_id chunk counts from manifest/BM25."""
    storage_dir = Path(cfg.STORAGE_DIR)
    qdrant_path = Path(cfg.QDRANT_PATH)
    manifest = load_manifest(storage_dir)
    bm25_data = load_bm25_index(storage_dir)

    doc_chunk_counts: dict[str, int] = {}
    reg_chunks = 0
    std_chunks = 0

    if bm25_data and bm25_data.get("payloads"):
        for payload in bm25_data["payloads"]:
            did = str(payload.get("doc_id", ""))
            dtype = payload.get("doc_type", "")
            if did:
                doc_chunk_counts[did] = doc_chunk_counts.get(did, 0) + 1
            if dtype == "regulation":
                reg_chunks += 1
            elif dtype == "standard":
                std_chunks += 1
    else:
        for file_entry in manifest.get("files", {}).values():
            dtype = file_entry.get("doc_type", "")
            c_count = int(file_entry.get("chunk_count", 0))
            doc_ids = file_entry.get("doc_ids", [])
            if dtype == "regulation":
                reg_chunks += c_count
                for did in doc_ids:
                    doc_chunk_counts[did] = c_count
            elif dtype == "standard":
                std_chunks += c_count
                for did in doc_ids:
                    doc_chunk_counts[did] = 1

    has_qdrant_dir = qdrant_path.exists() and any(qdrant_path.iterdir())
    total_chunks = reg_chunks + std_chunks
    kb_indexed = bool(bm25_data and total_chunks > 0 and has_qdrant_dir)
    return kb_indexed, doc_chunk_counts, reg_chunks, std_chunks


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    """Serve SPA entry HTML."""
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="frontend/index.html not found")
    return FileResponse(str(index_path), media_type="text/html; charset=utf-8")


@app.get("/api/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Return service health and knowledge base index counts."""
    cfg = get_settings()
    reg_items, std_items = _load_source_catalog_raw()
    kb_indexed, _, reg_chunks, std_chunks = _compute_chunk_stats(cfg)

    return HealthResponse(
        status="ok",
        kb_indexed=kb_indexed,
        qdrant_collection=COLLECTION_NAME,
        counts=HealthCounts(
            total_chunks=reg_chunks + std_chunks,
            regulation_chunks=reg_chunks,
            standard_chunks=std_chunks,
            regulations=len(reg_items),
            standards=len(std_items),
        ),
    )


@app.get("/api/kb/catalog", response_model=CatalogResponse)
async def kb_catalog() -> CatalogResponse:
    """Return full Tier 1 regulation and Tier 2 standard metadata catalog."""
    cfg = get_settings()
    reg_items, std_items = _load_source_catalog_raw()
    _, doc_chunk_counts, reg_chunks, std_chunks = _compute_chunk_stats(cfg)

    regulations = [
        RegulationCatalogItem(
            doc_id=item["doc_id"],
            doc_name=item["doc_name"],
            doc_number=item.get("doc_number", ""),
            issuer=item["issuer"],
            domain=item.get("domain", ""),
            category=item.get("category", ""),
            effective_date=item.get("effective_date", ""),
            status=item.get("status", ""),
            source_url=item.get("source_url", ""),
            chunk_count=doc_chunk_counts.get(item["doc_id"], 0),
        )
        for item in reg_items
    ]

    standards = [
        StandardCatalogItem(
            standard_id=item["standard_id"],
            standard_no=item["standard_no"],
            name=item["name"],
            issuer=item["issuer"],
            publish_date=item.get("publish_date", ""),
            implement_date=item.get("implement_date", ""),
            status=item.get("status", ""),
            scope=item.get("scope", ""),
            summary=item.get("summary", ""),
            keywords=list(item.get("keywords", [])),
            official_url=item.get("official_url", ""),
            url_verified=bool(item.get("url_verified", True)),
            chunk_count=doc_chunk_counts.get(item["standard_id"], 0),
        )
        for item in std_items
    ]

    issuers = sorted(
        {r.issuer for r in regulations if r.issuer}
        | {s.issuer for s in standards if s.issuer}
    )

    return CatalogResponse(
        regulations=regulations,
        standards=standards,
        issuers=issuers,
        counts=CatalogCounts(
            regulations=len(regulations),
            standards=len(standards),
            total_chunks=reg_chunks + std_chunks,
        ),
    )


@app.post("/api/chat/stream")
async def chat_stream(request: ChatStreamRequest) -> StreamingResponse:
    """SSE streaming endpoint for multi-turn hybrid RAG compliance Q&A."""
    cfg = get_settings()
    return StreamingResponse(
        stream_chat(request, settings=cfg),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    uvicorn.run("backend.main:app", host=cfg.APP_HOST, port=cfg.APP_PORT, reload=False)
