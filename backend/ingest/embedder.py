"""Embedding client supporting OpenAI-compatible APIs and deterministic mock vectors."""

from __future__ import annotations

import hashlib
import math
import random
from typing import Any, Sequence

from openai import OpenAI

from backend.config import Settings, get_settings

PLACEHOLDER_KEYS = {"", "your_embedding_api_key_here", "changeme"}
DEFAULT_DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/api/v1"
LOCAL_EMBEDDING_URLS = {"local", "fastembed", "local://fastembed"}
_FASTEMBED_CACHE: dict[str, Any] = {}


class EmbeddingError(RuntimeError):
    """Raised when embedding generation fails or configuration is invalid."""


def _validate_vectors(
    vectors: Sequence[Sequence[float]],
    dim: int,
    model: str,
) -> list[list[float]]:
    """Verify every vector matches expected dimension and contains only finite floats."""
    validated: list[list[float]] = []
    for raw_vec in vectors:
        vec = [float(x) for x in raw_vec]
        if len(vec) != dim:
            raise EmbeddingError(
                f"Embedding dimension mismatch: expected {dim}, got {len(vec)} "
                f"for model {model}"
            )
        if not all(math.isfinite(x) for x in vec):
            raise EmbeddingError(
                f"Embedding vector contains non-finite value (NaN/Inf) for model {model}"
            )
        validated.append(vec)
    return validated


def _is_local_fastembed(cfg: Settings) -> bool:
    """Return True when configuration selects local ONNX embedding via fastembed."""
    base_url = (cfg.EMBEDDING_BASE_URL or "").strip().lower()
    return base_url in LOCAL_EMBEDDING_URLS


def _get_fastembed_model(model_name: str) -> Any:
    """Lazily load and cache a fastembed TextEmbedding model instance."""
    cached = _FASTEMBED_CACHE.get(model_name)
    if cached is not None:
        return cached
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        raise EmbeddingError("未安装 fastembed，请执行 pip install fastembed。") from exc

    model = TextEmbedding(model_name=model_name)
    _FASTEMBED_CACHE[model_name] = model
    return model


def _embed_local_fastembed(
    texts: Sequence[str],
    cfg: Settings,
    *,
    is_query: bool = False,
    batch_size: int = 32,
) -> list[list[float]]:
    """Embed texts locally on CPU using fastembed ONNX models."""
    dim = cfg.EMBEDDING_DIM
    try:
        model = _get_fastembed_model(cfg.EMBEDDING_MODEL)
        if is_query and hasattr(model, "query_embed"):
            raw_vecs = model.query_embed(list(texts))
        else:
            raw_vecs = model.embed(list(texts), batch_size=batch_size)
        vectors: list[list[float]] = []
        for raw_vec in raw_vecs:
            vec = [float(x) for x in raw_vec]
            if len(vec) != dim:
                raise EmbeddingError(
                    f"Embedding dimension mismatch: expected {dim}, got {len(vec)} "
                    f"for model {cfg.EMBEDDING_MODEL}"
                )
            vectors.append(vec)
        return vectors
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(f"本地 fastembed 向量化失败: {exc}") from exc


def _is_dashscope_multimodal(cfg: Settings) -> bool:
    """Return True when configuration targets DashScope's native multimodal embedding endpoint."""
    base_url = (cfg.EMBEDDING_BASE_URL or "").lower()
    model = (cfg.EMBEDDING_MODEL or "").lower()
    return "multimodal-embedding" in base_url or "vl-embedding" in model


def _resolve_dashscope_base_api_url(base_url: str) -> str:
    """Normalize EMBEDDING_BASE_URL into a DashScope base_http_api_url ending at /api/v1."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return DEFAULT_DASHSCOPE_BASE_URL
    lower = cleaned.lower()
    marker = "/services/embeddings/multimodal-embedding"
    if marker in lower:
        idx = lower.index(marker)
        return cleaned[:idx] or DEFAULT_DASHSCOPE_BASE_URL
    if lower.endswith("/compatible-mode/v1"):
        prefix = cleaned[: -len("/compatible-mode/v1")]
        return f"{prefix}/api/v1"
    if lower.endswith("/api/v1"):
        return cleaned
    return f"{cleaned}/api/v1"


def _get_field(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _call_dashscope_multimodal(
    base_api_url: str,
    api_key: str,
    model: str,
    batch: Sequence[str],
    dim: int,
) -> list[list[float]]:
    """Invoke official DashScope MultiModalEmbedding SDK for a batch of texts."""
    try:
        import dashscope
    except ImportError as exc:
        raise EmbeddingError("未安装 dashscope SDK，请执行 pip install dashscope。") from exc

    dashscope.base_http_api_url = base_api_url
    resp = dashscope.MultiModalEmbedding.call(
        model=model,
        input=[{"text": text} for text in batch],
        api_key=api_key,
        dimension=dim,
    )

    status_code = _get_field(resp, "status_code")
    if status_code != 200:
        code = _get_field(resp, "code")
        message = _get_field(resp, "message")
        raise EmbeddingError(
            f"调用 DashScope MultiModalEmbedding 失败: HTTP {status_code} ({code}: {message})"
        )

    output = _get_field(resp, "output")
    embeddings = _get_field(output, "embeddings")
    if not isinstance(embeddings, list):
        raise EmbeddingError("DashScope MultiModalEmbedding 响应缺少 embeddings 列表。")

    indexed_items = sorted(
        enumerate(embeddings),
        key=lambda pair: _get_field(pair[1], "index", pair[0]),
    )
    vectors: list[list[float]] = []
    for _, item in indexed_items:
        emb = _get_field(item, "embedding")
        if emb is None:
            raise EmbeddingError("DashScope MultiModalEmbedding 响应项缺少 embedding。")
        vec = list(emb)
        if len(vec) != dim:
            raise EmbeddingError(
                f"Embedding dimension mismatch: expected {dim}, got {len(vec)} for model {model}"
            )
        vectors.append(vec)
    return vectors


def _embed_dashscope_multimodal(
    texts: Sequence[str],
    cfg: Settings,
    api_key: str,
    batch_size: int = 10,
) -> list[list[float]]:
    """Embed texts via official DashScope MultiModalEmbedding SDK with single-item fallback."""
    base_api_url = _resolve_dashscope_base_api_url(cfg.EMBEDDING_BASE_URL or "")
    dim = cfg.EMBEDDING_DIM
    effective_batch = max(1, min(batch_size, 10))

    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), effective_batch):
            batch = list(texts[start : start + effective_batch])
            batch_vecs = _call_dashscope_multimodal(
                base_api_url, api_key, cfg.EMBEDDING_MODEL, batch, dim
            )
            if len(batch) > 1 and len(batch_vecs) != len(batch):
                for single_text in batch:
                    single_vecs = _call_dashscope_multimodal(
                        base_api_url, api_key, cfg.EMBEDDING_MODEL, [single_text], dim
                    )
                    if len(single_vecs) != 1:
                        raise EmbeddingError(
                            f"DashScope 单条请求返回向量数量异常: expected 1, got {len(single_vecs)}"
                        )
                    vectors.append(single_vecs[0])
            else:
                if len(batch_vecs) != len(batch):
                    raise EmbeddingError(
                        f"DashScope 返回向量数量异常: expected {len(batch)}, got {len(batch_vecs)}"
                    )
                vectors.extend(batch_vecs)
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(f"调用 Embedding API 失败: {exc}") from exc

    return vectors


def mock_embed(seed_text: str, dim: int) -> list[float]:
    """Generate a deterministic, L2-normalized pseudo-random unit vector from SHA-256 seed."""
    if dim <= 0:
        raise ValueError(f"Embedding dimension must be positive, got {dim}")
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(digest, "big"))
    vec = [rng.gauss(0.0, 1.0) for _ in range(dim)]
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


def embed_texts(
    texts: Sequence[str],
    *,
    keys: Sequence[str] | None = None,
    mock: bool = False,
    settings: Settings | None = None,
    batch_size: int = 32,
) -> list[list[float]]:
    """Embed a sequence of texts using either deterministic mock vectors or OpenAI-compatible API.

    Args:
        texts: Texts to embed.
        keys: Optional identifiers (e.g. chunk_id) used as deterministic seeds in mock mode.
              Falls back to texts[i] if omitted.
        mock: When True, generate deterministic SHA-256 seeded L2-normalized vectors locally.
        settings: Optional Settings override.
        batch_size: Maximum texts per API request.
    """
    if not texts:
        return []

    cfg = settings or get_settings()
    dim = cfg.EMBEDDING_DIM

    if mock:
        seeds = keys if keys is not None else texts
        vectors = [mock_embed(seed, dim) for seed in seeds]
        return _validate_vectors(vectors, dim, "mock-sha256")

    if _is_local_fastembed(cfg):
        vectors = _embed_local_fastembed(texts, cfg, is_query=False, batch_size=batch_size)
        return _validate_vectors(vectors, dim, cfg.EMBEDDING_MODEL)

    api_key = (cfg.EMBEDDING_API_KEY or "").strip()
    if api_key in PLACEHOLDER_KEYS:
        raise EmbeddingError(
            "EMBEDDING_API_KEY 未配置，请在 .env 中设置有效的向量模型 API Key，或使用 --mock-embedding。"
        )

    if _is_dashscope_multimodal(cfg):
        vectors = _embed_dashscope_multimodal(
            texts, cfg, api_key, batch_size=min(batch_size, 10)
        )
        return _validate_vectors(vectors, dim, cfg.EMBEDDING_MODEL)

    client = OpenAI(
        api_key=api_key,
        base_url=cfg.EMBEDDING_BASE_URL,
        timeout=60.0,
    )

    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), batch_size):
            batch = list(texts[start : start + batch_size])
            resp = client.embeddings.create(model=cfg.EMBEDDING_MODEL, input=batch)
            sorted_data = sorted(resp.data, key=lambda item: item.index)
            for item in sorted_data:
                vec = list(item.embedding)
                vectors.append(vec)
        return _validate_vectors(vectors, dim, cfg.EMBEDDING_MODEL)
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(f"调用 Embedding API 失败: {exc}") from exc


def embed_query(
    query: str,
    *,
    mock: bool = False,
    settings: Settings | None = None,
) -> list[float]:
    """Embed a single search query."""
    cfg = settings or get_settings()
    if not mock and _is_local_fastembed(cfg):
        vectors = _embed_local_fastembed([query], cfg, is_query=True)
        return _validate_vectors(vectors, cfg.EMBEDDING_DIM, cfg.EMBEDDING_MODEL)[0]
    return embed_texts([query], keys=[query], mock=mock, settings=cfg)[0]
