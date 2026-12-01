# 系统接口与数据契约规范（CONTRACTS）

本文档为金融数据治理与数据安全知识库及问答助手（V1 MVP）的**唯一权威契约**。所有模块开发与联调必须严格遵循本文档定义，不得擅自更改字段名、路径、事件名或数据格式。

---

## 1. 仓库文件所有权矩阵（Strict File Ownership）

| 角色 / Worker | 独占拥有路径（Own） | 禁止修改路径（Do NOT Touch） |
| --- | --- | --- |
| `architect` | `docs/PRD.md`, `docs/CONTRACTS.md`, `requirements.txt`, `.env.example`, `.gitignore`, 各目录 `.gitkeep` | `scripts/`, `data/regulations/*.md`, `data/standards/*.json`, `backend/`, `frontend/`, `tests/` |
| `data-eng` | `scripts/`（含 `fetch_regulations.py`, `clean_regulation.py` 等）, `data/`（含 `data/regulations/*.md`, `data/standards/standards.json`, 可选本地回退文件 `data/raw/*`） | `docs/`, `requirements.txt`, `.env.example`, `backend/`, `frontend/`, `tests/` |
| `backend-eng` | `backend/`（含 `backend/__init__.py`, `backend/config.py`, `backend/models.py`, `backend/main.py`, `backend/ingest/*`, `backend/rag/*`） | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `frontend/`, `tests/` |
| `frontend-eng` | `frontend/`（含 `frontend/index.html`, `frontend/app.js`, `frontend/styles.css`） | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `backend/`, `tests/` |
| `verifier` | `tests/`（所有 `pytest` 自动化测试文件） | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `backend/`, `frontend/` |
| 运行时产物（Git 忽略） | `storage/qdrant/`, `storage/bm25_index.pkl`, `storage/manifest.json`（由 `backend.ingest.run` 生成） | 手工提交至 Git（保留 `storage/.gitkeep`） |

---

## 2. 环境变量契约（`.env` / `.env.example`）

`backend/config.py` 使用 `pydantic-settings` 读取根目录 `.env` 及进程环境变量，必须支持且仅使用以下精确变量名：

| 变量名 | 类型 | 默认值（示例） | 说明 |
| --- | --- | --- | --- |
| `LLM_API_KEY` | `str` | `""` | DeepSeek / OpenAI-compatible 对话与改写 API 密钥 |
| `LLM_BASE_URL` | `str` | `https://api.deepseek.com` | 对话模型 OpenAI-compatible Base URL |
| `LLM_MODEL` | `str` | `deepseek-chat` | 对话与 Query 改写模型名称 |
| `EMBEDDING_API_KEY` | `str` | `""` | 云端 Embedding API 密钥（如 SiliconFlow） |
| `EMBEDDING_BASE_URL` | `str` | `https://api.siliconflow.cn/v1` | Embedding OpenAI-compatible Base URL |
| `EMBEDDING_MODEL` | `str` | `BAAI/bge-m3` | 向量模型名称 |
| `EMBEDDING_DIM` | `int` | `1024` | 向量维度（必须与 Qdrant Collection 维度一致） |
| `STORAGE_DIR` | `str` | `./storage` | 本地持久化根目录（存放 `bm25_index.pkl`、`manifest.json`） |
| `QDRANT_PATH` | `str` | `./storage/qdrant` | Qdrant 本地文件模式存储目录 |
| `APP_HOST` | `str` | `0.0.0.0` | FastAPI 监听地址 |
| `APP_PORT` | `int` | `8000` | FastAPI 监听端口 |

---

## 3. Tier 1 法规文件契约（`data/regulations/*.md`）

### 3.1 文件命名与清单
共 **7 个 `.md` 文件**，均置于 `data/regulations/` 下（建议以数字序号+英文短名命名，确保字典序稳定）：

1. `data/regulations/01_data_security_law.md` — `doc_id: "dsl_2021"`，`doc_name: "中华人民共和国数据安全法"`，`issuer: "全国人大"`
2. `data/regulations/02_personal_information_protection_law.md` — `doc_id: "pipl_2021"`，`doc_name: "中华人民共和国个人信息保护法"`，`issuer: "全国人大"`
3. `data/regulations/03_network_data_security_regulation.md` — `doc_id: "ndsr_2024"`，`doc_name: "网络数据安全管理条例"`，`issuer: "国务院"`
4. `data/regulations/04_nfra_banking_insurance_data_security.md` — `doc_id: "nfra_ds_2024"`，`doc_name: "银行保险机构数据安全管理办法"`，`issuer: "国家金融监督管理总局"`
5. `data/regulations/05_cbirc_banking_data_governance.md` — `doc_id: "cbirc_dg_2018"`，`doc_name: "银行业金融机构数据治理指引"`，`issuer: "原银保监会"`
6. `data/regulations/06_pboc_data_security_measures.md` — `doc_id: "pboc_ds_2025"`，`doc_name: "中国人民银行业务领域数据安全管理办法"`，`issuer: "中国人民银行"`
7. `data/regulations/07_cac_cross_border_data_flow.md` — `doc_id: "cac_cbdf_2024"`，`doc_name: "促进和规范数据跨境流动规定"`，`issuer: "国家网信办"`

### 3.2 YAML Frontmatter 精确 Schema
每个 `data/regulations/*.md` 文件顶部必须以 `---` 包裹合法 YAML Frontmatter，且包含以下 **9 个必填字段**（全部为字符串类型，`doc_number` 无文号时可为 `""`）：

```yaml
---
doc_id: "dsl_2021"
doc_name: "中华人民共和国数据安全法"
doc_number: "中华人民共和国主席令第八十四号"
issuer: "全国人大"
domain: "通用/金融"
category: "法律"
effective_date: "2021-09-01"
status: "现行有效"
source_url: "https://www.npc.gov.cn/..."
---
```

字段约束：
- `doc_id`: 唯一 `snake_case` 字符串，仅含 `[a-z0-9_]`。
- `doc_name`: 法规正式全称，**不带书名号 `《》`**。
- `doc_number`: 官方文号/令号，若无则为 `""`。
- `issuer`: 标准化发文机关短称（必须与上表 `issuer` 值一致，供前端筛选下拉框去重展示）。
- `domain`: 领域标签，建议取 `"通用/金融"`、`"银行保险"`、`"银行业"`、`"金融业"`。
- `category`: 法律位阶枚举之一：`"法律"` | `"行政法规"` | `"部门规章"` | `"规范性文件"`。
- `effective_date`: ISO-8601 日期格式 `"YYYY-MM-DD"`。
- `status`: 效力状态枚举之一：`"现行有效"` | `"尚未生效"` | `"已修订"` | `"已废止"`。
- `source_url`: 官方来源页面 URL（`https://...`）。

### 3.3 正文 Markdown 结构规范（供 `clean_regulation.py` 输出与 `chunker.py` 解析）
正文（UTF-8，无 HTML 标签、无网页导航/免责噪声）须按如下层级规范排版：
- `编`：`# 第X编 标题` 或单独行 `第[一二三四五六七八九十百零\d]+编\s+...`
- `章`：`## 第X章 标题` 或单独行 `第[一二三四五六七八九十百零\d]+章\s+...`
- `节`：`### 第X节 标题` 或单独行 `第[一二三四五六七八九十百零\d]+节\s+...`
- `条`：每条以 `**第X条** 条文正文...` 或 `第[一二三四五六七八九十百零\d]+条\s+条文正文...` 开头（`chunker.py` 须同时兼容无加粗与 `**第X条**` 两种行首写法，并剥离 Markdown 标记得到纯正的 `article_no` 如 `"第二十七条"`）。
- `款`：条文内不同自然款以单个换行 `\n` 分隔（不中断为新 `第X条`）。

---

## 4. Tier 2 标准索引卡契约（`data/standards/standards.json`）

### 4.1 顶层 JSON 格式
`data/standards/standards.json` 为 **UTF-8 JSON 顶层对象**，结构如下：

```json
{
  "version": "1.0",
  "standards": [
    {
      "standard_id": "jrt_0197_2020",
      "standard_no": "JR/T 0197-2020",
      "name": "金融数据安全 数据安全分级指南",
      "issuer": "中国人民银行",
      "publish_date": "2020-09-23",
      "implement_date": "2020-09-23",
      "status": "现行有效",
      "scope": "规定了金融数据安全分级的目标、原则和范围，以及数据安全定级的要素、规则和定级过程，适用于金融业机构开展数据安全分级工作。",
      "summary": "……（200-500字结构化摘要，概括核心分级框架与关键要素，严禁包含标准原文全文）……",
      "keywords": ["金融数据", "数据分级", "安全定级", "敏感度", "影响对象"],
      "official_url": "https://..."
    }
  ]
}
```

### 4.2 标准项必填字段（11 个字段，缺一不可）
| 字段名 | 类型 | 约束 |
| --- | --- | --- |
| `standard_id` | `string` | 唯一 `snake_case` ID，仅含 `[a-z0-9_]` |
| `standard_no` | `string` | 精确标准编号，如 `"JR/T 0197-2020"` |
| `name` | `string` | 标准正式名称（不带书名号） |
| `issuer` | `string` | 发布机构（4 项 `JR/T` 为 `"中国人民银行"`；`GB/T 35273-2020` 为 `"国家市场监督管理总局、国家标准化管理委员会"`） |
| `publish_date` | `string` | 发布日期 `"YYYY-MM-DD"` |
| `implement_date` | `string` | 实施日期 `"YYYY-MM-DD"` |
| `status` | `string` | `"现行有效"` \| `"已废止"` \| `"被替代"` |
| `scope` | `string` | 适用范围简述（50~200 字） |
| `summary` | `string` | 核心内容结构化摘要（150~600 字；**严禁粘贴标准全文**） |
| `keywords` | `list[string]` | 5~12 个检索关键词 |
| `official_url` | `string` | 官方公开标准信息页面 URL（`https://...`） |

须包含的 5 项标准：
1. `jrt_0197_2020` / `JR/T 0197-2020` / `金融数据安全 数据安全分级指南`
2. `jrt_0223_2021` / `JR/T 0223-2021` / `金融数据安全 数据生命周期安全规范`
3. `jrt_0171_2020` / `JR/T 0171-2020` / `个人金融信息保护技术规范`
4. `jrt_0218_2021` / `JR/T 0218-2021` / `金融业数据能力建设指引`
5. `gbt_35273_2020` / `GB/T 35273-2020` / `信息安全技术 个人信息安全规范`

---

## 5. 数据抓取与清洗脚本契约（`scripts/`）

- `scripts/fetch_regulations.py`：
  - 支持 CLI 运行：`python scripts/fetch_regulations.py [--only DOC_ID ...] [--raw-dir data/raw] [--out-dir data/regulations] [--local-only]`。
  - 默认尝试从官方 URL 抓取并保存原始文件至 `data/raw/`，随后调用清洗逻辑写入 `data/regulations/*.md`；当网络请求失败或指定 `--local-only` 时，自动回退读取 `data/raw/` 中对应 `.txt`/`.md`/`.html` 文件。
- `scripts/clean_regulation.py`：
  - 提供可导入函数（如 `clean_regulation_text(raw_text: str, metadata: dict) -> str`）及 CLI 入口，负责去除 HTML/网页噪声、规范化中文条文结构、生成符合第 3 节规范的 Markdown 文件。

---

## 6. 增量入库、切片与存储契约（`backend/ingest/` & `storage/`）

### 6.1 中文法律文本切片规则（`backend/ingest/chunker.py`）
1. **法规切分**：
   - 解析 YAML Frontmatter，按 `编 > 章 > 节 > 第X条` 层级切分。
   - 维持当前面包屑上下文：`《{doc_name}》 > {编} > {章} > {节} > {第X条}`（若无“编”或“节”则省略该段）。
   - 若单条正文 `raw_excerpt` 长度 `<= 800` 字符，整条作为一个切片，`chunk_id = "{doc_id}::{article_slug}"`（或序号保证唯一，如 `"{doc_id}::art_{seq:04d}"`）。
   - 若单条正文 `raw_excerpt` 长度 `> 800` 字符，按自然段（`款`）拆分为多个子切片（若单款仍超 800 字符，则按句号/分号拆分为不超过 800 字符的片段），`chunk_id = "{doc_id}::art_{seq:04d}_p{part}"`，并在 `breadcrumb` 末尾附加 `（第{part}段）`。
   - **索引文本 `text` 格式**：`f"{breadcrumb}\n{raw_excerpt}"`。
2. **标准索引卡切分**：
   - 每条标准生成 1 个切片：`chunk_id = f"std::{standard_id}"`，`doc_type = "standard"`。
   - `breadcrumb = f"[标准索引卡] {standard_no} {name}"`。
   - `raw_excerpt = f"适用范围：{scope}\n内容摘要：{summary}\n关键词：{'、'.join(keywords)}"`。
   - `text = f"{breadcrumb}\n发布机构：{issuer}\n{raw_excerpt}"`。

### 6.2 增量入库 CLI（`python -m backend.ingest.run`）
- 支持 CLI 参数：
  - `--force`：清空 `fin_data_gov_kb` 集合与 `manifest.json` 后全量重建。
  - `--dry-run`：仅输出拟新增/更新/删除的文件与切片统计，**禁止**调用 Embedding API 或写入 `storage/`。
  - `--mock-embedding`：按 `chunk_id` 的 SHA-256 种子生成确定性单位向量的 `EMBEDDING_DIM` 维浮点向量（L2 归一化），用于离线联调与 `pytest`。
- 进程退出码：成功返回 `0`，配置/解析/入库失败返回非 `0`。

### 6.3 `storage/manifest.json` Schema
```json
{
  "version": "1.0",
  "embedding_model": "BAAI/bge-m3",
  "embedding_dim": 1024,
  "files": {
    "data/regulations/01_data_security_law.md": {
      "sha256": "e3b0c44298fc1c149afbf4c8996fb924...",
      "doc_type": "regulation",
      "doc_ids": ["dsl_2021"],
      "chunk_ids": ["dsl_2021::art_0001", "dsl_2021::art_0002"],
      "chunk_count": 55,
      "updated_at": "2026-11-29T02:10:00Z"
    },
    "data/standards/standards.json": {
      "sha256": "...",
      "doc_type": "standard",
      "doc_ids": ["jrt_0197_2020", "jrt_0223_2021", "jrt_0171_2020", "jrt_0218_2021", "gbt_35273_2020"],
      "chunk_ids": ["std::jrt_0197_2020", "..."],
      "chunk_count": 5,
      "updated_at": "2026-11-29T02:10:00Z"
    }
  }
}
```
> 说明：`files` 的键统一使用相对于仓库根目录的 POSIX 路径（正斜杠 `/`），便于跨 Windows/Linux 稳定比对。

### 6.4 Qdrant Collection 与 Point Payload Schema
- **存储模式**：Qdrant Local File Mode（`QdrantClient(path=settings.QDRANT_PATH)`）。
- **Collection 名称**：`fin_data_gov_kb`（大小写精确一致）。
- **向量配置**：`size = settings.EMBEDDING_DIM`（默认 `1024`），`distance = Distance.COSINE`。
- **Point ID**：由 `uuid.uuid5(uuid.NAMESPACE_URL, chunk_id)` 生成确定性 UUID 字符串（满足 Qdrant UUID 主键要求）。
- **Point Payload 精确字段**（每个点必须包含全部字段，无值字符串填 `""`，无值数组填 `[]`）：

| 字段名 | 类型 | 法规切片示例 | 标准索引卡示例 |
| --- | --- | --- | --- |
| `chunk_id` | `str` | `"dsl_2021::art_0027"` | `"std::jrt_0197_2020"` |
| `doc_type` | `str` | `"regulation"` | `"standard"` |
| `doc_id` | `str` | `"dsl_2021"` | `"jrt_0197_2020"` |
| `doc_name` | `str` | `"中华人民共和国数据安全法"` | `"金融数据安全 数据安全分级指南"` |
| `doc_number` | `str` | `"中华人民共和国主席令第八十四号"` | `"JR/T 0197-2020"` |
| `issuer` | `str` | `"全国人大"` | `"中国人民银行"` |
| `domain` | `str` | `"通用/金融"` | `"金融业"` |
| `category` | `str` | `"法律"` | `"金融行业标准"`（国标为 `"国家标准"`） |
| `effective_date` | `str` | `"2021-09-01"` | `"2020-09-23"` |
| `status` | `str` | `"现行有效"` | `"现行有效"` |
| `breadcrumb` | `str` | `"《中华人民共和国数据安全法》 > 第四章 数据安全保护义务 > 第二十七条"` | `"[标准索引卡] JR/T 0197-2020 金融数据安全 数据安全分级指南"` |
| `article_no` | `str` | `"第二十七条"` | `""` |
| `text` | `str` | 面包屑 + 换行 + 条文正文 | 面包屑 + 发布机构 + 适用范围 + 摘要 + 关键词 |
| `raw_excerpt` | `str` | 纯净条文/款正文 | 适用范围 + 摘要 + 关键词 |
| `standard_no` | `str` | `""` | `"JR/T 0197-2020"` |
| `official_url` | `str` | `""` | `"https://..."` |
| `source_url` | `str` | `"https://www.npc.gov.cn/..."` | `""` |
| `keywords` | `list[str]` | `[]` | `["金融数据", "数据分级", ...]` |

### 6.5 BM25 索引契约（`{STORAGE_DIR}/bm25_index.pkl`）
Pickle 序列化字典结构：
```python
{
    "version": "1.0",
    "bm25": BM25Okapi(...),          # rank_bm25.BM25Okapi 实例
    "corpus_tokens": [[...], ...],   # 与 payloads 一一对应的 jieba 分词列表
    "payloads": [{...}, ...],        # 与 Qdrant Payload 结构完全一致的 dict 列表
}
```

---

## 7. FastAPI HTTP 与 SSE 流式接口契约（`backend/main.py`）

### 7.1 静态资源路由
1. **`GET /`**
   - 返回 `frontend/index.html`（`200 OK`, `Content-Type: text/html; charset=utf-8`）。
2. **`GET /static/{file_path}`**
   - 挂载 `frontend/` 目录，提供 `/static/app.js`、`/static/styles.css` 等静态资源。

### 7.2 `GET /api/health`
返回知识库与服务健康状态：
```json
{
  "status": "ok",
  "kb_indexed": true,
  "qdrant_collection": "fin_data_gov_kb",
  "counts": {
    "total_chunks": 420,
    "regulation_chunks": 415,
    "standard_chunks": 5,
    "regulations": 7,
    "standards": 5
  }
}
```
> 说明：当 `storage/` 尚未执行入库时，`status` 仍可为 `"ok"`，`kb_indexed` 为 `false`，`total_chunks` 为 `0`（或从 `data/` 统计源文档数量，切片数为 `0`），不得因未入库而导致 `/api/health` 返回 500。

### 7.3 `GET /api/kb/catalog`
返回前端筛选器与知识库目录弹窗所需的完整元数据目录：
```json
{
  "regulations": [
    {
      "doc_id": "dsl_2021",
      "doc_name": "中华人民共和国数据安全法",
      "doc_number": "中华人民共和国主席令第八十四号",
      "issuer": "全国人大",
      "domain": "通用/金融",
      "category": "法律",
      "effective_date": "2021-09-01",
      "status": "现行有效",
      "source_url": "https://...",
      "chunk_count": 55
    }
  ],
  "standards": [
    {
      "standard_id": "jrt_0197_2020",
      "standard_no": "JR/T 0197-2020",
      "name": "金融数据安全 数据安全分级指南",
      "issuer": "中国人民银行",
      "publish_date": "2020-09-23",
      "implement_date": "2020-09-23",
      "status": "现行有效",
      "scope": "...",
      "summary": "...",
      "keywords": ["..."],
      "official_url": "https://...",
      "chunk_count": 1
    }
  ],
  "issuers": [
    "中国人民银行",
    "全国人大",
    "原银保监会",
    "国家市场监督管理总局、国家标准化管理委员会",
    "国家网信办",
    "国家金融监督管理总局",
    "国务院"
  ],
  "counts": {
    "regulations": 7,
    "standards": 5,
    "total_chunks": 420
  }
}
```
> 说明：`issuers` 为当前知识库中所有法规与标准的去重排序 `issuer` 列表；前端直接用其填充机构筛选下拉框。`regulations` 与 `standards` 直接读取 `data/regulations/*.md` 与 `data/standards/standards.json`，并结合 `manifest.json` 为每条法规及每项标准补充 `chunk_count`（未入库时为 `0`；入库后标准索引卡通常为 `1`）。

### 7.4 `POST /api/chat/stream`（SSE 流式问答）

#### 请求体（`application/json`）
```json
{
  "query": "银行业机构开展数据分类分级有哪些法规和标准依据？",
  "history": [
    {"role": "user", "content": "上一轮提问"},
    {"role": "assistant", "content": "上一轮回答"}
  ],
  "filters": {
    "doc_type": null,
    "issuer": null
  }
}
```
字段约束：
- `query`: 必填非空字符串（去除首尾空白后长度 `>= 1`，`<= 2000`；校验失败返回 HTTP `422`）。
- `history`: 可选数组，默认 `[]`；每项含 `role` (`"user" | "assistant"`) 与 `content` (`str`)，后端截断保留最近 6~10 轮以控制上下文长度。
- `filters`: 可选对象，默认 `{"doc_type": null, "issuer": null}`；`doc_type` 允许 `null`、`"regulation"` 或 `"standard"`；`issuer` 允许 `null` 或非空字符串。

#### 响应格式（`text/event-stream; charset=utf-8`）
响应头包含 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。每个 SSE 帧严格遵循标准格式：
```text
event: <event_name>
data: <single_line_json>

```

#### SSE 事件精确定义（按典型发射顺序）

1. **`event: rewrite`**（检索改写结果，每轮必发 1 次）
   ```json
   {
     "original_query": "那重要数据出境前要评估吗？",
     "rewritten_query": "银行保险机构重要数据出境前是否需要进行数据出境安全评估？",
     "was_rewritten": true
   }
   ```
   > 若 `history` 为空，`was_rewritten` 为 `false`，`rewritten_query` 等于 `original_query`。

2. **`event: citations`**（混合检索与 RRF 重排后的引用列表，在 `token` 之前必发 1 次；无命中时发空数组 `[]`）
   ```json
   {
     "citations": [
       {
         "index": 1,
         "chunk_id": "nfra_ds_2024::art_0045",
         "doc_type": "regulation",
         "doc_id": "nfra_ds_2024",
         "doc_name": "银行保险机构数据安全管理办法",
         "doc_number": "金规〔2024〕24号",
         "issuer": "国家金融监督管理总局",
         "category": "部门规章",
         "effective_date": "2024-12-27",
         "status": "现行有效",
         "breadcrumb": "《银行保险机构数据安全管理办法》 > 第六章 数据安全风险监测与处置 > 第四十五条",
         "article_no": "第四十五条",
         "excerpt": "……条文/摘要展示文本……",
         "standard_no": "",
         "official_url": "",
         "source_url": "https://...",
         "keywords": [],
         "score": 0.032787
       }
     ]
   }
   ```
   > `index` 从 `1` 开始连续递增，与 `token` 流中出现的 `[1]`、`[2]` 行内引用徽章严格对应；`excerpt` 对应存储 Payload 中的 `raw_excerpt`；`keywords` 在 `doc_type == "standard"` 时返回标准关键词数组，在 `doc_type == "regulation"` 时返回 `[]`；`score` 为 RRF 融合得分（保留 4~6 位小数）。

3. **`event: token`**（模型流式输出片段，0 到 N 次）
   ```json
   {
     "delta": "【法规依据】\n根据《银行保险机构数据安全管理办法》第四十五条[1]"
   }
   ```

4. **`event: done`**（正常结束，必发 1 次）
   ```json
   {
     "finish_reason": "stop",
     "has_coverage": true,
     "citation_count": 4
   }
   ```
   > 无命中拒答时同样正常结束流，发射 `done` 且 `has_coverage: false`, `citation_count: 0`。

5. **`event: error`**（仅在异常时发射 1 次后结束流）
   ```json
   {
     "code": "KB_NOT_INDEXED",
     "message": "知识库尚未完成向量与 BM25 索引构建，请先执行 python -m backend.ingest.run。"
   }
   ```
   > 允许的 `code` 枚举：`"KB_NOT_INDEXED"` | `"EMBEDDING_ERROR"` | `"LLM_ERROR"` | `"VALIDATION_ERROR"` | `"INTERNAL_ERROR"`。

---

## 8. 回答格式与防幻觉契约（LLM Output Format）

后端 Prompt 必须约束助手输出遵循如下分段标记（前端将识别这些中文全角括号标题做视觉分组高亮）：
- `【法规依据】`：逐条引用召回法规，格式包含 `《{doc_name}》{article_no}` 与行内序号 `[n]`。
- `【参考标准】`：仅在召回结果含 `doc_type == "standard"` 切片时输出，格式包含 `{standard_no}《{doc_name}》`、摘要要点及 `[官方标准链接]({official_url})`，严禁编造具体条号或标准全文。
- `【实践建议】`：仅当用户问题涉及实操落地/整改方案时输出，且首句必须带免责说明（明确非监管强制条文）。
- 当 `has_coverage == false`（未检索到有效依据）时，直接输出清晰拒答与边界提示，不输出伪造的 `【法规依据】` 或 `【参考标准】`。

---

## 9. 前端契约（`frontend/`）

- 入口文件：`frontend/index.html`、`frontend/app.js`、`frontend/styles.css`。
- Tailwind CSS 通过官方 CDN（`https://cdn.tailwindcss.com`）引入，无任何 `npm` / `package.json` / 构建流程。
- `localStorage` 会话持久化 Key 固定为 `fin_dg_sessions_v1`（存储会话数组，含 `id`、`title`、`updatedAt`、`messages` 及每条助手消息对应的 `citations` 与 `rewrittenQuery`）。
- 交互硬性要求：
  1. 启动时并行请求 `GET /api/health` 与 `GET /api/kb/catalog` 渲染状态徽章、动态筛选器与目录弹窗数据。
  2. 发送提问时调用 `POST /api/chat/stream`，使用 `fetch` + `ReadableStream` 解析 SSE `event:` 与 `data:` 行（正确处理分包跨 chunk 边界）。
  3. 助手消息中的 `[1]`、`[2]` 必须渲染为可点击 `<button>` 引用徽章；点击即打开右侧 **Citation Traceability Drawer** 并聚焦定位到对应 `index` 的引用卡片。
  4. 右侧抽屉对 `doc_type === "regulation"` 展示 `doc_name`（法规名称）、`article_no`（条号）、`breadcrumb`（面包屑路径）、`doc_number`/`status`/`effective_date`、`excerpt` 与 `source_url`；对 `doc_type === "standard"` 展示 `standard_no`、`doc_name`、`issuer`、`effective_date`（实施日期）、`excerpt`（摘要）、`keywords`（关键词标签）与可点击的 `official_url`（跳转新标签页 `target="_blank" rel="noopener noreferrer"`）。
