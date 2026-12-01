"""Layered compliance prompts and context builders."""

from __future__ import annotations

from typing import Sequence

from backend.models import ChatFilters, ChatHistoryMessage, CitationItem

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
    """Format retrieved CitationItems into numbered context blocks for the LLM."""
    blocks: list[str] = []
    for c in citations:
        if c.doc_type == "standard":
            blocks.append(
                f"[{c.index}] (doc_type=standard)\n"
                f"标准号：{c.standard_no}\n"
                f"标准名称：《{c.doc_name}》\n"
                f"发布机构：{c.issuer}\n"
                f"实施日期：{c.effective_date}\n"
                f"官方链接：{c.official_url}\n"
                f"索引卡内容：\n{c.excerpt}"
            )
        else:
            blocks.append(
                f"[{c.index}] (doc_type=regulation)\n"
                f"法规名称：《{c.doc_name}》\n"
                f"条号：{c.article_no}\n"
                f"发文机关：{c.issuer}\n"
                f"路径：{c.breadcrumb}\n"
                f"条文原文：\n{c.excerpt}"
            )
    return "\n\n---\n\n".join(blocks)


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
