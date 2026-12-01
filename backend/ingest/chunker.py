"""Chinese legal text and standard index card chunker."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Sequence

import yaml

from backend.models import ChunkPayload
from backend.textutil import cn_to_int, content_hash16

logger = logging.getLogger(__name__)

MAX_CHUNK_CHARS = 800

REQUIRED_REGULATION_FIELDS = (
    "doc_id",
    "doc_name",
    "doc_number",
    "issuer",
    "domain",
    "category",
    "effective_date",
    "status",
    "source_url",
)

REQUIRED_STANDARD_FIELDS = (
    "standard_id",
    "standard_no",
    "name",
    "issuer",
    "publish_date",
    "implement_date",
    "status",
    "scope",
    "summary",
    "keywords",
    "official_url",
)

PART_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:\*\*|__)?(第[一二三四五六七八九十百零千\d]+编(?:\s+.*)?)(?:\*\*|__)?$"
)
CHAPTER_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:\*\*|__)?(第[一二三四五六七八九十百零千\d]+章(?:\s+.*)?|附\s*则)(?:\*\*|__)?$"
)
SECTION_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:\*\*|__)?(第[一二三四五六七八九十百零千\d]+节(?:\s+.*)?)(?:\*\*|__)?$"
)
ARTICLE_RE = re.compile(
    r"^(?:(?:\*\*|__)(第[一二三四五六七八九十百零千\d]+条)(?:\*\*|__)\s*(.*)|(第[一二三四五六七八九十百零千\d]+条)(?:\s+(.*)|$))"
)
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", re.DOTALL)


def _clean_heading(text: str) -> str:
    """Normalize whitespace and strip trailing markdown markers from heading text."""
    cleaned = text.strip().strip("*_").strip()
    return re.sub(r"\s+", " ", cleaned)


def parse_regulation_markdown(content: str, source_name: str = "<memory>") -> tuple[dict[str, str], str]:
    """Parse YAML frontmatter and body from regulation Markdown content."""
    match = FRONTMATTER_RE.match(content.lstrip("\ufeff"))
    if not match:
        raise ValueError(f"{source_name}: missing or malformed YAML frontmatter")

    raw_yaml, body = match.group(1), match.group(2)
    parsed = yaml.safe_load(raw_yaml)
    if not isinstance(parsed, dict):
        raise ValueError(f"{source_name}: frontmatter must be a YAML mapping")

    metadata: dict[str, str] = {}
    missing = [f for f in REQUIRED_REGULATION_FIELDS if f not in parsed]
    if missing:
        raise ValueError(f"{source_name}: missing frontmatter fields: {', '.join(missing)}")

    for field in REQUIRED_REGULATION_FIELDS:
        val = parsed.get(field)
        metadata[field] = "" if val is None else str(val).strip()

    if not metadata["doc_id"] or not metadata["doc_name"] or not metadata["issuer"]:
        raise ValueError(f"{source_name}: doc_id, doc_name, and issuer must be non-empty")

    return metadata, body


def parse_regulation_file(path: Path) -> tuple[dict[str, str], str]:
    """Read and parse a regulation Markdown file."""
    content = path.read_text(encoding="utf-8")
    return parse_regulation_markdown(content, source_name=path.name)


def _split_long_paragraph(paragraph: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split an oversized paragraph along Chinese sentence boundaries (。/；)."""
    if len(paragraph) <= max_chars:
        return [paragraph]

    sentences = [s for s in re.split(r"(?<=[。；])", paragraph) if s]
    segments: list[str] = []
    current = ""

    for sent in sentences:
        if len(sent) > max_chars:
            if current:
                segments.append(current)
                current = ""
            for i in range(0, len(sent), max_chars):
                segments.append(sent[i : i + max_chars])
            continue

        if not current:
            current = sent
        elif len(current) + len(sent) <= max_chars:
            current += sent
        else:
            segments.append(current)
            current = sent

    if current:
        segments.append(current)

    return segments


def _split_article_excerpt(raw_excerpt: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split article text > max_chars by paragraph (款), then by sentence if needed."""
    if len(raw_excerpt) <= max_chars:
        return [raw_excerpt]

    paragraphs = [p.strip() for p in raw_excerpt.splitlines() if p.strip()]
    units: list[str] = []
    for para in paragraphs:
        units.extend(_split_long_paragraph(para, max_chars=max_chars))

    parts: list[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
        elif len(current) + 1 + len(unit) <= max_chars:
            current = f"{current}\n{unit}"
        else:
            parts.append(current)
            current = unit

    if current:
        parts.append(current)

    return parts


def _build_breadcrumb(
    doc_name: str,
    part: str | None,
    chapter: str | None,
    section: str | None,
    article_no: str,
) -> str:
    """Build hierarchical breadcrumb string skipping absent levels."""
    levels = [f"《{doc_name}》"]
    for level in (part, chapter, section, article_no):
        if level:
            levels.append(level)
    return " > ".join(levels)


def chunk_regulation_text(metadata: dict[str, str], body: str) -> list[ChunkPayload]:
    """Split regulation body into hierarchical article chunks."""
    doc_id = metadata["doc_id"]
    doc_name = metadata["doc_name"]

    current_part: str | None = None
    current_chapter: str | None = None
    current_section: str | None = None

    articles: list[tuple[str | None, str | None, str | None, str, list[str]]] = []
    active_article: tuple[str | None, str | None, str | None, str, list[str]] | None = None

    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # Skip horizontal rules or standalone document title headings before/between sections
        if line in ("---", "***", "___"):
            continue

        m_art = ARTICLE_RE.match(line)
        if m_art:
            if active_article is not None:
                articles.append(active_article)
            article_no = (m_art.group(1) or m_art.group(3)).strip()
            first_text = (m_art.group(2) if m_art.group(1) else m_art.group(4)) or ""
            first_text = first_text.strip()
            lines_buf = [first_text] if first_text else []
            active_article = (
                current_part,
                current_chapter,
                current_section,
                article_no,
                lines_buf,
            )
            continue

        m_part = PART_RE.match(line)
        if m_part:
            if active_article is not None:
                articles.append(active_article)
                active_article = None
            current_part = _clean_heading(m_part.group(1))
            current_chapter = None
            current_section = None
            continue

        m_chap = CHAPTER_RE.match(line)
        if m_chap:
            if active_article is not None:
                articles.append(active_article)
                active_article = None
            current_chapter = _clean_heading(m_chap.group(1))
            current_section = None
            continue

        m_sec = SECTION_RE.match(line)
        if m_sec:
            if active_article is not None:
                articles.append(active_article)
                active_article = None
            current_section = _clean_heading(m_sec.group(1))
            continue

        # Ignore top-level document title headings (# 《...》 or # 法规名称)
        if line.startswith("#") and active_article is None:
            continue

        if active_article is not None:
            active_article[4].append(line)

    if active_article is not None:
        articles.append(active_article)

    if not articles:
        raise ValueError(f"{doc_id}: no articles (第X条) found in regulation body")

    chunks: list[ChunkPayload] = []
    url_verified_raw = metadata.get("url_verified", True)
    url_verified = (
        url_verified_raw.lower() != "false"
        if isinstance(url_verified_raw, str)
        else bool(url_verified_raw)
    )
    for seq, (part, chapter, section, article_no, lines_buf) in enumerate(articles, start=1):
        raw_excerpt = "\n".join(lines_buf).strip()
        if not raw_excerpt:
            raw_excerpt = article_no
        article_num = cn_to_int(article_no) or 0
        base_breadcrumb = _build_breadcrumb(doc_name, part, chapter, section, article_no)
        excerpts = _split_article_excerpt(raw_excerpt, max_chars=MAX_CHUNK_CHARS)

        if len(excerpts) == 1:
            chunk_id = f"{doc_id}::art_{seq:04d}"
            breadcrumb = base_breadcrumb
            full_text = f"{breadcrumb}\n{excerpts[0]}"
            chunks.append(
                ChunkPayload(
                    chunk_id=chunk_id,
                    doc_type="regulation",
                    doc_id=doc_id,
                    doc_name=doc_name,
                    doc_number=metadata["doc_number"],
                    issuer=metadata["issuer"],
                    domain=metadata["domain"],
                    category=metadata["category"],
                    effective_date=metadata["effective_date"],
                    status=metadata["status"],
                    breadcrumb=breadcrumb,
                    article_no=article_no,
                    text=full_text,
                    raw_excerpt=excerpts[0],
                    standard_no="",
                    official_url="",
                    source_url=metadata["source_url"],
                    keywords=[],
                    article_num=article_num,
                    url_verified=url_verified,
                    text_hash=content_hash16(full_text),
                )
            )
        else:
            for part_idx, excerpt_part in enumerate(excerpts, start=1):
                chunk_id = f"{doc_id}::art_{seq:04d}_p{part_idx}"
                breadcrumb = f"{base_breadcrumb}（第{part_idx}段）"
                full_text = f"{breadcrumb}\n{excerpt_part}"
                chunks.append(
                    ChunkPayload(
                        chunk_id=chunk_id,
                        doc_type="regulation",
                        doc_id=doc_id,
                        doc_name=doc_name,
                        doc_number=metadata["doc_number"],
                        issuer=metadata["issuer"],
                        domain=metadata["domain"],
                        category=metadata["category"],
                        effective_date=metadata["effective_date"],
                        status=metadata["status"],
                        breadcrumb=breadcrumb,
                        article_no=article_no,
                        text=full_text,
                        raw_excerpt=excerpt_part,
                        standard_no="",
                        official_url="",
                        source_url=metadata["source_url"],
                        keywords=[],
                        article_num=article_num,
                        url_verified=url_verified,
                        text_hash=content_hash16(full_text),
                    )
                )

    return chunks


def chunk_regulation_file(path: Path) -> list[ChunkPayload]:
    """Parse and chunk a single regulation Markdown file."""
    metadata, body = parse_regulation_file(path)
    return chunk_regulation_text(metadata, body)


def parse_standards_file(path: Path) -> list[dict[str, Any]]:
    """Load and validate standard index cards from data/standards/standards.json."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("standards"), list):
        raise ValueError(f"{path.name}: top-level object must contain 'standards' list")

    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw["standards"]):
        if not isinstance(entry, dict):
            raise ValueError(f"{path.name}: standards[{idx}] must be an object")
        missing = [f for f in REQUIRED_STANDARD_FIELDS if f not in entry]
        if missing:
            raise ValueError(
                f"{path.name}: standards[{idx}] missing fields: {', '.join(missing)}"
            )
        items.append(entry)
    return items


def chunk_standards_file(path: Path) -> list[ChunkPayload]:
    """Generate one ChunkPayload per standard index card."""
    items = parse_standards_file(path)
    chunks: list[ChunkPayload] = []
    for item in items:
        standard_id = str(item["standard_id"]).strip()
        standard_no = str(item["standard_no"]).strip()
        name = str(item["name"]).strip()
        issuer = str(item["issuer"]).strip()
        implement_date = str(item["implement_date"]).strip()
        status = str(item["status"]).strip()
        scope = str(item["scope"]).strip()
        summary = str(item["summary"]).strip()
        keywords = [str(k).strip() for k in item.get("keywords", []) if str(k).strip()]
        official_url = str(item["official_url"]).strip()
        url_verified = bool(item.get("url_verified", True))

        is_national = standard_no.upper().startswith("GB")
        category = "国家标准" if is_national else "金融行业标准"
        domain = "通用/金融" if is_national else "金融业"

        breadcrumb = f"[标准索引卡] {standard_no} {name}"
        raw_excerpt = (
            f"适用范围：{scope}\n"
            f"内容摘要：{summary}\n"
            f"关键词：{'、'.join(keywords)}"
        )
        text = f"{breadcrumb}\n发布机构：{issuer}\n{raw_excerpt}"

        chunks.append(
            ChunkPayload(
                chunk_id=f"std::{standard_id}",
                doc_type="standard",
                doc_id=standard_id,
                doc_name=name,
                doc_number=standard_no,
                issuer=issuer,
                domain=domain,
                category=category,
                effective_date=implement_date,
                status=status,
                breadcrumb=breadcrumb,
                article_no="",
                text=text,
                raw_excerpt=raw_excerpt,
                standard_no=standard_no,
                official_url=official_url,
                source_url="",
                keywords=keywords,
                article_num=0,
                url_verified=url_verified,
                text_hash=content_hash16(text),
            )
        )
    return chunks


def check_article_continuity(chunks: Sequence[ChunkPayload]) -> list[str]:
    """Check regulation chunks per doc_id for missing/non-consecutive article numbers, logging warnings."""
    articles_by_doc: dict[str, set[int]] = {}
    for chunk in chunks:
        if chunk.doc_type != "regulation":
            continue
        art_num = chunk.article_num or (cn_to_int(chunk.article_no) or 0)
        if art_num > 0:
            articles_by_doc.setdefault(chunk.doc_id, set()).add(art_num)

    warnings_list: list[str] = []
    for doc_id, num_set in sorted(articles_by_doc.items()):
        nums = sorted(num_set)
        if not nums:
            continue
        if nums[0] != 1:
            msg = f"{doc_id}: article numbering starts at {nums[0]} instead of 1"
            logger.warning(msg)
            warnings_list.append(msg)
        for prev, curr in zip(nums, nums[1:]):
            if curr != prev + 1:
                missing_range = (
                    str(prev + 1)
                    if curr == prev + 2
                    else f"{prev + 1}-{curr - 1}"
                )
                msg = f"{doc_id}: article continuity gap between {prev} and {curr} (missing {missing_range})"
                logger.warning(msg)
                warnings_list.append(msg)
    return warnings_list
