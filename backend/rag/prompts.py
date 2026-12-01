"""Layered compliance prompts, rewrite gates, standard templates, and citation auditors."""

from __future__ import annotations

import re
from typing import Sequence

from backend.models import ChatFilters, ChatHistoryMessage, CitationItem
from backend.textutil import DOC_ALIASES, cn_to_int, normalize_title, resolve_title

REWRITE_SYSTEM_PROMPT = (
    "你是一个金融数据治理与数据安全知识库的检索改写助手。"
    "请根据对话历史，将用户的最新追问改写为一个独立、完整、适合法规与标准检索的中文查询句。"
    "保留关键的法规名称、机构名称、标准号及专业术语（如重要数据、数据分类分级、个人金融信息、出境评估等）。"
    "如果最新问题本身已经完整明确，可直接微调或原样输出。"
    "仅输出改写后的查询文本本身，不要添加任何解释、引号或前缀。"
)

COMPLIANCE_SYSTEM_PROMPT = """你是一位严谨的中国金融行业（聚焦银行业与保险业）数据治理与数据安全合规咨询助手。
你必须严格基于检索提供的【参考资料】回答用户问题，严禁编造任何法规名称、文号、条文编号、条文原文或标准正文内容。

请严格遵守以下分层输出格式与防幻觉规则：

1. **【法规依据】**（当【参考资料】中包含 `doc_type=regulation` 的法规条文时输出）：
   - 必须逐条严格依据召回的法规原文作答，禁止凭记忆补充或编造未在【参考资料】中出现的条款号。
   - 引用格式必须明确写出法规全称与条号（例如：`《银行保险机构数据安全管理办法》第四十五条`），并在对应论述句末标注与参考资料编号一致的行内引用标记 `[1]`、`[2]`。

2. **【参考标准】**（**仅当**【参考资料】中包含 `doc_type=standard` 的标准索引卡时才输出；若未召回标准索引卡，禁止输出本节）：
   - 格式必须包含：`{standard_no}《{doc_name}》`、基于索引卡摘要的适用要点说明，以及可点击链接 `[官方标准链接]({official_url})`，并在句末标注对应行内引用 `[n]`。
   - **绝对禁止**编造标准内部具体章节号（如“第 5.2.3 条”）、具体分级表项或标准正文原文，并可提示该标准仅提供索引卡摘要。

3. **【实践建议】**（**可选**，仅当用户问题明确询问落地实践、整改措施、实施步骤或最佳实践时输出；纯法条查询不要输出本节）：
   - 本节第一句话**必须**完整包含以下免责声明：
     `（以下为通用合规实践建议，非法定强制要求，具体实施请结合监管最新口径及机构内部法务合规评审。）`
   - 不得将通用实践伪装为监管强制条款，也不得为其编造法条编号。

4. **边界与拒答要求**：
   - 如果【参考资料】不足以回答用户的核心问题，请如实说明知识库检索依据不足，严禁硬编或猜测法条。
   - 引用标记 `[n]` 的编号必须与下方【参考资料】中的 `[n]` 一一对应，禁止引用不存在的编号。"""

_EXPLICIT_TARGET_RE = re.compile(
    r"(?:《[^》]{2,40}》|[A-Za-z]{2,4}/T\s*\d{2,5}|\bDCMM\b)",
    re.IGNORECASE,
)
_ANAPHORIC_PRONOUN_RE = re.compile(
    r"(?:^|\b|[，。？！\s])(?:它|其|该法|该办法|该条例|该指引|该规定|该标准|这个|那个|上述|前述|刚才|上面|前面)"
)
_FOLLOWUP_PREFIX_RE = re.compile(r"^(?:那|另外|还有|除了|其中|如果)")
_STD_DETAIL_ASK_RE = re.compile(
    r"(?:第\s*[0-9一二三四五六七八九十百.]+\s*[章节目条款]|具体(?:条款|条文|章节|内容|规定|要求)|原文|全文)"
)
_GENERATED_CITATION_RE = re.compile(
    r"《([^》]{2,40})》\s*第([0-9一二两三四五六七八九十百千零〇]+)条"
)


def needs_rewrite(query: str, history: Sequence[ChatHistoryMessage]) -> bool:
    """Decide whether a query needs LLM multi-turn rewriting (False for single-turn or self-contained topic switches)."""
    if not history:
        return False

    cleaned = query.strip()
    if not cleaned:
        return False

    # Explicit 《title》, standard number, or DCMM is self-contained (topic switch or direct lookup).
    if _EXPLICIT_TARGET_RE.search(cleaned):
        return False

    # Pronouns or continuation prefixes require multi-turn resolution.
    if _ANAPHORIC_PRONOUN_RE.search(cleaned) or _FOLLOWUP_PREFIX_RE.match(cleaned):
        return True

    # Very short follow-up fragments without explicit targets need context.
    if len(cleaned) <= 12:
        return True

    return False


def is_topic_switch(query: str, history: Sequence[ChatHistoryMessage]) -> bool:
    """Return True when history is non-empty and the new query introduces an independent target."""
    if not history:
        return False
    return bool(_EXPLICIT_TARGET_RE.search(query)) or not needs_rewrite(query, history)


def build_rewrite_messages(
    query: str,
    history: Sequence[ChatHistoryMessage],
    *,
    max_history_messages: int = 12,
) -> list[dict[str, str]]:
    """Build messages for multi-turn query rewriting."""
    trimmed = list(history)[-max_history_messages:]
    history_lines = []
    for msg in trimmed:
        role_label = "用户" if msg.role == "user" else "助手"
        content = msg.content.strip()
        if len(content) > 600:
            content = content[:600] + "..."
        history_lines.append(f"{role_label}: {content}")

    history_block = "\n".join(history_lines)
    user_prompt = (
        f"对话历史：\n{history_block}\n\n"
        f"最新追问：{query}\n\n"
        "请输出改写后的独立检索问句："
    )
    return [
        {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def format_context_for_prompt(citations: Sequence[CitationItem]) -> str:
    """Format retrieved CitationItems into separated [C*] and [S*] blocks preserving [1]..[n] indices."""
    reg_blocks: list[str] = []
    std_blocks: list[str] = []

    for c in citations:
        if c.doc_type == "standard":
            verify_note = "" if c.url_verified else "（链接待复核）"
            std_blocks.append(
                f"[{c.index}] [S{c.index}] (doc_type=standard)\n"
                f"标准号：{c.standard_no}\n"
                f"标准名称：《{c.doc_name}》\n"
                f"发布机构：{c.issuer}\n"
                f"实施日期：{c.effective_date}\n"
                f"官方链接：{c.official_url}{verify_note}\n"
                f"索引卡内容：\n{c.excerpt}"
            )
        else:
            reg_blocks.append(
                f"[{c.index}] [C{c.index}] (doc_type=regulation)\n"
                f"法规名称：《{c.doc_name}》\n"
                f"条号：{c.article_no}\n"
                f"发文机关：{c.issuer}\n"
                f"路径：{c.breadcrumb}\n"
                f"条文原文：\n{c.excerpt}"
            )

    sections: list[str] = []
    if reg_blocks:
        sections.append("=== 法规条文依据 [C*] ===\n" + "\n\n---\n\n".join(reg_blocks))
    if std_blocks:
        sections.append("=== 标准索引卡 [S*] ===\n" + "\n\n---\n\n".join(std_blocks))
    return "\n\n".join(sections)


def build_chat_messages(
    query: str,
    citations: Sequence[CitationItem],
    history: Sequence[ChatHistoryMessage],
    *,
    max_history_messages: int = 12,
) -> list[dict[str, str]]:
    """Build layered compliance QA messages with retrieved citations."""
    messages: list[dict[str, str]] = [{"role": "system", "content": COMPLIANCE_SYSTEM_PROMPT}]

    for msg in list(history)[-max_history_messages:]:
        messages.append({"role": msg.role, "content": msg.content})

    context_text = format_context_for_prompt(citations)
    has_regulations = any(c.doc_type == "regulation" for c in citations)
    has_standards = any(c.doc_type == "standard" for c in citations)

    guidance = []
    if not has_regulations:
        guidance.append("当前参考资料中不含法规条文（doc_type=regulation），请勿输出【法规依据】。")
    if not has_standards:
        guidance.append("当前参考资料中不含标准索引卡（doc_type=standard），请勿输出【参考标准】。")

    guidance_line = ("\n" + " ".join(guidance)) if guidance else ""

    user_content = (
        f"用户问题：{query}\n\n"
        f"【参考资料】（仅可使用以下编号与内容作答）：\n{context_text}"
        f"{guidance_line}"
    )
    messages.append({"role": "user", "content": user_content})
    return messages


def build_standard_card_answer(
    query: str,
    citations: Sequence[CitationItem],
) -> str:
    """Build deterministic structured answer when retrieved citations contain only standards."""
    asks_detail = bool(_STD_DETAIL_ASK_RE.search(query))
    lines: list[str] = []
    if asks_detail:
        lines.append("该标准全文未收录，仅提供标准信息与官方链接。")
        lines.append("")

    lines.append("**【参考标准】**")
    for c in citations:
        verify_note = "（链接待复核）" if not c.url_verified else ""
        url_part = (
            f"[官方标准链接]({c.official_url}){verify_note}"
            if c.official_url
            else f"暂无官方链接{verify_note}"
        )
        lines.append(
            f"- **{c.standard_no}《{c.doc_name}》** [{c.index}]\n"
            f"  - **发布机构**：{c.issuer} ｜ **实施日期**：{c.effective_date or '详见官方信息'} ｜ **状态**：{c.status or '现行有效'}\n"
            f"  - **索引摘要**：\n    " + c.excerpt.replace("\n", "\n    ") + f"\n"
            f"  - **官方链接**：{url_part}"
        )
    return "\n".join(lines)


def build_out_of_scope_message(
    out_of_scope_titles: Sequence[str],
    indexed_regulations: Sequence[str] | None = None,
) -> str:
    """Return explicit boundary refusal naming unindexed 《X》 titles and listing indexed KB laws."""
    titles_str = "、".join(f"《{t}》" for t in out_of_scope_titles)
    lines = [
        f"当前知识库暂未收录您提及的 {titles_str}，无法依据该法规原文作答，请以官方发布文本为准。"
    ]
    if indexed_regulations:
        lines.append("")
        lines.append("当前知识库已收录以下法规（可围绕这些法规继续提问）：")
        for reg_name in indexed_regulations:
            lines.append(f"- {reg_name}")
    return "\n".join(lines)


def build_no_coverage_message(filters: ChatFilters | None = None) -> str:
    """Return explicit boundary refusal message when no relevant KB coverage is found."""
    base = (
        "当前知识库（聚焦中国银行业与保险业数据治理及数据安全）中未检索到与您问题直接相关的法规条文或标准索引，"
        "无法给出确切合规依据。"
    )
    hints: list[str] = []
    if filters and (filters.doc_type or filters.issuer):
        active = []
        if filters.doc_type:
            active.append(f"文档类型={filters.doc_type}")
        if filters.issuer:
            active.append(f"发文机构={filters.issuer}")
        hints.append(f"您当前启用了筛选条件（{'，'.join(active)}），建议尝试放宽或清除筛选条件后重新提问。")
    else:
        hints.append("建议补充具体监管机构名称、业务场景（如分类分级、重要数据出境、个人金融信息保护）或核心关键词后重试。")
    return f"{base}\n\n" + "".join(hints)


def build_degraded_evidence_answer(
    citations: Sequence[CitationItem],
    *,
    already_started: bool = False,
) -> str:
    """Build fallback evidence listing when LLM generation fails or API key is missing."""
    prefix = "\n\n" if already_started else ""
    lines = [
        f"{prefix}> ⚠️ **模型生成服务暂时不可用，已切换至检索原文降级模式，请结合下方原始依据人工复核。**",
        "",
        "**【检索到的参考依据】**",
    ]
    for c in citations:
        if c.doc_type == "standard":
            verify_note = "（链接待复核）" if not c.url_verified else ""
            lines.append(
                f"- **[{c.index}] {c.standard_no}《{c.doc_name}》**（{c.issuer}）\n"
                f"  - 官方链接：{c.official_url}{verify_note}\n"
                f"  - {c.excerpt}"
            )
        else:
            lines.append(
                f"- **[{c.index}] 《{c.doc_name}》{c.article_no}**（{c.breadcrumb}）\n"
                f"  - {c.excerpt}"
            )
    return "\n".join(lines)


def validate_generated_citations(
    full_answer: str,
    citations: Sequence[CitationItem],
) -> list[str]:
    """Audit 《X》第Y条 references in full_answer against retrieved citations; return unretrieved ones."""
    if not full_answer:
        return []

    retrieved_by_doc_id: set[tuple[str, int]] = set()
    retrieved_by_norm_title: set[tuple[str, int]] = set()

    for c in citations:
        if c.doc_type != "regulation":
            continue
        art_num = c.article_num or (cn_to_int(c.article_no) or 0)
        if art_num <= 0:
            continue
        if c.doc_id:
            retrieved_by_doc_id.add((c.doc_id, art_num))
        norm_name = normalize_title(c.doc_name)
        if norm_name:
            retrieved_by_norm_title.add((norm_name, art_num))

    invalid_refs: list[str] = []
    seen: set[str] = set()
    for raw_title, raw_art in _GENERATED_CITATION_RE.findall(full_answer):
        art_num = cn_to_int(raw_art)
        if art_num is None or art_num <= 0:
            continue
        resolved_id = resolve_title(raw_title, DOC_ALIASES)
        norm_title = normalize_title(raw_title)

        is_valid = False
        if resolved_id and (resolved_id, art_num) in retrieved_by_doc_id:
            is_valid = True
        elif norm_title and (norm_title, art_num) in retrieved_by_norm_title:
            is_valid = True

        if not is_valid:
            ref_str = f"《{raw_title}》第{raw_art}条"
            if ref_str not in seen:
                seen.add(ref_str)
                invalid_refs.append(ref_str)

    return invalid_refs
