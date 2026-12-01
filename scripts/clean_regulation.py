"""Clean and normalize Chinese regulation HTML/JSON/text into contract-compliant Markdown."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

REQUIRED_FRONTMATTER_FIELDS = (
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

_CN_NUM = r"[一二三四五六七八九十百零〇千\d]+"
_PART_LINE_RE = re.compile(rf"^(?:#{{1,4}}\s*)?(?:\*\*|__)?(第\s*{_CN_NUM}\s*编)(?:\s+(.*))?(?:\*\*|__)?$")
_CHAPTER_LINE_RE = re.compile(rf"^(?:#{{1,4}}\s*)?(?:\*\*|__)?(第\s*{_CN_NUM}\s*章|附\s*则)(?:\s+(.*))?(?:\*\*|__)?$")
_SECTION_LINE_RE = re.compile(rf"^(?:#{{1,4}}\s*)?(?:\*\*|__)?(第\s*{_CN_NUM}\s*节)(?:\s+(.*))?(?:\*\*|__)?$")
_ARTICLE_LINE_RE = re.compile(rf"^(?:\*\*|__)?(第\s*{_CN_NUM}\s*条)(?:\*\*|__)?(?:\s*(.*))?$")
_CLEANED_ARTICLE_RE = re.compile(rf"^\*\*第({_CN_NUM})条\*\*", re.MULTILINE)
_RAW_ARTICLE_RE = re.compile(rf"^(?:#{{1,4}}\s*)?第({_CN_NUM})条(?:\s|$)", re.MULTILINE)
_TOC_TITLE_RE = re.compile(r"^目\s*录$")

_CN_DIGITS = {
    "零": 0, "〇": 0,
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}

_NOISE_LINE_PATTERNS = (
    re.compile(r"^(?:分享到|扫一扫|打印本页|打印|关闭窗口|收藏本页|纠错|责任编辑|来源[:：]|发布时间[:：]|浏览次数[:：]|字体[:：]|【字体|【纠错|【责任编辑)"),
    re.compile(r"^(?:首页|当前位置[:：]|国家保密局网站\s*>>|网信中国|新华网|人民网)"),
    re.compile(r"^(?:海量资讯、精准解读|打开APP|您的评论|热门评论|最新评论|APP内打开|阅读下一篇|深度观察|编辑[:：])"),
    re.compile(r"^https?://\S+$"),
    re.compile(r"^[大中小\s|]+$"),
)

_STOP_FOOTER_PATTERNS = (
    re.compile(r"^附件[:：]"),
    re.compile(r"^附[:：]"),
    re.compile(r"^\d+\.\s*国家金融监督管理总局"),
    re.compile(r"^【纠错】"),
    re.compile(r"^【责任编辑"),
    re.compile(r"^海量资讯、精准解读"),
    re.compile(r"^编辑[:：]"),
    re.compile(r"^北京日报记者"),
    re.compile(r"^打开APP阅读全文"),
    re.compile(r"^阅读下一篇"),
    re.compile(r"^相关链接[:：]?"),
)

_CONTENT_SELECTORS = (
    "#UCAP-CONTENT",
    ".pages_content",
    "#zoom",
    ".rm_txt_con",
    "#rwb_zw",
    ".TRS_Editor",
    "#artibody",
    ".article",
    "#article",
    ".detail_content",
    ".article-content",
    ".content_txt",
    "article",
)

_BLOCK_TAGS = {
    "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "pre", "section", "article",
}


def _normalize_spaces(text: str) -> str:
    """Normalize full-width/non-breaking spaces and collapse internal runs of spaces."""
    text = text.replace("\u3000", " ").replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _compact_cjk_heading_spaces(prefix: str, title: str) -> str:
    """Normalize Chinese heading prefix (e.g., '第 一 章' -> '第一章') and title."""
    compact_prefix = re.sub(r"\s+", "", prefix)
    clean_title = _normalize_spaces(title)
    # Collapse single-character spacing like '总 则' -> '总则', '附 则' -> '附则'
    if re.fullmatch(r"[\u4e00-\u9fff](?:\s+[\u4e00-\u9fff])+", clean_title):
        clean_title = re.sub(r"\s+", "", clean_title)
    elif clean_title:
        clean_title = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff](?:\s|$))", "", clean_title)
    return f"{compact_prefix} {clean_title}".strip() if clean_title else compact_prefix


def _unwrap_json_if_needed(raw_text: str) -> str:
    """Extract HTML/text body if raw_text is a JSON API payload (e.g. NFRA SelectByDocId)."""
    stripped = raw_text.lstrip("\ufeff").strip()
    if not stripped.startswith("{"):
        return raw_text
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return raw_text
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("docClob"), str):
            return data["docClob"]
        if isinstance(payload.get("docClob"), str):
            return payload["docClob"]
    return raw_text


def _extract_block_lines(root: Tag) -> list[str]:
    """Extract paragraph/block lines without inserting newlines between inline spans."""
    lines: list[str] = []

    def walk(node: Tag) -> None:
        children = [c for c in node.children if not (isinstance(c, NavigableString) and not str(c).strip())]
        has_block_child = any(isinstance(c, Tag) and c.name in _BLOCK_TAGS for c in children)
        if node.name in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote", "pre") or (
            node.name in _BLOCK_TAGS and not has_block_child
        ):
            for br in node.find_all("br"):
                br.replace_with("\n")
            txt = node.get_text("", strip=False)
            for sub in txt.splitlines():
                norm = _normalize_spaces(sub)
                if norm:
                    lines.append(norm)
            return

        for child in node.children:
            if isinstance(child, Tag):
                walk(child)
            elif isinstance(child, NavigableString):
                norm = _normalize_spaces(str(child))
                if norm:
                    lines.append(norm)

    walk(root)
    return lines


def _html_to_lines(raw_html: str) -> list[str]:
    """Strip HTML tags/comments/noise and extract clean lines using Python's html.parser."""
    soup = BeautifulSoup(raw_html, "html.parser")
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()
    for tag in soup(["script", "style", "xml", "head", "nav", "header", "footer", "aside", "noscript", "form", "button"]):
        tag.decompose()

    # Remove common navigation/share/comment containers by id/class
    noise_tokens = ("bdshare", "bshare", "share", "breadcrumb", "pages_print", "qr-code", "qrcode", "comment", "hot-news", "recommend")
    for el in list(soup.find_all(True)):
        if getattr(el, "attrs", None) is None:
            continue
        attrs_text = " ".join(
            [str(el.get("id") or ""), " ".join(el.get("class") or [])]
        ).lower()
        if any(tok in attrs_text for tok in noise_tokens):
            el.decompose()

    container: Tag | None = None
    for sel in _CONTENT_SELECTORS:
        candidate = soup.select_one(sel)
        if candidate and len(candidate.get_text(strip=True)) > 400:
            container = candidate
            break

    if container is None:
        container = soup.body if soup.body is not None else soup

    return _extract_block_lines(container)


def _strip_frontmatter_if_present(text: str) -> str:
    """Strip any existing YAML frontmatter so clean_regulation_text is idempotent."""
    m = re.match(r"\A---\r?\n.*?\r?\n---\r?\n?(.*)\Z", text.lstrip("\ufeff"), re.DOTALL)
    return m.group(1) if m else text


def _raw_to_lines(raw_text: str) -> list[str]:
    """Convert raw HTML/JSON/text into normalized candidate lines."""
    unwrapped = _unwrap_json_if_needed(raw_text)
    unwrapped = _strip_frontmatter_if_present(unwrapped)
    unwrapped = html.unescape(unwrapped)
    # Rejoin broken Chinese heading/article markers split across lines
    unwrapped = re.sub(
        rf"第\s*\r?\n\s*({_CN_NUM})\s*\r?\n\s*(编|章|节|条)",
        r"第\1\2",
        unwrapped,
    )

    if re.search(r"<(?:html|body|div|p|br|span|strong|h[1-6]|table)\b", unwrapped, re.IGNORECASE):
        return _html_to_lines(unwrapped)

    return [_normalize_spaces(ln) for ln in unwrapped.splitlines() if _normalize_spaces(ln)]


def _is_first_article(line: str) -> bool:
    """Return True if line starts with 第一条 (or 第1条)."""
    m = _ARTICLE_LINE_RE.match(line)
    if not m:
        return False
    art = re.sub(r"\s+", "", m.group(1))
    return art in ("第一条", "第1条")


def _find_body_start_index(lines: list[str]) -> int:
    """Locate start of actual legal structure, skipping TOC/news/circular preambles."""
    first_art_idx: int | None = None
    for i, ln in enumerate(lines):
        if _is_first_article(ln):
            first_art_idx = i
            break

    if first_art_idx is None:
        return 0

    # Walk backwards immediately from 第一条 to include its enclosing 节/章/编 headings
    start_idx = first_art_idx
    seen_levels: set[str] = set()
    j = first_art_idx - 1
    while j >= 0:
        cand = lines[j]
        if _TOC_TITLE_RE.match(cand):
            break
        if _SECTION_LINE_RE.match(cand) and "section" not in seen_levels:
            seen_levels.add("section")
            start_idx = j
            j -= 1
            continue
        if _CHAPTER_LINE_RE.match(cand) and "chapter" not in seen_levels:
            seen_levels.add("chapter")
            start_idx = j
            j -= 1
            continue
        if _PART_LINE_RE.match(cand) and "part" not in seen_levels:
            seen_levels.add("part")
            start_idx = j
            j -= 1
            continue
        break
    return start_idx


def _format_frontmatter(metadata: dict[str, Any]) -> str:
    """Serialize exact 9-field YAML frontmatter per docs/CONTRACTS.md §3.2."""
    missing = [f for f in REQUIRED_FRONTMATTER_FIELDS if f not in metadata]
    if missing:
        raise ValueError(f"Missing required metadata fields: {', '.join(missing)}")

    lines = ["---"]
    for field in REQUIRED_FRONTMATTER_FIELDS:
        val = metadata.get(field)
        s_val = "" if val is None else str(val).strip()
        lines.append(f"{field}: {json.dumps(s_val, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines)


def clean_regulation_text(raw_text: str, metadata: dict[str, Any]) -> str:
    """Clean raw regulation HTML/JSON/text and return Markdown with 9-field YAML frontmatter."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("raw_text must be a non-empty string")

    lines = _raw_to_lines(raw_text)
    start_idx = _find_body_start_index(lines)
    body_lines = lines[start_idx:]

    blocks: list[str] = []
    article_buf: list[str] = []
    pending_article_no: str | None = None

    def flush_article() -> None:
        nonlocal pending_article_no
        if pending_article_no is not None:
            if article_buf:
                first = article_buf[0]
                rest = article_buf[1:]
                head = f"**{pending_article_no}** {first}"
                blocks.append("\n".join([head, *rest]))
            else:
                blocks.append(f"**{pending_article_no}**")
            article_buf.clear()
            pending_article_no = None

    for ln in body_lines:
        if any(pat.match(ln) for pat in _STOP_FOOTER_PATTERNS):
            break
        if any(pat.match(ln) for pat in _NOISE_LINE_PATTERNS):
            continue
        if ln in ("---", "***", "___"):
            continue

        m_art = _ARTICLE_LINE_RE.match(ln)
        if m_art:
            flush_article()
            pending_article_no = re.sub(r"\s+", "", m_art.group(1))
            first_text = _normalize_spaces(m_art.group(2) or "")
            if first_text:
                article_buf.append(first_text)
            continue

        m_part = _PART_LINE_RE.match(ln)
        if m_part:
            flush_article()
            blocks.append(f"# {_compact_cjk_heading_spaces(m_part.group(1), m_part.group(2) or '')}")
            continue

        m_chap = _CHAPTER_LINE_RE.match(ln)
        if m_chap:
            flush_article()
            blocks.append(f"## {_compact_cjk_heading_spaces(m_chap.group(1), m_chap.group(2) or '')}")
            continue

        m_sec = _SECTION_LINE_RE.match(ln)
        if m_sec:
            flush_article()
            blocks.append(f"### {_compact_cjk_heading_spaces(m_sec.group(1), m_sec.group(2) or '')}")
            continue

        if pending_article_no is not None:
            article_buf.append(ln)

    flush_article()

    if not blocks or not any(b.startswith("**第") for b in blocks):
        raise ValueError(f"{metadata.get('doc_id', '<unknown>')}: no legal articles found after cleaning")

    frontmatter = _format_frontmatter(metadata)
    body = "\n\n".join(blocks).strip()
    return f"{frontmatter}\n\n{body}\n"


def _cn_to_int(text: str) -> int | None:
    """Convert Chinese or Arabic numeral string (e.g. '八十一', '31') to int."""
    s = re.sub(r"\s+", "", text or "")
    if not s:
        return None
    if s.isdigit():
        return int(s)

    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if current == 0 and unit == 10 and total == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return None
    return total + current


def check_article_continuity(markdown_text: str) -> dict[str, Any]:
    """Verify consecutive article numbering (第一条..第N条) in regulation Markdown.

    Returns a dict with ``ok``, ``count``, ``first``, ``last``, ``missing``,
    ``duplicates``, and ``out_of_order`` keys.
    """
    body = _strip_frontmatter_if_present(markdown_text)
    matches = _CLEANED_ARTICLE_RE.findall(body)
    if not matches:
        matches = _RAW_ARTICLE_RE.findall(body)

    nums: list[int] = []
    unparsed: list[str] = []
    for raw_num in matches:
        val = _cn_to_int(raw_num)
        if val is None:
            unparsed.append(raw_num)
        else:
            nums.append(val)

    if not nums:
        return {
            "ok": False,
            "count": 0,
            "first": None,
            "last": None,
            "missing": [],
            "duplicates": [],
            "out_of_order": [],
            "unparsed": unparsed,
        }

    seen: set[int] = set()
    duplicates: list[int] = []
    out_of_order: list[tuple[int, int]] = []
    prev: int | None = None
    for n in nums:
        if n in seen and n not in duplicates:
            duplicates.append(n)
        seen.add(n)
        if prev is not None and n <= prev:
            out_of_order.append((prev, n))
        prev = n

    max_num = max(nums)
    missing = [i for i in range(1, max_num + 1) if i not in seen]
    ok = (
        nums[0] == 1
        and not missing
        and not duplicates
        and not out_of_order
        and not unparsed
    )
    return {
        "ok": ok,
        "count": len(nums),
        "first": nums[0],
        "last": nums[-1],
        "missing": missing,
        "duplicates": sorted(duplicates),
        "out_of_order": out_of_order,
        "unparsed": unparsed,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Clean regulation HTML/text into structured Markdown.")
    parser.add_argument("--input", required=True, help="Path to raw HTML/JSON/TXT input file.")
    parser.add_argument("--output", required=True, help="Path to output Markdown file.")
    parser.add_argument("--meta-json", help="Optional JSON file containing metadata dict.")
    parser.add_argument(
        "--check-continuity",
        action="store_true",
        help="Verify consecutive article numbering after cleaning and fail if gaps are found.",
    )
    for field in REQUIRED_FRONTMATTER_FIELDS:
        parser.add_argument(f"--{field.replace('_', '-')}", default=None, help=f"Metadata field '{field}'.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    metadata: dict[str, Any] = {}
    if args.meta_json:
        metadata = json.loads(Path(args.meta_json).read_text(encoding="utf-8"))

    for field in REQUIRED_FRONTMATTER_FIELDS:
        cli_val = getattr(args, field)
        if cli_val is not None:
            metadata[field] = cli_val

    raw_bytes = Path(args.input).read_bytes()
    raw_text: str | None = None
    for enc in ("utf-8", "gb18030"):
        try:
            cand = raw_bytes.decode(enc)
            if enc == "utf-8" and re.search(r"charset\s*=\s*(?:gb2312|gbk)", cand[:2048], re.IGNORECASE):
                continue
            raw_text = cand
            break
        except UnicodeDecodeError:
            continue
    if raw_text is None:
        raw_text = raw_bytes.decode("utf-8", errors="replace")

    cleaned = clean_regulation_text(raw_text, metadata)
    continuity = check_article_continuity(cleaned)
    if args.check_continuity and not continuity["ok"]:
        print(f"Article continuity check failed: {continuity}", file=sys.stderr)
        return 1

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(cleaned, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
