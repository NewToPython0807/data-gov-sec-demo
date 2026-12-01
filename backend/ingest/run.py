"""Incremental knowledge base ingestion CLI: python -m backend.ingest.run."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import REPO_ROOT, Settings, get_settings
from backend.ingest.chunker import (
    check_article_continuity,
    chunk_regulation_file,
    chunk_standards_file,
)
from backend.ingest.embedder import embed_texts
from backend.ingest.store import (
    BM25_FILENAME,
    MANIFEST_FILENAME,
    build_and_save_bm25_index,
    delete_chunks_by_ids,
    ensure_collection,
    open_qdrant_client,
    retrieve_existing_vectors_by_chunk_ids,
    scroll_all_payloads,
    upsert_chunks,
)
from backend.logger import append_jsonl, utc8_now_iso
from backend.models import ChunkPayload
from backend.rag.retriever import invalidate_cache as invalidate_retriever_cache


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_posix_rel(path: Path, base_dir: Path) -> str:
    try:
        return path.resolve().relative_to(base_dir.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_manifest(storage_dir: Path) -> dict[str, Any]:
    """Load manifest.json from storage_dir or return an empty template."""
    manifest_path = storage_dir / MANIFEST_FILENAME
    if not manifest_path.exists():
        return {
            "version": "1.0",
            "embedding_model": "",
            "embedding_dim": 0,
            "files": {},
        }
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def save_manifest(storage_dir: Path, manifest: dict[str, Any]) -> Path:
    """Persist manifest.json to storage_dir."""
    storage_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = storage_dir / MANIFEST_FILENAME
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def _append_ingest_history(storage_dir: Path, record: dict[str, Any]) -> None:
    history_path = storage_dir / "logs" / "ingest_history.jsonl"
    append_jsonl(history_path, {"ts": utc8_now_iso(), **record})


def discover_source_files(data_dir: Path) -> list[tuple[Path, str]]:
    """Discover regulation markdown files and standards.json under data_dir."""
    discovered: list[tuple[Path, str]] = []
    reg_dir = data_dir / "regulations"
    if reg_dir.exists():
        for md_path in sorted(reg_dir.glob("*.md")):
            discovered.append((md_path, "regulation"))

    std_path = data_dir / "standards" / "standards.json"
    if std_path.exists():
        discovered.append((std_path, "standard"))

    return discovered


def _chunk_source(path: Path, doc_type: str) -> list[ChunkPayload]:
    if doc_type == "regulation":
        return chunk_regulation_file(path)
    if doc_type == "standard":
        return chunk_standards_file(path)
    raise ValueError(f"Unsupported doc_type: {doc_type}")


def run_ingest(
    *,
    force: bool = False,
    dry_run: bool = False,
    mock_embedding: bool = False,
    settings: Settings | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute incremental or full knowledge base ingestion.

    Returns a structured summary dictionary.
    """
    cfg = settings or get_settings()
    resolved_data_dir = (data_dir or (REPO_ROOT / "data")).resolve()
    rel_root = resolved_data_dir.parent
    storage_dir = Path(cfg.STORAGE_DIR)
    qdrant_path = Path(cfg.QDRANT_PATH)

    effective_model = "mock-sha256" if mock_embedding else cfg.EMBEDDING_MODEL
    effective_dim = cfg.EMBEDDING_DIM

    sources = discover_source_files(resolved_data_dir)
    if not sources:
        raise FileNotFoundError(
            f"No regulation (*.md) or standards.json files found under {resolved_data_dir}"
        )

    old_manifest = (
        {"version": "1.0", "embedding_model": "", "embedding_dim": 0, "files": {}}
        if force
        else load_manifest(storage_dir)
    )
    old_files: dict[str, Any] = dict(old_manifest.get("files", {}))

    if not force and not dry_run and old_files:
        old_model = str(old_manifest.get("embedding_model", "") or "")
        old_dim = int(old_manifest.get("embedding_dim", 0) or 0)
        if (old_model and old_model != effective_model) or (
            old_dim and old_dim != effective_dim
        ):
            raise ValueError(
                f"Embedding configuration mismatch: existing manifest uses "
                f"model={old_model!r}, dim={old_dim}, but current settings specify "
                f"model={effective_model!r}, dim={effective_dim}. "
                "Please run with --force to rebuild the index."
            )

    current_by_rel: dict[str, tuple[Path, str, str]] = {}
    for src_path, doc_type in sources:
        rel = _to_posix_rel(src_path, rel_root)
        current_by_rel[rel] = (src_path, doc_type, _sha256_file(src_path))

    deleted_rels = sorted(rel for rel in old_files if rel not in current_by_rel)
    added_rels: list[str] = []
    modified_rels: list[str] = []
    unchanged_rels: list[str] = []

    for rel, (_, _, digest) in current_by_rel.items():
        if force or rel not in old_files:
            if rel in old_files:
                modified_rels.append(rel)
            else:
                added_rels.append(rel)
        elif old_files[rel].get("sha256") != digest:
            modified_rels.append(rel)
        else:
            unchanged_rels.append(rel)

    changed_rels = added_rels + modified_rels
    parsed_chunks_by_rel: dict[str, list[ChunkPayload]] = {}
    all_parsed_chunks: list[ChunkPayload] = []
    for rel in changed_rels:
        src_path, doc_type, _ = current_by_rel[rel]
        chunks = _chunk_source(src_path, doc_type)
        for chunk in chunks:
            chunk.embed_model = effective_model
        parsed_chunks_by_rel[rel] = chunks
        all_parsed_chunks.extend(chunks)

    continuity_warnings = check_article_continuity(all_parsed_chunks)

    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "force": force,
        "mock_embedding": mock_embedding,
        "added": added_rels,
        "modified": modified_rels,
        "unchanged": unchanged_rels,
        "deleted": deleted_rels,
        "new_chunks": len(all_parsed_chunks),
        "embedded_chunks": len(all_parsed_chunks),
        "reused_chunks": 0,
        "total_chunks": 0,
        "continuity_warnings": continuity_warnings,
    }

    if dry_run:
        kept_chunks = sum(
            int(old_files[rel].get("chunk_count", 0)) for rel in unchanged_rels
        )
        summary["total_chunks"] = kept_chunks + summary["new_chunks"]
        return summary

    bm25_exists = (storage_dir / BM25_FILENAME).exists()
    manifest_exists = (storage_dir / MANIFEST_FILENAME).exists()
    needs_changes = bool(force or changed_rels or deleted_rels)
    needs_bm25_rebuild = needs_changes or not bm25_exists or not manifest_exists

    with open_qdrant_client(qdrant_path) as client:
        ensure_collection(client, effective_dim, force_recreate=force)

        existing_map: dict[str, tuple[list[float], dict[str, Any]]] = {}
        if not force and modified_rels:
            candidate_reuse_ids: list[str] = []
            for rel in modified_rels:
                old_ids = set(old_files.get(rel, {}).get("chunk_ids", []))
                for chunk in parsed_chunks_by_rel[rel]:
                    if chunk.chunk_id in old_ids:
                        candidate_reuse_ids.append(chunk.chunk_id)
            if candidate_reuse_ids:
                existing_map = retrieve_existing_vectors_by_chunk_ids(
                    client, candidate_reuse_ids
                )

        if not force:
            ids_to_delete: list[str] = []
            for rel in deleted_rels:
                ids_to_delete.extend(old_files.get(rel, {}).get("chunk_ids", []))
            for rel in modified_rels:
                new_id_set = {c.chunk_id for c in parsed_chunks_by_rel[rel]}
                for old_cid in old_files.get(rel, {}).get("chunk_ids", []):
                    if old_cid not in new_id_set:
                        ids_to_delete.append(old_cid)
            if ids_to_delete:
                delete_chunks_by_ids(client, ids_to_delete)

        new_files_manifest = dict(old_files)
        for rel in deleted_rels:
            new_files_manifest.pop(rel, None)

        chunks_to_embed: list[ChunkPayload] = []
        reused_chunks: list[ChunkPayload] = []
        reused_vectors: list[list[float]] = []

        for rel in changed_rels:
            for chunk in parsed_chunks_by_rel[rel]:
                cached = existing_map.get(chunk.chunk_id)
                if cached is not None:
                    vec, payload = cached
                    if (
                        chunk.text_hash
                        and payload.get("text_hash") == chunk.text_hash
                        and payload.get("embed_model") == effective_model
                        and len(vec) == effective_dim
                    ):
                        reused_chunks.append(chunk)
                        reused_vectors.append(vec)
                        continue
                chunks_to_embed.append(chunk)

        if chunks_to_embed:
            new_vectors = embed_texts(
                [c.text for c in chunks_to_embed],
                keys=[c.chunk_id for c in chunks_to_embed],
                mock=mock_embedding,
                settings=cfg,
            )
            upsert_chunks(client, chunks_to_embed, new_vectors)

        if reused_chunks:
            upsert_chunks(client, reused_chunks, reused_vectors)

        summary["embedded_chunks"] = len(chunks_to_embed)
        summary["reused_chunks"] = len(reused_chunks)
        summary["new_chunks"] = len(chunks_to_embed)

        now_iso = _utc_now_iso()
        for rel in changed_rels:
            _, doc_type, digest = current_by_rel[rel]
            chunks = parsed_chunks_by_rel[rel]
            doc_ids = list(dict.fromkeys(c.doc_id for c in chunks))
            new_files_manifest[rel] = {
                "sha256": digest,
                "doc_type": doc_type,
                "doc_ids": doc_ids,
                "chunk_ids": [c.chunk_id for c in chunks],
                "chunk_count": len(chunks),
                "updated_at": now_iso,
            }

        all_payloads = scroll_all_payloads(client)
        summary["total_chunks"] = len(all_payloads)

        if needs_bm25_rebuild:
            build_and_save_bm25_index(all_payloads, storage_dir)
            invalidate_retriever_cache()

        updated_manifest = {
            "version": "1.0",
            "embedding_model": effective_model,
            "embedding_dim": effective_dim,
            "files": dict(sorted(new_files_manifest.items())),
        }
        save_manifest(storage_dir, updated_manifest)

    _append_ingest_history(
        storage_dir,
        {
            "action": "ingest",
            "force": force,
            "mock_embedding": mock_embedding,
            "embedding_model": effective_model,
            "embedding_dim": effective_dim,
            "added": added_rels,
            "modified": modified_rels,
            "unchanged": unchanged_rels,
            "deleted": deleted_rels,
            "embedded_chunks": summary["embedded_chunks"],
            "reused_chunks": summary["reused_chunks"],
            "total_chunks": summary["total_chunks"],
            "continuity_warnings": continuity_warnings,
        },
    )

    return summary


def rollback_doc(
    doc_id: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Delete all chunks for doc_id from Qdrant, update manifest.json, rebuild BM25, and log."""
    target_doc_id = (doc_id or "").strip()
    if not target_doc_id:
        raise ValueError("doc_id must be non-empty for --rollback")

    cfg = settings or get_settings()
    storage_dir = Path(cfg.STORAGE_DIR)
    qdrant_path = Path(cfg.QDRANT_PATH)

    deleted_chunk_ids: list[str] = []
    remaining_payloads: list[dict[str, Any]] = []

    with open_qdrant_client(qdrant_path) as client:
        all_payloads = scroll_all_payloads(client)
        deleted_chunk_ids = [
            str(p["chunk_id"])
            for p in all_payloads
            if p.get("doc_id") == target_doc_id and p.get("chunk_id")
        ]
        if deleted_chunk_ids:
            delete_chunks_by_ids(client, deleted_chunk_ids)
        remaining_payloads = scroll_all_payloads(client)

    deleted_set = set(deleted_chunk_ids)
    manifest = load_manifest(storage_dir)
    files = dict(manifest.get("files", {}))
    updated_files: dict[str, Any] = {}
    affected_rels: list[str] = []

    for rel, entry in files.items():
        entry_copy = dict(entry)
        doc_ids = list(entry_copy.get("doc_ids", []))
        chunk_ids = list(entry_copy.get("chunk_ids", []))
        touches_doc = target_doc_id in doc_ids or any(
            cid in deleted_set for cid in chunk_ids
        )
        if not touches_doc:
            updated_files[rel] = entry_copy
            continue

        affected_rels.append(rel)
        new_doc_ids = [d for d in doc_ids if d != target_doc_id]
        new_chunk_ids = [
            cid
            for cid in chunk_ids
            if cid not in deleted_set and cid != f"std::{target_doc_id}"
        ]
        if new_doc_ids and new_chunk_ids:
            entry_copy["doc_ids"] = new_doc_ids
            entry_copy["chunk_ids"] = new_chunk_ids
            entry_copy["chunk_count"] = len(new_chunk_ids)
            entry_copy["updated_at"] = _utc_now_iso()
            updated_files[rel] = entry_copy

    manifest["files"] = dict(sorted(updated_files.items()))
    save_manifest(storage_dir, manifest)

    build_and_save_bm25_index(remaining_payloads, storage_dir)
    invalidate_retriever_cache()

    summary = {
        "action": "rollback",
        "doc_id": target_doc_id,
        "deleted_chunks": len(deleted_chunk_ids),
        "remaining_chunks": len(remaining_payloads),
        "affected_files": affected_rels,
    }
    _append_ingest_history(storage_dir, summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.ingest.run",
        description="Incremental knowledge base ingestion for Financial Data Governance RAG",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore manifest.json cache and rebuild Qdrant collection + BM25 index from scratch.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse, chunk, and diff files without calling Embedding API or writing storage/.",
    )
    parser.add_argument(
        "--mock-embedding",
        action="store_true",
        help="Use deterministic SHA-256 seeded L2-normalized vectors instead of Embedding API.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Optional override for data directory (default: ./data).",
    )
    parser.add_argument(
        "--rollback",
        type=str,
        default=None,
        metavar="DOC_ID",
        help="Delete all indexed points for DOC_ID, update manifest.json, and rebuild BM25.",
    )
    args = parser.parse_args(argv)

    try:
        if args.rollback:
            rb = rollback_doc(args.rollback)
            print(
                f"[ROLLBACK] doc_id={rb['doc_id']}, "
                f"deleted_chunks={rb['deleted_chunks']}, "
                f"remaining_chunks={rb['remaining_chunks']}"
            )
            return 0

        summary = run_ingest(
            force=args.force,
            dry_run=args.dry_run,
            mock_embedding=args.mock_embedding,
            data_dir=args.data_dir,
        )
    except Exception as exc:
        print(f"[ingest] ERROR: {exc}", file=sys.stderr)
        return 1

    mode = "DRY-RUN" if summary["dry_run"] else "INGEST"
    print(
        f"[{mode}] added={len(summary['added'])}, "
        f"modified={len(summary['modified'])}, "
        f"unchanged={len(summary['unchanged'])}, "
        f"deleted={len(summary['deleted'])}, "
        f"new_chunks={summary['new_chunks']}, "
        f"reused_chunks={summary.get('reused_chunks', 0)}, "
        f"total_chunks={summary['total_chunks']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
