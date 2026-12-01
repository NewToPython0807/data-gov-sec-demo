/* 金融数据治理与数据安全合规助手 — 前端 SPA 逻辑（Vanilla ES6） */
(() => {
  "use strict";

  const STORAGE_KEY = "fin_dg_sessions_v1";
  const MAX_QUERY_LEN = 2000;
  const MAX_HISTORY_MESSAGES = 20;
  const DEFAULT_TOP_K = 8;
  const DEFAULT_MIN_COSINE = 0.25;

  const STARTER_QUESTIONS = [
    {
      label: "精确法条定位",
      query: "《数据安全法》第31条对重要数据出境是怎么规定的？"
    },
    {
      label: "网络安全法等保要求",
      query: "《网络安全法》对网络运营者的网络安全等级保护义务怎么要求？"
    },
    {
      label: "DCMM 国家标准",
      query: "DCMM 是哪个国家标准？包含哪些能力域？"
    },
    {
      label: "银行数据分类分级",
      query: "银行保险机构开展数据分类分级有哪些法规和标准依据？"
    }
  ];

  // 应用状态
  const state = {
    sessions: [],
    activeSessionId: null,
    health: null,
    catalog: {
      regulations: [],
      standards: [],
      issuers: [],
      counts: { regulations: 0, standards: 0, total_chunks: 0 }
    },
    filters: {
      docType: "",
      issuer: ""
    },
    retrievalParams: {
      topK: DEFAULT_TOP_K,
      minCosine: DEFAULT_MIN_COSINE,
      isOpen: false
    },
    drawer: {
      isOpen: false,
      messageId: null,
      activeCitationIndex: null
    },
    catalogModal: {
      isOpen: false,
      activeTab: "regulations"
    },
    streaming: {
      active: false,
      controller: null,
      sessionId: null,
      messageId: null,
      rafPending: false
    }
  };

  // DOM 引用
  const els = {};

  function cacheDom() {
    const ids = [
      "session-sidebar",
      "sidebar-backdrop",
      "open-sidebar-btn",
      "close-sidebar-btn",
      "new-session-btn",
      "clear-sessions-btn",
      "session-list",
      "sidebar-starter-list",
      "kb-status-badge",
      "kb-status-dot",
      "kb-status-text",
      "issuer-filter",
      "retrieval-params-wrapper",
      "retrieval-params-btn",
      "retrieval-params-badge",
      "retrieval-params-panel",
      "reset-params-btn",
      "param-top-k",
      "param-top-k-val",
      "param-min-cosine",
      "param-min-cosine-val",
      "open-catalog-btn",
      "toggle-drawer-btn",
      "toggle-drawer-label",
      "chat-scroll-container",
      "chat-messages",
      "active-filter-summary",
      "composer-error-banner",
      "composer-error-text",
      "dismiss-error-btn",
      "chat-form",
      "chat-input",
      "char-counter",
      "stop-stream-btn",
      "send-btn",
      "drawer-backdrop",
      "citation-drawer",
      "drawer-subtitle",
      "drawer-content",
      "close-drawer-btn",
      "catalog-modal",
      "catalog-summary-text",
      "close-catalog-btn",
      "tab-regulations-btn",
      "tab-standards-btn",
      "tab-reg-count",
      "tab-std-count",
      "catalog-modal-body"
    ];
    for (const id of ids) {
      els[id] = document.getElementById(id);
    }
  }

  // ---------- 工具函数 ----------

  function generateId(prefix = "id") {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return `${prefix}_${crypto.randomUUID()}`;
    }
    return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeHttpUrl(url) {
    if (!url || typeof url !== "string") return "";
    const trimmed = url.trim();
    if (!trimmed) return "";
    try {
      const parsed = new URL(trimmed, window.location.origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (_) {
      return "";
    }
    return "";
  }

  function formatRelativeTime(isoString) {
    if (!isoString) return "";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "";
    const now = Date.now();
    const diffSec = Math.floor((now - d.getTime()) / 1000);
    if (diffSec < 60) return "刚刚";
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${mm}-${dd}`;
  }

  function truncateTitle(text, maxLen = 22) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return "新合规咨询";
    return clean.length > maxLen ? `${clean.slice(0, maxLen)}…` : clean;
  }

  // ---------- localStorage 会话持久化 ----------

  function loadSessions() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed.filter((s) => s && typeof s.id === "string" && Array.isArray(s.messages));
    } catch (_) {
      return [];
    }
  }

  function saveSessions() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state.sessions));
    } catch (_) {
      // 忽略隐私模式或配额超限异常，保证 UI 不崩溃
    }
  }

  function createSession(title = "新合规咨询") {
    const session = {
      id: generateId("sess"),
      title,
      updatedAt: new Date().toISOString(),
      messages: []
    };
    state.sessions.unshift(session);
    state.activeSessionId = session.id;
    saveSessions();
    return session;
  }

  function getActiveSession() {
    let found = state.sessions.find((s) => s.id === state.activeSessionId);
    if (!found && state.sessions.length > 0) {
      found = state.sessions[0];
      state.activeSessionId = found.id;
    }
    if (!found) {
      found = createSession();
    }
    return found;
  }

  function deleteSession(sessionId) {
    if (state.streaming.active && state.streaming.sessionId === sessionId) {
      abortStreaming();
    }
    state.sessions = state.sessions.filter((s) => s.id !== sessionId);
    if (state.activeSessionId === sessionId) {
      state.activeSessionId = state.sessions[0]?.id || null;
      closeDrawer();
    }
    if (state.sessions.length === 0) {
      createSession();
    } else {
      saveSessions();
    }
    renderSessions();
    renderChat();
  }

  function clearAllSessions() {
    if (state.streaming.active) {
      abortStreaming();
    }
    state.sessions = [];
    state.activeSessionId = null;
    closeDrawer();
    createSession();
    renderSessions();
    renderChat();
  }

  // ---------- 安全 Markdown + 分层合规区块 + 行内引用渲染 ----------

  function renderInlineMarkdown(escapedText, validCitationSet, messageId) {
    const placeholders = [];
    const addPlaceholder = (html) => {
      const idx = placeholders.length;
      placeholders.push(html);
      return `\u0000PH${idx}\u0000`;
    };

    // 1. 提取行内代码 `...`
    let out = escapedText.replace(/`([^`\n]+)`/g, (_, code) => {
      return addPlaceholder(`<code class="inline-code">${code}</code>`);
    });

    // 2. 提取 Markdown 链接 [label](url)，仅允许 http/https
    out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label, rawUrl) => {
      const unescapedUrl = rawUrl.replace(/&amp;/g, "&");
      const safeUrl = sanitizeHttpUrl(unescapedUrl);
      if (!safeUrl) {
        return label;
      }
      return addPlaceholder(
        `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" class="md-link">${label}</a>`
      );
    });

    // 3. 替换有效行内引用标记 [n] 为可点击 <button>
    out = out.replace(/\[(\d+)\]/g, (full, numStr) => {
      const n = Number(numStr);
      if (!validCitationSet.has(n)) {
        return full;
      }
      return addPlaceholder(
        `<button type="button" class="citation-badge" data-action="open-citation" data-message-id="${escapeHtml(
          messageId
        )}" data-citation-index="${n}" title="查看引用来源 [${n}]">[${n}]</button>`
      );
    });

    // 4. 粗体与斜体
    out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");

    // 5. 还原占位符
    out = out.replace(/\u0000PH(\d+)\u0000/g, (_, idx) => placeholders[Number(idx)] || "");
    return out;
  }

  function renderMarkdownBlock(rawText, validCitationSet, messageId) {
    const normalized = String(rawText || "").replace(/\r\n/g, "\n");
    const lines = normalized.split("\n");
    const htmlParts = [];
    let inCodeBlock = false;
    let codeLines = [];
    let listType = null; // "ul" | "ol"
    let paragraphLines = [];

    const flushParagraph = () => {
      if (paragraphLines.length === 0) return;
      const joined = paragraphLines
        .map((line) => renderInlineMarkdown(escapeHtml(line), validCitationSet, messageId))
        .join("<br />");
      htmlParts.push(`<p>${joined}</p>`);
      paragraphLines = [];
    };

    const closeList = () => {
      if (!listType) return;
      htmlParts.push(listType === "ol" ? "</ol>" : "</ul>");
      listType = null;
    };

    for (const line of lines) {
      const trimmed = line.trim();

      // 围栏代码块
      if (trimmed.startsWith("```")) {
        flushParagraph();
        closeList();
        if (!inCodeBlock) {
          inCodeBlock = true;
          codeLines = [];
        } else {
          htmlParts.push(`<pre class="code-block"><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
          inCodeBlock = false;
          codeLines = [];
        }
        continue;
      }

      if (inCodeBlock) {
        codeLines.push(line);
        continue;
      }

      if (!trimmed) {
        flushParagraph();
        closeList();
        continue;
      }

      // 标题
      const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (headingMatch) {
        flushParagraph();
        closeList();
        const level = Math.min(headingMatch[1].length + 1, 4);
        const content = renderInlineMarkdown(escapeHtml(headingMatch[2]), validCitationSet, messageId);
        htmlParts.push(`<h${level}>${content}</h${level}>`);
        continue;
      }

      // 引用块
      const quoteMatch = trimmed.match(/^>\s?(.*)$/);
      if (quoteMatch) {
        flushParagraph();
        closeList();
        const content = renderInlineMarkdown(escapeHtml(quoteMatch[1]), validCitationSet, messageId);
        htmlParts.push(`<blockquote>${content}</blockquote>`);
        continue;
      }

      // 无序列表
      const ulMatch = trimmed.match(/^[-*•]\s+(.+)$/);
      if (ulMatch) {
        flushParagraph();
        if (listType !== "ul") {
          closeList();
          listType = "ul";
          htmlParts.push("<ul>");
        }
        const content = renderInlineMarkdown(escapeHtml(ulMatch[1]), validCitationSet, messageId);
        htmlParts.push(`<li>${content}</li>`);
        continue;
      }

      // 有序列表
      const olMatch = trimmed.match(/^\d+[.)、]\s*(.+)$/);
      if (olMatch) {
        flushParagraph();
        if (listType !== "ol") {
          closeList();
          listType = "ol";
          htmlParts.push("<ol>");
        }
        const content = renderInlineMarkdown(escapeHtml(olMatch[1]), validCitationSet, messageId);
        htmlParts.push(`<li>${content}</li>`);
        continue;
      }

      closeList();
      paragraphLines.push(line);
    }

    if (inCodeBlock && codeLines.length > 0) {
      htmlParts.push(`<pre class="code-block"><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
    }
    flushParagraph();
    closeList();

    return htmlParts.join("");
  }

  function renderComplianceMarkdown(rawText, citations, messageId) {
    const validCitationSet = new Set(
      Array.isArray(citations)
        ? citations.map((c) => Number(c.index)).filter((n) => Number.isInteger(n) && n > 0)
        : []
    );

    const normalized = String(rawText || "").replace(/\r\n/g, "\n");
    const lines = normalized.split("\n");

    const sectionMeta = {
      "【法规依据】": { cls: "section-callout--regulation", label: "法规依据" },
      "【参考标准】": { cls: "section-callout--standard", label: "参考标准" },
      "【实践建议】": { cls: "section-callout--practice", label: "实践建议" }
    };

    const sections = [];
    let currentSection = { marker: null, lines: [] };

    const markerRegex = /^(?:#{1,4}\s*)?(?:\*\*|__)?(【(?:法规依据|参考标准|实践建议)】)(?:\*\*|__)?\s*[:：]?\s*(.*)$/;

    for (const line of lines) {
      const m = line.trim().match(markerRegex);
      if (m) {
        if (currentSection.marker || currentSection.lines.some((l) => l.trim() !== "")) {
          sections.push(currentSection);
        }
        currentSection = {
          marker: m[1],
          lines: m[2] ? [m[2]] : []
        };
      } else {
        currentSection.lines.push(line);
      }
    }
    if (currentSection.marker || currentSection.lines.some((l) => l.trim() !== "")) {
      sections.push(currentSection);
    }

    if (sections.length === 0) {
      return "";
    }

    return sections
      .map((sec) => {
        const bodyHtml = renderMarkdownBlock(sec.lines.join("\n"), validCitationSet, messageId);
        if (!sec.marker) {
          return `<div class="compliance-plain-block">${bodyHtml}</div>`;
        }
        const meta = sectionMeta[sec.marker];
        return `
          <section class="section-callout ${meta.cls}">
            <div class="section-callout__header">${escapeHtml(sec.marker)}</div>
            <div class="section-callout__body">${bodyHtml || '<p class="text-xs text-slate-400">正在生成内容...</p>'}</div>
          </section>
        `;
      })
      .join("");
  }

  // ---------- 启动初始化：并行调用 /api/health 与 /api/kb/catalog ----------

  async function initMetadata() {
    const [healthRes, catalogRes] = await Promise.allSettled([
      fetch("/api/health", { headers: { Accept: "application/json" } }),
      fetch("/api/kb/catalog", { headers: { Accept: "application/json" } })
    ]);

    if (healthRes.status === "fulfilled" && healthRes.value.ok) {
      try {
        state.health = await healthRes.value.json();
      } catch (_) {
        state.health = null;
      }
    } else {
      state.health = null;
    }

    if (catalogRes.status === "fulfilled" && catalogRes.value.ok) {
      try {
        const cat = await catalogRes.value.json();
        state.catalog = {
          regulations: Array.isArray(cat.regulations) ? cat.regulations : [],
          standards: Array.isArray(cat.standards) ? cat.standards : [],
          issuers: Array.isArray(cat.issuers) ? cat.issuers : [],
          counts: cat.counts || { regulations: 0, standards: 0, total_chunks: 0 }
        };
      } catch (_) {
        // 保留默认空目录
      }
    }

    renderHealthBadge();
    populateIssuerDropdown();
    const activeSession = getActiveSession();
    if (activeSession && activeSession.messages.length === 0) {
      renderChat(false);
    }
    if (state.catalogModal.isOpen) {
      renderCatalogModalBody();
    }
  }

  function renderHealthBadge() {
    const dot = els["kb-status-dot"];
    const text = els["kb-status-text"];
    const badge = els["kb-status-badge"];
    if (!dot || !text || !badge) return;

    if (!state.health) {
      dot.className = "h-2 w-2 rounded-full bg-rose-500";
      badge.className =
        "inline-flex items-center gap-1.5 rounded-full border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-700";
      text.textContent = "知识库服务未连接";
      return;
    }

    const counts = state.health.counts || {};
    const totalChunks = counts.total_chunks ?? 0;
    const regCount = counts.regulations ?? state.catalog.regulations.length;
    const stdCount = counts.standards ?? state.catalog.standards.length;

    if (state.health.kb_indexed) {
      dot.className = "h-2 w-2 rounded-full bg-emerald-500";
      badge.className =
        "inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800";
      text.textContent = `知识库已就绪 · ${regCount}法规/${stdCount}标准 · ${totalChunks}切片`;
    } else {
      dot.className = "h-2 w-2 rounded-full bg-amber-500";
      badge.className =
        "inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800";
      text.textContent = `知识库未索引 (${regCount}法规/${stdCount}标准)`;
    }
  }

  function populateIssuerDropdown() {
    const select = els["issuer-filter"];
    if (!select) return;
    const previous = state.filters.issuer;
    select.innerHTML = '<option value="">全部发文机构</option>';

    for (const issuer of state.catalog.issuers) {
      const opt = document.createElement("option");
      opt.value = issuer;
      opt.textContent = issuer;
      select.appendChild(opt);
    }

    if (previous && state.catalog.issuers.includes(previous)) {
      select.value = previous;
    } else {
      state.filters.issuer = "";
      select.value = "";
    }
    updateFilterSummary();
  }

  function updateFilterSummary() {
    const typeLabel =
      state.filters.docType === "regulation"
        ? "仅法规"
        : state.filters.docType === "standard"
        ? "仅标准"
        : "全部文档";
    const issuerLabel = state.filters.issuer || "全部机构";
    const topK = state.retrievalParams.topK;
    const minCosineStr = state.retrievalParams.minCosine.toFixed(2);
    if (els["active-filter-summary"]) {
      els["active-filter-summary"].textContent = `${typeLabel} · ${issuerLabel} · Top-K ${topK} · 阈值 ${minCosineStr}`;
    }

    document.querySelectorAll(".doc-type-btn").forEach((btn) => {
      const val = btn.dataset.docType || "";
      const active = val === state.filters.docType;
      btn.className = active
        ? "doc-type-btn rounded-md bg-white px-2.5 py-1 text-xs font-semibold text-blue-700 shadow-sm transition"
        : "doc-type-btn rounded-md px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:text-slate-900";
    });
  }

  function updateRetrievalParamsUi() {
    const { topK, minCosine, isOpen } = state.retrievalParams;
    if (els["param-top-k"]) els["param-top-k"].value = String(topK);
    if (els["param-top-k-val"]) els["param-top-k-val"].textContent = String(topK);
    if (els["param-min-cosine"]) els["param-min-cosine"].value = minCosine.toFixed(2);
    if (els["param-min-cosine-val"]) els["param-min-cosine-val"].textContent = minCosine.toFixed(2);
    if (els["retrieval-params-badge"]) els["retrieval-params-badge"].textContent = `K=${topK}`;
    if (els["retrieval-params-btn"]) {
      els["retrieval-params-btn"].setAttribute("aria-expanded", String(isOpen));
    }
    if (els["retrieval-params-panel"]) {
      els["retrieval-params-panel"].classList.toggle("hidden", !isOpen);
    }
    updateFilterSummary();
  }

  function setRetrievalParamsPanelOpen(isOpen) {
    state.retrievalParams.isOpen = Boolean(isOpen);
    if (els["retrieval-params-btn"]) {
      els["retrieval-params-btn"].setAttribute("aria-expanded", String(state.retrievalParams.isOpen));
    }
    if (els["retrieval-params-panel"]) {
      els["retrieval-params-panel"].classList.toggle("hidden", !state.retrievalParams.isOpen);
    }
  }

  function renderUrlVerificationBadge(urlVerified) {
    if (urlVerified === false) {
      return '<span class="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">链接待复核</span>';
    }
    return '<span class="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-800">官方直达</span>';
  }

  // ---------- 渲染侧边栏会话与快捷问题 ----------

  function renderStarterLists() {
    if (els["sidebar-starter-list"]) {
      els["sidebar-starter-list"].innerHTML = STARTER_QUESTIONS.map(
        (item, idx) => `
          <button type="button" data-action="ask-starter" data-starter-index="${idx}" class="flex w-full items-center justify-between rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-left text-xs font-medium text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/70 hover:text-blue-800">
            <span class="truncate">${escapeHtml(item.label)}</span>
            <svg class="ml-1.5 h-3.5 w-3.5 shrink-0 text-slate-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M8.25 4.5l7.5 7.5-7.5 7.5" />
            </svg>
          </button>
        `
      ).join("");
    }
  }

  function renderSessions() {
    const container = els["session-list"];
    if (!container) return;

    container.innerHTML = state.sessions
      .map((sess) => {
        const isActive = sess.id === state.activeSessionId;
        const msgCount = sess.messages.length;
        const timeStr = formatRelativeTime(sess.updatedAt);
        return `
          <div role="listitem" class="group relative flex items-center rounded-lg transition ${
            isActive ? "bg-blue-50 text-blue-900 ring-1 ring-blue-200" : "text-slate-700 hover:bg-slate-100"
          }">
            <button type="button" data-action="select-session" data-session-id="${escapeHtml(
              sess.id
            )}" class="flex min-w-0 flex-1 flex-col px-3 py-2 text-left">
              <span class="truncate text-xs font-semibold">${escapeHtml(sess.title || "新合规咨询")}</span>
              <span class="mt-0.5 text-[11px] text-slate-400">${msgCount} 条消息${timeStr ? ` · ${escapeHtml(timeStr)}` : ""}</span>
            </button>
            <button type="button" data-action="delete-session" data-session-id="${escapeHtml(
              sess.id
            )}" class="mr-1.5 rounded p-1 text-slate-400 opacity-0 transition hover:bg-rose-100 hover:text-rose-600 group-hover:opacity-100 focus:opacity-100" title="删除该会话" aria-label="删除会话 ${escapeHtml(
          sess.title || "新合规咨询"
        )}">
              <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
              </svg>
            </button>
          </div>
        `;
      })
      .join("");
  }

  // ---------- 渲染中央对话区 ----------

  function renderEmptyWelcome() {
    const regCount = state.catalog.counts?.regulations || state.catalog.regulations.length || 9;
    const stdCount = state.catalog.counts?.standards || state.catalog.standards.length || 7;
    const starterCards = STARTER_QUESTIONS.map(
      (item, idx) => `
        <button type="button" data-action="ask-starter" data-starter-index="${idx}" class="flex flex-col items-start rounded-xl border border-slate-200 bg-white p-3.5 text-left shadow-sm transition hover:border-blue-300 hover:bg-blue-50/40">
          <span class="inline-flex items-center rounded-md bg-blue-50 px-2 py-0.5 text-[11px] font-semibold text-blue-700">${escapeHtml(
            item.label
          )}</span>
          <span class="mt-2 text-xs leading-relaxed text-slate-600">${escapeHtml(item.query)}</span>
        </button>
      `
    ).join("");

    return `
      <div class="my-auto py-6">
        <div class="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div class="flex flex-wrap items-center gap-2">
            <span class="rounded-full bg-teal-50 px-2.5 py-0.5 text-xs font-semibold text-teal-800 ring-1 ring-teal-200">Tier 1 · ${regCount} 部核心法规全量条文</span>
            <span class="rounded-full bg-sky-50 px-2.5 py-0.5 text-xs font-semibold text-sky-800 ring-1 ring-sky-200">Tier 2 · ${stdCount} 项金融/国标索引卡</span>
          </div>
          <h2 class="mt-3 text-lg font-bold text-slate-900">金融数据治理与数据安全合规问答</h2>
          <p class="mt-1.5 text-sm leading-relaxed text-slate-600">
            聚焦中国银行业与保险业强监管合规场景，提供混合检索与可溯源条文引用。回答严格区分
            <span class="font-semibold text-teal-800">【法规依据】</span>、
            <span class="font-semibold text-sky-800">【参考标准】</span> 与
            <span class="font-semibold text-amber-800">【实践建议】</span>，点击行内引用角标 <span class="rounded bg-blue-100 px-1.5 py-0.5 text-xs font-semibold text-blue-700">[1]</span> 即可定位原文依据。
          </p>

          <div class="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
            ${starterCards}
          </div>
        </div>
      </div>
    `;
  }

  function renderMessageNode(msg) {
    if (msg.role === "user") {
      return `
        <div class="flex justify-end" data-message-id="${escapeHtml(msg.id)}">
          <div class="max-w-[85%] rounded-2xl rounded-tr-sm bg-blue-700 px-4 py-3 text-sm leading-relaxed text-white shadow-sm sm:max-w-[75%]">
            <div class="whitespace-pre-wrap break-words">${escapeHtml(msg.content)}</div>
          </div>
        </div>
      `;
    }

    // 助手消息
    const isThisStreaming =
      state.streaming.active && state.streaming.messageId === msg.id;
    const citations = Array.isArray(msg.citations) ? msg.citations : [];
    const citationCount = citations.length;
    const showRewrite = Boolean(msg.wasRewritten && msg.rewrittenQuery);
    const hasRewriteFallback =
      msg.fallbackReason === "rewritten_worse" || msg.fallbackReason === "rewritten_invalid";

    const rewriteBannerHtml = showRewrite
      ? `
        <details class="mb-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          <summary class="cursor-pointer select-none font-medium text-slate-700 hover:text-blue-700">
            检索改写词（多轮上下文增强）
          </summary>
          <div class="mt-1.5 border-t border-slate-200/80 pt-1.5 leading-relaxed text-slate-700">
            ${escapeHtml(msg.rewrittenQuery)}
          </div>
        </details>
      `
      : hasRewriteFallback
      ? `
        <div class="mb-2.5 inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] text-slate-500">
          <span>已自动回退使用原问句检索</span>
        </div>
      `
      : "";

    const errorHtml = msg.error
      ? `
        <div class="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700" role="alert">
          <span class="font-semibold">请求异常：</span>${escapeHtml(msg.error)}
        </div>
      `
      : "";

    let bodyHtml = "";
    if (msg.content) {
      bodyHtml = renderComplianceMarkdown(msg.content, citations, msg.id);
    } else if (isThisStreaming) {
      bodyHtml = `<div class="flex items-center gap-2 text-sm text-slate-500"><span>正在检索法规条文与标准索引...</span></div>`;
    }

    const cursorHtml = isThisStreaming ? '<span class="streaming-cursor" aria-hidden="true"></span>' : "";

    const citationsBtnHtml =
      citationCount > 0
        ? `
          <button type="button" data-action="open-message-citations" data-message-id="${escapeHtml(
            msg.id
          )}" class="inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-700 transition hover:bg-blue-100">
            <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m0 12.75h7.5m-7.5 3H12M10.5 2.25H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
            </svg>
            <span>查看引用来源 (${citationCount})</span>
          </button>
        `
        : "";

    const noCoverageBadge =
      !isThisStreaming && msg.hasCoverage === false && !msg.error
        ? `<span class="rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">知识库未命中直接依据</span>`
        : "";

    const degradedBadge =
      !isThisStreaming && msg.degradedLlm === true && !msg.error
        ? `<span class="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">降级模式</span>`
        : "";

    const needHumanBannerHtml =
      !isThisStreaming && msg.needHuman === true && msg.hasCoverage === true
        ? `
          <div class="mt-3 flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900" role="status">
            <svg class="mt-0.5 h-4 w-4 shrink-0 text-amber-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" />
            </svg>
            <div class="leading-relaxed">检索置信度偏低（或处于降级模式），建议结合原始法规文本或人工合规复核。</div>
          </div>
        `
        : "";

    const invalidCitations = Array.isArray(msg.invalidCitationsRemoved)
      ? msg.invalidCitationsRemoved.filter(Boolean)
      : [];
    const auditWarningHtml =
      !isThisStreaming && invalidCitations.length > 0
        ? `
          <div class="mt-2.5 rounded-lg border border-rose-200 bg-rose-50/80 px-3 py-2 text-xs text-rose-800" role="status">
            <span class="font-semibold">引用核验提示：</span>以下生成文本提及的条文未在本次检索原文中命中，请注意人工核对：
            <span class="mt-1 inline-flex flex-wrap gap-1.5">
              ${invalidCitations
                .map(
                  (ref) =>
                    `<code class="rounded bg-white px-1.5 py-0.5 text-[11px] font-medium text-rose-900 ring-1 ring-rose-200">${escapeHtml(
                      ref
                    )}</code>`
                )
                .join("")}
            </span>
          </div>
        `
        : "";

    return `
      <div class="flex items-start gap-3" data-message-id="${escapeHtml(msg.id)}">
        <div class="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-blue-700 shadow-sm">
          <svg class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 21v-8.25M15.75 21v-8.25M8.25 21v-8.25M3 9l9-6 9 6m-1.5 12V10.332A48.36 48.36 0 0012 9.75c-2.551 0-5.056.2-7.5.582V21M3 21h18M12 6.75h.008v.008H12V6.75z" />
          </svg>
        </div>
        <div class="min-w-0 flex-1 rounded-2xl rounded-tl-sm border border-slate-200 bg-white p-4 shadow-sm">
          <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-xs font-semibold text-slate-800">金融合规助手</span>
              ${noCoverageBadge}
              ${degradedBadge}
            </div>
            <div class="flex items-center gap-2">
              ${citationsBtnHtml}
            </div>
          </div>
          ${rewriteBannerHtml}
          ${errorHtml}
          <div class="compliance-markdown">
            ${bodyHtml}${cursorHtml}
          </div>
          ${needHumanBannerHtml}
          ${auditWarningHtml}
        </div>
      </div>
    `;
  }

  function renderChat(scrollToBottom = true) {
    const session = getActiveSession();
    const container = els["chat-messages"];
    if (!container) return;

    if (session.messages.length === 0) {
      container.innerHTML = renderEmptyWelcome();
    } else {
      container.innerHTML = session.messages.map(renderMessageNode).join("");
    }

    updateDrawerToggleBtn();

    if (scrollToBottom && els["chat-scroll-container"]) {
      els["chat-scroll-container"].scrollTop = els["chat-scroll-container"].scrollHeight;
    }
  }

  function updateStreamingMessageDom(messageId) {
    const session = getActiveSession();
    const msg = session.messages.find((m) => m.id === messageId);
    if (!msg) return;

    const existing = els["chat-messages"]?.querySelector(`[data-message-id="${CSS.escape(messageId)}"]`);
    if (!existing) {
      renderChat(true);
      return;
    }
    const wrapper = document.createElement("div");
    wrapper.innerHTML = renderMessageNode(msg).trim();
    const newEl = wrapper.firstElementChild;
    if (newEl) {
      existing.replaceWith(newEl);
    }
    if (els["chat-scroll-container"]) {
      els["chat-scroll-container"].scrollTop = els["chat-scroll-container"].scrollHeight;
    }
    updateDrawerToggleBtn();
  }

  function scheduleStreamingDomUpdate(messageId) {
    if (state.streaming.rafPending) return;
    state.streaming.rafPending = true;
    requestAnimationFrame(() => {
      state.streaming.rafPending = false;
      updateStreamingMessageDom(messageId);
    });
  }

  // ---------- 右侧引用溯源抽屉 ----------

  function updateDrawerToggleBtn() {
    const btn = els["toggle-drawer-btn"];
    const label = els["toggle-drawer-label"];
    if (!btn || !label) return;

    const session = getActiveSession();
    const latestWithCitations = [...session.messages]
      .reverse()
      .find((m) => m.role === "assistant" && Array.isArray(m.citations) && m.citations.length > 0);

    if (latestWithCitations) {
      btn.classList.remove("hidden");
      btn.classList.add("inline-flex");
      label.textContent = state.drawer.isOpen
        ? "收起溯源"
        : `引用溯源 (${latestWithCitations.citations.length})`;
    } else if (state.drawer.isOpen) {
      btn.classList.remove("hidden");
      btn.classList.add("inline-flex");
      label.textContent = "收起溯源";
    } else {
      btn.classList.add("hidden");
      btn.classList.remove("inline-flex");
    }
  }

  function openDrawerForMessage(messageId, citationIndex = null) {
    const session = getActiveSession();
    const msg = session.messages.find((m) => m.id === messageId);
    if (!msg || !Array.isArray(msg.citations) || msg.citations.length === 0) {
      return;
    }
    state.drawer.isOpen = true;
    state.drawer.messageId = messageId;
    state.drawer.activeCitationIndex =
      citationIndex !== null ? Number(citationIndex) : Number(msg.citations[0].index);

    renderDrawer();
    applyDrawerVisibility(true);
    updateDrawerToggleBtn();

    if (state.drawer.activeCitationIndex !== null) {
      requestAnimationFrame(() => {
        const card = els["drawer-content"]?.querySelector(
          `[data-citation-card-index="${state.drawer.activeCitationIndex}"]`
        );
        if (card) {
          card.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    }
  }

  function closeDrawer() {
    state.drawer.isOpen = false;
    applyDrawerVisibility(false);
    updateDrawerToggleBtn();
  }

  function applyDrawerVisibility(isOpen) {
    const drawer = els["citation-drawer"];
    const backdrop = els["drawer-backdrop"];
    if (!drawer) return;
    if (isOpen) {
      drawer.classList.remove("is-closed");
      drawer.classList.add("is-open");
      backdrop?.classList.remove("hidden");
    } else {
      drawer.classList.remove("is-open");
      drawer.classList.add("is-closed");
      backdrop?.classList.add("hidden");
    }
  }

  function renderCitationCard(c, isHighlighted) {
    const highlightCls = isHighlighted ? "is-highlighted" : "";
    const idxNum = Number(c.index);
    const scoreStr = typeof c.score === "number" ? c.score.toFixed(4) : "";
    const cosineTitle =
      typeof c.cosine_score === "number" && c.cosine_score > 0
        ? ` title="语义相似度 ${c.cosine_score.toFixed(3)}"`
        : "";
    const exactMatchBadge =
      c.exact_match === true
        ? `<span class="rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">精确命中</span>`
        : "";

    if (c.doc_type === "standard") {
      const keywordsHtml =
        Array.isArray(c.keywords) && c.keywords.length > 0
          ? `<div class="mt-2.5 flex flex-wrap gap-1.5">${c.keywords
              .map(
                (kw) =>
                  `<span class="rounded-md bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-800 ring-1 ring-sky-200/80">${escapeHtml(
                    kw
                  )}</span>`
              )
              .join("")}</div>`
          : "";

      const safeOfficialUrl = sanitizeHttpUrl(c.official_url);
      const urlVerifyBadge = renderUrlVerificationBadge(c.url_verified);
      const linkHtml = safeOfficialUrl
        ? `<div class="mt-3 flex flex-wrap items-center gap-2">
            <a href="${escapeHtml(
              safeOfficialUrl
            )}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 transition hover:bg-sky-100">
              <span>前往官方标准页面</span>
              <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M13.5 6H5.25A2.25 2.25 0 003 8.25v10.5A2.25 2.25 0 005.25 21h10.5A2.25 2.25 0 0018 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25" /></svg>
            </a>
            ${urlVerifyBadge}
          </div>`
        : "";

      return `
        <article data-citation-card-index="${idxNum}" class="citation-card ${highlightCls} rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
          <div class="flex items-start justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="inline-flex h-5 min-w-[1.4rem] items-center justify-center rounded bg-blue-700 px-1.5 text-[11px] font-bold tabular-nums text-white">[${idxNum}]</span>
              <span class="rounded-full bg-sky-100 px-2 py-0.5 text-[11px] font-semibold text-sky-800">标准索引卡</span>
              ${exactMatchBadge}
            </div>
            ${scoreStr ? `<span class="text-[11px] tabular-nums text-slate-400"${cosineTitle}>RRF ${scoreStr}</span>` : ""}
          </div>

          <div class="mt-2.5 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-800">
            仅索引卡片，不含标准全文
          </div>

          <div class="mt-2.5 text-xs font-bold tracking-wide text-sky-900">${escapeHtml(c.standard_no || c.doc_number || "")}</div>
          <h3 class="mt-0.5 text-sm font-bold leading-snug text-slate-900">${escapeHtml(c.doc_name || "")}</h3>

          <dl class="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5 rounded-lg bg-slate-50 p-2.5 text-xs">
            <div class="col-span-2">
              <dt class="text-[11px] text-slate-400">发布机构</dt>
              <dd class="font-medium text-slate-700">${escapeHtml(c.issuer || "-")}</dd>
            </div>
            <div>
              <dt class="text-[11px] text-slate-400">实施日期</dt>
              <dd class="font-medium tabular-nums text-slate-700">${escapeHtml(c.effective_date || "-")}</dd>
            </div>
            <div>
              <dt class="text-[11px] text-slate-400">效力状态</dt>
              <dd class="font-medium text-slate-700">${escapeHtml(c.status || "-")}</dd>
            </div>
          </dl>

          <div class="mt-2.5">
            <div class="mb-1 text-[11px] font-semibold text-slate-500">摘要</div>
            <div class="legal-excerpt rounded-lg border border-slate-100 bg-slate-50/80 p-2.5">${escapeHtml(c.excerpt || "")}</div>
          </div>

          ${keywordsHtml}
          ${linkHtml}
        </article>
      `;
    }

    // 法规条文卡片 (doc_type === "regulation")
    const safeSourceUrl = sanitizeHttpUrl(c.source_url);
    const sourceLinkHtml = safeSourceUrl
      ? `<a href="${escapeHtml(
          safeSourceUrl
        )}" target="_blank" rel="noopener noreferrer" class="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-teal-200 bg-teal-50 px-3 py-1.5 text-xs font-semibold text-teal-800 transition hover:bg-teal-100">
          <span>查看官方原文页面</span>
          <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M13.5 6H5.25A2.25 2.25 0 003 8.25v10.5A2.25 2.25 0 005.25 21h10.5A2.25 2.25 0 0018 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25" /></svg>
        </a>`
      : "";

    return `
      <article data-citation-card-index="${idxNum}" class="citation-card ${highlightCls} rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
        <div class="flex items-start justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="inline-flex h-5 min-w-[1.4rem] items-center justify-center rounded bg-blue-700 px-1.5 text-[11px] font-bold tabular-nums text-white">[${idxNum}]</span>
            <span class="rounded-full bg-teal-100 px-2 py-0.5 text-[11px] font-semibold text-teal-800">法规条文</span>
            ${
              c.article_no
                ? `<span class="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700">${escapeHtml(c.article_no)}</span>`
                : ""
            }
            ${exactMatchBadge}
          </div>
          ${scoreStr ? `<span class="text-[11px] tabular-nums text-slate-400"${cosineTitle}>RRF ${scoreStr}</span>` : ""}
        </div>

        <h3 class="mt-2 text-sm font-bold leading-snug text-slate-900">《${escapeHtml(c.doc_name || "")}》</h3>

        ${
          c.breadcrumb
            ? `<div class="mt-1.5 rounded-md bg-slate-100/90 px-2.5 py-1.5 text-[11px] leading-relaxed text-slate-600">${escapeHtml(
                c.breadcrumb
              )}</div>`
            : ""
        }

        <dl class="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5 rounded-lg bg-slate-50 p-2.5 text-xs">
          <div class="col-span-2">
            <dt class="text-[11px] text-slate-400">文号 / 发文机关</dt>
            <dd class="font-medium text-slate-700">${escapeHtml(c.doc_number || "无文号")} · ${escapeHtml(c.issuer || "-")}</dd>
          </div>
          <div>
            <dt class="text-[11px] text-slate-400">效力状态</dt>
            <dd class="font-medium text-emerald-700">${escapeHtml(c.status || "-")}</dd>
          </div>
          <div>
            <dt class="text-[11px] text-slate-400">生效日期</dt>
            <dd class="font-medium tabular-nums text-slate-700">${escapeHtml(c.effective_date || "-")}</dd>
          </div>
        </dl>

        <div class="mt-2.5">
          <div class="mb-1 text-[11px] font-semibold text-slate-500">条文原文摘录</div>
          <div class="legal-excerpt rounded-lg border border-slate-100 bg-slate-50/80 p-2.5">${escapeHtml(c.excerpt || "")}</div>
        </div>

        ${sourceLinkHtml}
      </article>
    `;
  }

  function renderDrawer() {
    const contentEl = els["drawer-content"];
    const subtitleEl = els["drawer-subtitle"];
    if (!contentEl) return;

    const session = getActiveSession();
    const msg = session.messages.find((m) => m.id === state.drawer.messageId);
    const citations = msg && Array.isArray(msg.citations) ? msg.citations : [];

    if (citations.length === 0) {
      if (subtitleEl) subtitleEl.textContent = "当前无引用依据";
      contentEl.innerHTML = `
        <div class="rounded-xl border border-dashed border-slate-300 bg-white p-6 text-center text-xs text-slate-500">
          暂无可供溯源的法规或标准引用。
        </div>
      `;
      return;
    }

    if (subtitleEl) {
      subtitleEl.textContent = `共命中 ${citations.length} 条依据 · 高亮第 [${state.drawer.activeCitationIndex ?? 1}] 条`;
    }

    contentEl.innerHTML = citations
      .map((c) => renderCitationCard(c, Number(c.index) === Number(state.drawer.activeCitationIndex)))
      .join("");
  }

  // ---------- 知识库目录弹窗 ----------

  function openCatalogModal() {
    state.catalogModal.isOpen = true;
    els["catalog-modal"]?.classList.remove("hidden");
    els["catalog-modal"]?.classList.add("flex");
    renderCatalogModalBody();
  }

  function closeCatalogModal() {
    state.catalogModal.isOpen = false;
    els["catalog-modal"]?.classList.add("hidden");
    els["catalog-modal"]?.classList.remove("flex");
  }

  function setCatalogTab(tab) {
    state.catalogModal.activeTab = tab;
    const isReg = tab === "regulations";
    const regBtn = els["tab-regulations-btn"];
    const stdBtn = els["tab-standards-btn"];
    if (regBtn && stdBtn) {
      regBtn.setAttribute("aria-selected", String(isReg));
      stdBtn.setAttribute("aria-selected", String(!isReg));
      regBtn.className = isReg
        ? "catalog-tab-btn rounded-lg bg-blue-700 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition"
        : "catalog-tab-btn rounded-lg bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-600 ring-1 ring-slate-200 transition hover:text-slate-900";
      stdBtn.className = !isReg
        ? "catalog-tab-btn rounded-lg bg-blue-700 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition"
        : "catalog-tab-btn rounded-lg bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-600 ring-1 ring-slate-200 transition hover:text-slate-900";
    }
    renderCatalogModalBody();
  }

  function renderCatalogModalBody() {
    const body = els["catalog-modal-body"];
    if (!body) return;

    const regs = state.catalog.regulations || [];
    const stds = state.catalog.standards || [];

    if (els["tab-reg-count"]) els["tab-reg-count"].textContent = String(regs.length);
    if (els["tab-std-count"]) els["tab-std-count"].textContent = String(stds.length);

    if (els["catalog-summary-text"]) {
      const totalChunks = state.catalog.counts?.total_chunks ?? 0;
      els["catalog-summary-text"].textContent = `已加载 ${regs.length} 部核心法规与 ${stds.length} 项标准索引卡（共 ${totalChunks} 个切片）`;
    }

    if (state.catalogModal.activeTab === "regulations") {
      if (regs.length === 0) {
        body.innerHTML = `<div class="py-10 text-center text-sm text-slate-500">暂未获取到法规目录数据，请检查后端服务状态。</div>`;
        return;
      }

      body.innerHTML = `
        <div class="overflow-x-auto rounded-xl border border-slate-200">
          <table class="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead class="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th class="px-3.5 py-2.5">法规名称</th>
                <th class="px-3.5 py-2.5">文号</th>
                <th class="px-3.5 py-2.5">发文机关</th>
                <th class="px-3.5 py-2.5">生效日期</th>
                <th class="px-3.5 py-2.5 text-right">切片数</th>
                <th class="px-3.5 py-2.5 text-center">官方来源</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-200 bg-white">
              ${regs
                .map((r) => {
                  const safeUrl = sanitizeHttpUrl(r.source_url);
                  return `
                    <tr class="hover:bg-slate-50/70">
                      <td class="px-3.5 py-3 font-semibold text-slate-900">
                        <div>《${escapeHtml(r.doc_name)}》</div>
                        <div class="mt-0.5 text-[11px] font-normal text-slate-500">${escapeHtml(r.category || "")} · ${escapeHtml(
                    r.domain || ""
                  )} · ${escapeHtml(r.status || "")}</div>
                      </td>
                      <td class="px-3.5 py-3 text-slate-600">${escapeHtml(r.doc_number || "-")}</td>
                      <td class="px-3.5 py-3 text-slate-700">${escapeHtml(r.issuer || "-")}</td>
                      <td class="px-3.5 py-3 tabular-nums text-slate-600">${escapeHtml(r.effective_date || "-")}</td>
                      <td class="px-3.5 py-3 text-right font-semibold tabular-nums text-slate-800">${escapeHtml(
                        r.chunk_count ?? 0
                      )}</td>
                      <td class="px-3.5 py-3 text-center">
                        ${
                          safeUrl
                            ? `<a href="${escapeHtml(
                                safeUrl
                              )}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 rounded-md border border-teal-200 bg-teal-50 px-2.5 py-1 text-[11px] font-semibold text-teal-800 hover:bg-teal-100">原文链接</a>`
                            : `<span class="text-slate-400">-</span>`
                        }
                      </td>
                    </tr>
                  `;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      return;
    }

    // Tier 2 标准索引卡 Tab
    if (stds.length === 0) {
      body.innerHTML = `<div class="py-10 text-center text-sm text-slate-500">暂未获取到标准索引卡数据。</div>`;
      return;
    }

    body.innerHTML = `
      <div class="mb-3 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs font-medium text-amber-800">
        版权合规说明：Tier 2 知识库仅保存结构化标准索引卡（标准号、名称、摘要、关键词与官方公开页面链接），不包含任何金融标准或国家标准全文。
      </div>
      <div class="grid grid-cols-1 gap-3.5">
        ${stds
          .map((s) => {
            const safeUrl = sanitizeHttpUrl(s.official_url);
            const kws = Array.isArray(s.keywords)
              ? s.keywords
                  .map(
                    (k) =>
                      `<span class="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">${escapeHtml(k)}</span>`
                  )
                  .join("")
              : "";
            return `
              <div class="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="rounded-md bg-sky-100 px-2 py-0.5 text-xs font-bold text-sky-900">${escapeHtml(
                        s.standard_no || ""
                      )}</span>
                      <h3 class="text-sm font-bold text-slate-900">${escapeHtml(s.name || "")}</h3>
                    </div>
                    <div class="mt-1 flex flex-wrap items-center gap-3 text-xs text-slate-500">
                      <span>发布机构：${escapeHtml(s.issuer || "-")}</span>
                      <span>实施日期：<span class="tabular-nums">${escapeHtml(s.implement_date || "-")}</span></span>
                      <span>切片数：<strong class="tabular-nums text-slate-700">${escapeHtml(s.chunk_count ?? 0)}</strong></span>
                    </div>
                  </div>
                  ${
                    safeUrl
                      ? `<div class="flex flex-wrap items-center gap-1.5">
                          <a href="${escapeHtml(
                            safeUrl
                          )}" target="_blank" rel="noopener noreferrer" class="inline-flex shrink-0 items-center gap-1 rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 hover:bg-sky-100">官方页面</a>
                          ${renderUrlVerificationBadge(s.url_verified)}
                        </div>`
                      : ""
                  }
                </div>
                <p class="mt-2.5 text-xs leading-relaxed text-slate-700">${escapeHtml(s.summary || "")}</p>
                ${kws ? `<div class="mt-2.5 flex flex-wrap gap-1.5">${kws}</div>` : ""}
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  }

  // ---------- SSE 流式问答 ----------

  function showComposerError(msg) {
    if (!els["composer-error-banner"] || !els["composer-error-text"]) return;
    els["composer-error-text"].textContent = msg;
    els["composer-error-banner"].classList.remove("hidden");
    els["composer-error-banner"].classList.add("flex");
  }

  function hideComposerError() {
    if (!els["composer-error-banner"]) return;
    els["composer-error-banner"].classList.add("hidden");
    els["composer-error-banner"].classList.remove("flex");
  }

  function setStreamingUi(isStreaming) {
    if (els["send-btn"]) {
      els["send-btn"].disabled = isStreaming;
    }
    if (els["stop-stream-btn"]) {
      if (isStreaming) {
        els["stop-stream-btn"].classList.remove("hidden");
        els["stop-stream-btn"].classList.add("inline-flex");
      } else {
        els["stop-stream-btn"].classList.add("hidden");
        els["stop-stream-btn"].classList.remove("inline-flex");
      }
    }
  }

  function abortStreaming() {
    if (state.streaming.controller) {
      state.streaming.controller.abort();
    }
  }

  function processSseFrame(rawFrame, onEvent) {
    const trimmed = rawFrame.trim();
    if (!trimmed) return;

    const lines = rawFrame.split(/\r?\n/);
    let eventName = "message";
    const dataLines = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) continue;
      const colonIdx = line.indexOf(":");
      if (colonIdx === -1) continue;
      const field = line.slice(0, colonIdx);
      let value = line.slice(colonIdx + 1);
      if (value.startsWith(" ")) {
        value = value.slice(1);
      }
      if (field === "event") {
        eventName = value.trim();
      } else if (field === "data") {
        dataLines.push(value);
      }
    }

    if (dataLines.length === 0) return;
    const rawJson = dataLines.join("\n");
    try {
      const payload = JSON.parse(rawJson);
      onEvent(eventName, payload);
    } catch (_) {
      // 忽略损坏的 JSON 帧，避免中断整体流解析
    }
  }

  async function sendQuestion(rawQuery) {
    const query = String(rawQuery || "").trim();
    hideComposerError();

    if (!query) {
      showComposerError("请输入合规咨询问题后再发送。");
      return;
    }
    if (query.length > MAX_QUERY_LEN) {
      showComposerError(`输入内容不能超过 ${MAX_QUERY_LEN} 个字符。`);
      return;
    }
    if (state.streaming.active) {
      return;
    }

    const session = getActiveSession();

    // 构造多轮 history（不含当前待提问消息）
    const history = session.messages
      .filter((m) => (m.role === "user" || m.role === "assistant") && m.content && !m.error)
      .slice(-MAX_HISTORY_MESSAGES)
      .map((m) => ({ role: m.role, content: m.content }));

    if (session.messages.length === 0) {
      session.title = truncateTitle(query);
    }

    const userMsg = {
      id: generateId("msg"),
      role: "user",
      content: query,
      createdAt: new Date().toISOString()
    };

    const assistantMsg = {
      id: generateId("msg"),
      role: "assistant",
      content: "",
      citations: [],
      rewrittenQuery: null,
      originalQuery: query,
      wasRewritten: false,
      fallbackReason: "",
      hasCoverage: null,
      confidence: null,
      needHuman: false,
      invalidCitationsRemoved: [],
      degradedLlm: false,
      error: null,
      createdAt: new Date().toISOString()
    };

    session.messages.push(userMsg, assistantMsg);
    session.updatedAt = new Date().toISOString();
    saveSessions();
    renderSessions();
    renderChat(true);

    const controller = new AbortController();
    state.streaming = {
      active: true,
      controller,
      sessionId: session.id,
      messageId: assistantMsg.id,
      rafPending: false
    };
    setStreamingUi(true);

    try {
      const response = await fetch("/api/chat/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream"
        },
        body: JSON.stringify({
          query,
          history,
          filters: {
            doc_type: state.filters.docType || null,
            issuer: state.filters.issuer || null
          },
          top_k: state.retrievalParams.topK,
          min_cosine: state.retrievalParams.minCosine
        }),
        signal: controller.signal
      });

      if (!response.ok) {
        let errDetail = `请求失败（HTTP ${response.status}）`;
        try {
          const errJson = await response.json();
          if (typeof errJson?.detail === "string") {
            errDetail = errJson.detail;
          } else if (Array.isArray(errJson?.detail) && errJson.detail[0]?.msg) {
            errDetail = errJson.detail[0].msg;
          } else if (errJson?.message) {
            errDetail = errJson.message;
          }
        } catch (_) {
          // 保持默认 HTTP 错误文本
        }
        throw new Error(errDetail);
      }

      if (!response.body) {
        throw new Error("浏览器未返回可读流（ReadableStream）。");
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      const handleSseEvent = (eventName, data) => {
        if (eventName === "rewrite") {
          assistantMsg.originalQuery = data.original_query || query;
          assistantMsg.wasRewritten = Boolean(data.was_rewritten);
          assistantMsg.rewrittenQuery = data.was_rewritten ? data.rewritten_query || null : null;
          assistantMsg.fallbackReason = typeof data.fallback_reason === "string" ? data.fallback_reason : "";
          scheduleStreamingDomUpdate(assistantMsg.id);
        } else if (eventName === "citations") {
          assistantMsg.citations = Array.isArray(data.citations) ? data.citations : [];
          scheduleStreamingDomUpdate(assistantMsg.id);
        } else if (eventName === "token") {
          assistantMsg.content += String(data.delta || "");
          scheduleStreamingDomUpdate(assistantMsg.id);
        } else if (eventName === "done") {
          assistantMsg.hasCoverage = typeof data.has_coverage === "boolean" ? data.has_coverage : null;
          assistantMsg.confidence = typeof data.confidence === "number" ? data.confidence : null;
          assistantMsg.needHuman = Boolean(data.need_human);
          assistantMsg.invalidCitationsRemoved = Array.isArray(data.invalid_citations_removed)
            ? data.invalid_citations_removed
            : [];
          assistantMsg.degradedLlm = Boolean(data.degraded_llm);
          scheduleStreamingDomUpdate(assistantMsg.id);
        } else if (eventName === "error") {
          const codePrefix = data.code ? `[${data.code}] ` : "";
          assistantMsg.error = `${codePrefix}${data.message || "流式生成发生错误"}`;
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (value) {
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            processSseFrame(frame, handleSseEvent);
          }
        }
        if (done) {
          buffer += decoder.decode();
          if (buffer.trim()) {
            const trailingFrames = buffer.split(/\r?\n\r?\n/);
            for (const frame of trailingFrames) {
              processSseFrame(frame, handleSseEvent);
            }
          }
          break;
        }
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        if (!assistantMsg.content) {
          assistantMsg.content = "（已停止本次回答生成）";
        }
      } else {
        assistantMsg.error = err?.message || "网络连接异常，请稍后重试。";
        showComposerError(assistantMsg.error);
      }
    } finally {
      state.streaming.active = false;
      state.streaming.controller = null;
      state.streaming.sessionId = null;
      state.streaming.messageId = null;
      state.streaming.rafPending = false;
      setStreamingUi(false);

      session.updatedAt = new Date().toISOString();
      saveSessions();
      renderSessions();
      updateStreamingMessageDom(assistantMsg.id);
    }
  }

  // ---------- 移动端侧边栏开关 ----------

  function openMobileSidebar() {
    els["session-sidebar"]?.classList.remove("-translate-x-full");
    els["sidebar-backdrop"]?.classList.remove("hidden");
  }

  function closeMobileSidebar() {
    els["session-sidebar"]?.classList.add("-translate-x-full");
    els["sidebar-backdrop"]?.classList.add("hidden");
  }

  // ---------- 事件绑定 ----------

  function bindEvents() {
    // 移动端侧边栏
    els["open-sidebar-btn"]?.addEventListener("click", openMobileSidebar);
    els["close-sidebar-btn"]?.addEventListener("click", closeMobileSidebar);
    els["sidebar-backdrop"]?.addEventListener("click", closeMobileSidebar);

    // 新建 / 清空会话
    els["new-session-btn"]?.addEventListener("click", () => {
      if (state.streaming.active) abortStreaming();
      createSession();
      closeDrawer();
      renderSessions();
      renderChat(false);
      closeMobileSidebar();
      els["chat-input"]?.focus();
    });

    els["clear-sessions-btn"]?.addEventListener("click", () => {
      clearAllSessions();
      closeMobileSidebar();
    });

    // 侧边栏会话选择 & 删除 + 快捷示例问题（事件委托）
    document.addEventListener("click", (e) => {
      const target = e.target.closest("[data-action]");
      if (!target) return;

      const action = target.dataset.action;

      if (action === "select-session") {
        const sid = target.dataset.sessionId;
        if (!sid || sid === state.activeSessionId) return;
        if (state.streaming.active) abortStreaming();
        state.activeSessionId = sid;
        closeDrawer();
        renderSessions();
        renderChat(true);
        closeMobileSidebar();
      } else if (action === "delete-session") {
        e.stopPropagation();
        const sid = target.dataset.sessionId;
        if (sid) deleteSession(sid);
      } else if (action === "ask-starter") {
        const idx = Number(target.dataset.starterIndex);
        const item = STARTER_QUESTIONS[idx];
        if (!item) return;
        const activeSess = getActiveSession();
        if (activeSess.messages.length > 0) {
          createSession(truncateTitle(item.query));
          closeDrawer();
          renderSessions();
          renderChat(false);
        }
        closeMobileSidebar();
        sendQuestion(item.query);
      } else if (action === "open-citation") {
        const msgId = target.dataset.messageId;
        const idx = Number(target.dataset.citationIndex);
        if (msgId && Number.isInteger(idx)) {
          openDrawerForMessage(msgId, idx);
        }
      } else if (action === "open-message-citations") {
        const msgId = target.dataset.messageId;
        if (msgId) {
          openDrawerForMessage(msgId, null);
        }
      }
    });

    // doc_type 筛选按钮
    document.querySelectorAll(".doc-type-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filters.docType = btn.dataset.docType || "";
        updateFilterSummary();
      });
    });

    // issuer 下拉框筛选
    els["issuer-filter"]?.addEventListener("change", (e) => {
      state.filters.issuer = e.target.value || "";
      updateFilterSummary();
    });

    // 检索参数折叠面板
    els["retrieval-params-btn"]?.addEventListener("click", (e) => {
      e.stopPropagation();
      setRetrievalParamsPanelOpen(!state.retrievalParams.isOpen);
    });

    els["param-top-k"]?.addEventListener("input", (e) => {
      const raw = Number.parseInt(e.target.value, 10);
      const clamped = Number.isFinite(raw) ? Math.min(12, Math.max(3, raw)) : DEFAULT_TOP_K;
      state.retrievalParams.topK = clamped;
      updateRetrievalParamsUi();
    });

    els["param-min-cosine"]?.addEventListener("input", (e) => {
      const raw = Number.parseFloat(e.target.value);
      const clamped = Number.isFinite(raw) ? Math.min(0.6, Math.max(0.2, Math.round(raw * 100) / 100)) : DEFAULT_MIN_COSINE;
      state.retrievalParams.minCosine = clamped;
      updateRetrievalParamsUi();
    });

    els["reset-params-btn"]?.addEventListener("click", () => {
      state.retrievalParams.topK = DEFAULT_TOP_K;
      state.retrievalParams.minCosine = DEFAULT_MIN_COSINE;
      updateRetrievalParamsUi();
    });

    document.addEventListener("click", (e) => {
      if (!state.retrievalParams.isOpen) return;
      const wrapper = els["retrieval-params-wrapper"];
      if (wrapper && !wrapper.contains(e.target)) {
        setRetrievalParamsPanelOpen(false);
      }
    });

    // 抽屉控制
    els["close-drawer-btn"]?.addEventListener("click", closeDrawer);
    els["drawer-backdrop"]?.addEventListener("click", closeDrawer);
    els["toggle-drawer-btn"]?.addEventListener("click", () => {
      if (state.drawer.isOpen) {
        closeDrawer();
        return;
      }
      if (state.drawer.messageId) {
        openDrawerForMessage(state.drawer.messageId, state.drawer.activeCitationIndex);
        return;
      }
      const session = getActiveSession();
      const latestWithCitations = [...session.messages]
        .reverse()
        .find((m) => m.role === "assistant" && Array.isArray(m.citations) && m.citations.length > 0);
      if (latestWithCitations) {
        openDrawerForMessage(latestWithCitations.id, null);
      }
    });

    // 知识库目录弹窗
    els["open-catalog-btn"]?.addEventListener("click", openCatalogModal);
    els["close-catalog-btn"]?.addEventListener("click", closeCatalogModal);
    els["catalog-modal"]?.addEventListener("click", (e) => {
      if (e.target === els["catalog-modal"]) {
        closeCatalogModal();
      }
    });
    els["tab-regulations-btn"]?.addEventListener("click", () => setCatalogTab("regulations"));
    els["tab-standards-btn"]?.addEventListener("click", () => setCatalogTab("standards"));

    // Escape 键关闭弹窗/抽屉/参数面板
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (state.retrievalParams.isOpen) {
          setRetrievalParamsPanelOpen(false);
        } else if (state.catalogModal.isOpen) {
          closeCatalogModal();
        } else if (state.drawer.isOpen) {
          closeDrawer();
        }
      }
    });

    // 表单提交与输入框快捷键
    els["chat-form"]?.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = els["chat-input"];
      if (!input) return;
      const val = input.value;
      if (!val.trim()) {
        showComposerError("请输入合规咨询问题后再发送。");
        return;
      }
      input.value = "";
      updateCharCounter();
      sendQuestion(val);
    });

    els["chat-input"]?.addEventListener("input", () => {
      hideComposerError();
      updateCharCounter();
    });

    els["chat-input"]?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        els["chat-form"]?.requestSubmit();
      }
    });

    els["stop-stream-btn"]?.addEventListener("click", abortStreaming);
    els["dismiss-error-btn"]?.addEventListener("click", hideComposerError);
  }

  function updateCharCounter() {
    if (!els["chat-input"] || !els["char-counter"]) return;
    const len = els["chat-input"].value.length;
    els["char-counter"].textContent = `${len}/${MAX_QUERY_LEN}`;
  }

  // ---------- 启动入口 ----------

  function init() {
    cacheDom();
    state.sessions = loadSessions();
    if (state.sessions.length === 0) {
      createSession();
    } else {
      state.activeSessionId = state.sessions[0].id;
    }

    renderStarterLists();
    renderSessions();
    renderChat(true);
    updateRetrievalParamsUi();
    updateCharCounter();
    bindEvents();
    initMetadata();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
