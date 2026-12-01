"""Structured JSONL logger with UTC+8 timestamps and secret masking."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.textutil import mask_secrets

TZ_UTC8 = timezone(timedelta(hours=8))


def utc8_now_iso() -> str:
    """Return current UTC+8 timestamp formatted as ISO-8601."""
    return datetime.now(TZ_UTC8).isoformat(timespec="seconds")


def sanitize_value(value: Any) -> Any:
    """Recursively mask secret patterns across strings, dicts, and sequences."""
    if isinstance(value, str):
        return mask_secrets(value)
    if isinstance(value, dict):
        return {mask_secrets(str(k)): sanitize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return mask_secrets(str(value))


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """Append one sanitized JSONL line to path, swallowing OSError cleanly."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = sanitize_value(record)
        line = mask_secrets(json.dumps(payload, ensure_ascii=False))
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def log_event(
    event: str,
    *,
    storage_dir: str | Path | None = None,
    settings: Settings | None = None,
    **fields: Any,
) -> None:
    """Write a structured UTC+8 JSONL event to {STORAGE_DIR}/logs/app.log."""
    try:
        resolved_storage = (
            Path(storage_dir)
            if storage_dir is not None
            else Path((settings or get_settings()).STORAGE_DIR)
        )
        log_path = resolved_storage / "logs" / "app.log"
        record: dict[str, Any] = {
            "ts": utc8_now_iso(),
            "event": event,
        }
        record.update(fields)
        append_jsonl(log_path, record)
    except OSError:
        pass
