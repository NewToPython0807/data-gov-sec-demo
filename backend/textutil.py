"""Chinese legal text utilities: numerals, title aliases, tokenization, masking, hashing."""

from __future__ import annotations

import hashlib
import re
from typing import Mapping

import jieba

_CN_DIGITS: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_CN_UNITS: dict[str, int] = {
    "十": 10,
    "百": 100,
    "千": 1000,
}

_CN_SECTION_UNITS: dict[str, int] = {
    "万": 10_000,
    "亿": 100_000_000,
}

_ARTICLE_WRAPPER_RE = re.compile(
    r"^第([0-9一二两三四五六七八九十百千零〇]+)[条章节款项]$"
)

_TITLE_STRIP_TOKENS = (
    "《",
    "》",
    "（2025年修正）",
    "(2025年修正)",
    "中华人民共和国",
)

# Normalized title -> doc_id mapping for all 9 Tier-1 regulations.
DOC_ALIASES: dict[str, str] = {
    # 1. dsl_2021
    "数据安全法": "dsl_2021",
    "数安法": "dsl_2021",
    # 2. pipl_2021
    "个人信息保护法": "pipl_2021",
    "个保法": "pipl_2021",
    # 3. ndsr_2024
    "网络数据安全管理条例": "ndsr_2024",
    "网络数据安全条例": "ndsr_2024",
    "网数条例": "ndsr_2024",
    # 4. nfra_ds_2024
    "银行保险机构数据安全管理办法": "nfra_ds_2024",
    "银保机构数据安全管理办法": "nfra_ds_2024",
    "金监总局数据安全管理办法": "nfra_ds_2024",
    "金融监管总局数据安全管理办法": "nfra_ds_2024",
    # 5. cbirc_dg_2018
    "银行业金融机构数据治理指引": "cbirc_dg_2018",
    "银行数据治理指引": "cbirc_dg_2018",
    "数据治理指引": "cbirc_dg_2018",
    # 6. pboc_ds_2025
    "中国人民银行业务领域数据安全管理办法": "pboc_ds_2025",
    "人行业务领域数据安全管理办法": "pboc_ds_2025",
    "人民银行业务领域数据安全管理办法": "pboc_ds_2025",
    "人行数据安全管理办法": "pboc_ds_2025",
    "人民银行数据安全管理办法": "pboc_ds_2025",
    # 7. cac_cbdf_2024
    "促进和规范数据跨境流动规定": "cac_cbdf_2024",
    "数据跨境流动规定": "cac_cbdf_2024",
    "网信办数据跨境流动规定": "cac_cbdf_2024",
    # 8. csl_2025
    "网络安全法": "csl_2025",
    "网安法": "csl_2025",
    # 9. pbc_consumer_2020
    "中国人民银行金融消费者权益保护实施办法": "pbc_consumer_2020",
    "金融消费者权益保护实施办法": "pbc_consumer_2020",
    "人民银行金融消费者权益保护实施办法": "pbc_consumer_2020",
    "金融消保实施办法": "pbc_consumer_2020",
    "人行消保办法": "pbc_consumer_2020",
}

ENTITY_DOC_PREFERENCE: dict[tuple[str, ...], tuple[str, ...]] = {
    ("商业银行", "银行业", "银行保险机构", "银行"): ("nfra_ds_2024", "cbirc_dg_2018"),
    ("保险机构", "保险公司", "保险"): ("nfra_ds_2024",),
    ("支付机构", "金融消费者", "消费者"): ("pbc_consumer_2020",),
    ("证券", "基金", "信托", "期货"): (),
}

STOPWORDS = frozenset(
    {
        "的", "了", "呢", "吗", "啊", "吧", "呀", "着", "过", "地", "得",
        "和", "与", "及", "或", "而", "并", "在", "是", "有", "对", "为",
        "等", "中", "之", "也", "都", "就", "很", "太", "更", "我", "你",
        "他", "她", "它", "我们", "你们", "这", "那", "哪", "什么", "怎么",
        "怎样", "如何", "为何", "为什么", "哪些", "多少", "请问", "一下",
        "a", "an", "the", "is", "are", "of", "in", "to", "for", "and", "or",
    }
)

_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_STRUCT_ARTICLE_RE = re.compile(r"第[0-9一二两三四五六七八九十百千零〇]+(?:条|章|节|款|项)")
_STRUCT_STD_RE = re.compile(r"[A-Za-z]{2,4}/T\s*\d{2,5}(?:[—\-－]\d{2,4})?")
_STRUCT_DCMM_RE = re.compile(r"\bDCMM\b", re.IGNORECASE)
_STRUCT_ALNUM_ID_RE = re.compile(r"\b(?:[A-Za-z]+\d+[A-Za-z0-9_-]*|\d+[A-Za-z]+[A-Za-z0-9_-]*)\b")
_SECRET_SK_RE = re.compile(r"sk-[A-Za-z0-9._-]{8,}")


def cn_to_int(text: str) -> int | None:
    """Convert Chinese numerals (e.g. '三十一', '一百零五') and Arabic digits ('31') to int."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s:
        return None

    m_wrapper = _ARTICLE_WRAPPER_RE.match(s)
    if m_wrapper:
        s = m_wrapper.group(1)

    if s.isdigit():
        return int(s)

    if s in ("零", "〇"):
        return 0

    total = 0
    section = 0
    num = 0
    has_digit_or_unit = False

    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
            has_digit_or_unit = True
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if num == 0 and ch == "十":
                num = 1
            elif num == 0:
                return None
            section += num * unit
            num = 0
            has_digit_or_unit = True
        elif ch in _CN_SECTION_UNITS:
            sec_unit = _CN_SECTION_UNITS[ch]
            section += num
            if section == 0:
                return None
            total += section * sec_unit
            section = 0
            num = 0
            has_digit_or_unit = True
        else:
            return None

    if not has_digit_or_unit:
        return None

    return total + section + num


def normalize_title(title: str) -> str:
    """Strip 《》, 中华人民共和国, (2025年修正), （2025年修正）, and all whitespace."""
    if not title:
        return ""
    out = title
    for token in _TITLE_STRIP_TOKENS:
        out = out.replace(token, "")
    out = re.sub(r"\s+", "", out)
    return out


def resolve_title(
    title: str,
    alias_map: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve a regulation/standard title to its doc_id using normalized exact lookup."""
    norm = normalize_title(title)
    if not norm:
        return None

    effective = alias_map if alias_map is not None else DOC_ALIASES
    if norm in effective:
        return effective[norm]

    norm_lower = norm.lower()
    for key, doc_id in effective.items():
        if normalize_title(key).lower() == norm_lower:
            return doc_id
    return None


def tokenize_legal_zh(text: str) -> list[str]:
    """Extract legal/standard structured tokens first, then run jieba search tokenization."""
    if not text:
        return []

    tokens: list[str] = []
    seen_struct: set[str] = set()

    def _add_struct(tok: str) -> None:
        cleaned = tok.strip().lower()
        if cleaned and cleaned not in seen_struct:
            seen_struct.add(cleaned)
            tokens.append(cleaned)

    for m in _STRUCT_ARTICLE_RE.finditer(text):
        raw = m.group(0)
        _add_struct(raw)
        if raw.endswith("条"):
            num = cn_to_int(raw)
            if num is not None and num > 0:
                _add_struct(f"第{num}条")

    for m in _STRUCT_STD_RE.finditer(text):
        raw = m.group(0)
        normalized = re.sub(r"\s+", " ", raw).replace("—", "-").replace("－", "-").strip()
        normalized = re.sub(r"([A-Za-z]{2,4}/T)\s*(\d+)", r"\1 \2", normalized)
        _add_struct(normalized)
        _add_struct(normalized.replace(" ", ""))
        base_part = re.split(r"[-—－]", normalized)[0].strip()
        if base_part:
            _add_struct(base_part)

    for m in _STRUCT_DCMM_RE.finditer(text):
        _add_struct(m.group(0))

    for m in _STRUCT_ALNUM_ID_RE.finditer(text):
        _add_struct(m.group(0))

    for tok in jieba.lcut_for_search(text):
        cleaned = tok.strip().lower()
        if not cleaned or cleaned in STOPWORDS:
            continue
        if _PUNCT_ONLY_RE.match(cleaned):
            continue
        tokens.append(cleaned)

    return tokens


def mask_secrets(text: object) -> str:
    """Replace API keys matching sk-[A-Za-z0-9._-]{8,} with sk-***."""
    if text is None:
        return ""
    raw = text if isinstance(text, str) else str(text)
    return _SECRET_SK_RE.sub("sk-***", raw)


def content_hash16(text: str) -> str:
    """Return the first 16 hex characters of the UTF-8 SHA-256 digest."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
