"""Qdrant Local File Mode & rank_bm25 + jieba persistence layer."""

from __future__ import annotations

import pickle
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from qdrant_client import QdrantClient, models
from qdrant_client.models import Distance, PointIdsList, PointStruct, VectorParams
from rank_bm25 import BM25Okapi

from backend.models import ChunkPayload
from backend.textutil import STOPWORDS, tokenize_legal_zh

COLLECTION_NAME = "fin_data_gov_kb"
BM25_FILENAME = "bm25_index.pkl"
MANIFEST_FILENAME = "manifest.json"


def chunk_id_to_point_id(chunk_id: str) -> str:
    """Derive deterministic UUID5 string from chunk_id for Qdrant point primary key."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def tokenize_zh(text: str) -> list[str]:
    """Tokenize Chinese/English legal text using structured legal tokens + jieba search mode."""
    return tokenize_legal_zh(text)


@contextmanager
def open_qdrant_client(qdrant_path: str | Path) -> Iterator[QdrantClient]:
    """Open QdrantClient in local file mode and guarantee clean close to release locks."""
    path = Path(qdrant_path)
    path.mkdir(parents=True, exist_ok=True)
    client = QdrantClient(path=str(path))
    try:
        yield client
    finally:
        client.close()


def ensure_collection(
    client: QdrantClient,
    dim: int,
    *,
    force_recreate: bool = False,
) -> None:
    """Create or recreate the Qdrant collection with Cosine distance."""
    exists = client.collection_exists(COLLECTION_NAME)
    if force_recreate and exists:
        client.delete_collection(COLLECTION_NAME)
        exists = False

    if not exists:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        return

    info = client.get_collection(COLLECTION_NAME)
    vectors_cfg = info.config.params.vectors
    existing_dim = getattr(vectors_cfg, "size", None)
    if existing_dim is not None and existing_dim != dim:
        raise ValueError(
            f"Qdrant collection '{COLLECTION_NAME}' has dimension {existing_dim}, "
            f"but EMBEDDING_DIM is {dim}. Run with --force to rebuild."
        )


def upsert_chunks(
    client: QdrantClient,
    chunks: Sequence[ChunkPayload],
    vectors: Sequence[Sequence[float]],
    *,
    batch_size: int = 100,
) -> None:
    """Upsert chunk payloads and vectors into Qdrant."""
    if len(chunks) != len(vectors):
        raise ValueError(f"chunks ({len(chunks)}) and vectors ({len(vectors)}) length mismatch")
    if not chunks:
        return

    for start in range(0, len(chunks), batch_size):
        chunk_batch = chunks[start : start + batch_size]
        vec_batch = vectors[start : start + batch_size]
        points = [
            PointStruct(
                id=chunk_id_to_point_id(chunk.chunk_id),
                vector=list(vec),
                payload=chunk.model_dump(),
            )
            for chunk, vec in zip(chunk_batch, vec_batch)
        ]
        client.upsert(collection_name=COLLECTION_NAME, points=points)


def delete_chunks_by_ids(client: QdrantClient, chunk_ids: Sequence[str]) -> None:
    """Delete points from Qdrant by their original chunk_ids."""
    if not chunk_ids:
        return
    if not client.collection_exists(COLLECTION_NAME):
        return
    point_ids = [chunk_id_to_point_id(cid) for cid in chunk_ids]
    client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=PointIdsList(points=point_ids),
    )


def retrieve_existing_vectors_by_chunk_ids(
    client: QdrantClient,
    chunk_ids: Sequence[str],
    *,
    batch_size: int = 200,
) -> dict[str, tuple[list[float], dict[str, Any]]]:
    """Fetch existing (vector, payload) pairs from Qdrant keyed by chunk_id."""
    if not chunk_ids or not client.collection_exists(COLLECTION_NAME):
        return {}

    existing: dict[str, tuple[list[float], dict[str, Any]]] = {}
    unique_ids = list(dict.fromkeys(chunk_ids))
    for start in range(0, len(unique_ids), batch_size):
        batch_cids = unique_ids[start : start + batch_size]
        point_ids = [chunk_id_to_point_id(cid) for cid in batch_cids]
        records = client.retrieve(
            collection_name=COLLECTION_NAME,
            ids=point_ids,
            with_payload=True,
            with_vectors=True,
        )
        for rec in records:
            payload = dict(rec.payload) if rec.payload else {}
            cid = str(payload.get("chunk_id", ""))
            raw_vec = rec.vector
            if not cid or raw_vec is None:
                continue
            if isinstance(raw_vec, dict):
                first_vec = next(iter(raw_vec.values()), None)
                if first_vec is None:
                    continue
                vec = [float(x) for x in first_vec]
            else:
                vec = [float(x) for x in raw_vec]
            existing[cid] = (vec, payload)

    return existing


def scroll_all_payloads(client: QdrantClient) -> list[dict[str, Any]]:
    """Fetch all point payloads currently stored in the Qdrant collection."""
    if not client.collection_exists(COLLECTION_NAME):
        return []

    payloads: list[dict[str, Any]] = []
    offset = None
    while True:
        records, next_offset = client.scroll(
            collection_name=COLLECTION_NAME,
            limit=500,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for rec in records:
            if rec.payload:
                payloads.append(dict(rec.payload))
        if next_offset is None:
            break
        offset = next_offset

    payloads.sort(key=lambda p: p.get("chunk_id", ""))
    return payloads


def build_and_save_bm25_index(
    payloads: Sequence[dict[str, Any]],
    storage_dir: str | Path,
) -> Path:
    """Build BM25Okapi index with jieba tokenization and pickle to storage_dir/bm25_index.pkl."""
    storage_path = Path(storage_dir)
    storage_path.mkdir(parents=True, exist_ok=True)
    index_path = storage_path / BM25_FILENAME

    payload_list = [dict(p) for p in payloads]
    if not payload_list:
        if index_path.exists():
            index_path.unlink()
        return index_path

    corpus_tokens = [tokenize_zh(p.get("text", "")) for p in payload_list]
    bm25 = BM25Okapi(corpus_tokens)

    data = {
        "version": "1.0",
        "bm25": bm25,
        "corpus_tokens": corpus_tokens,
        "payloads": payload_list,
    }
    with index_path.open("wb") as f:
        pickle.dump(data, f)
    return index_path


def load_bm25_index(storage_dir: str | Path) -> dict[str, Any] | None:
    """Load pickled BM25 index from storage_dir/bm25_index.pkl if present."""
    index_path = Path(storage_dir) / BM25_FILENAME
    if not index_path.exists():
        return None
    with index_path.open("rb") as f:
        return pickle.load(f)


def build_qdrant_filter(
    doc_type: str | None = None,
    issuer: str | None = None,
) -> models.Filter | None:
    """Build Qdrant Filter matching optional doc_type and issuer."""
    conditions: list[models.FieldCondition] = []
    if doc_type:
        conditions.append(
            models.FieldCondition(
                key="doc_type",
                match=models.MatchValue(value=doc_type),
            )
        )
    if issuer:
        conditions.append(
            models.FieldCondition(
                key="issuer",
                match=models.MatchValue(value=issuer),
            )
        )
    if not conditions:
        return None
    return models.Filter(must=conditions)
