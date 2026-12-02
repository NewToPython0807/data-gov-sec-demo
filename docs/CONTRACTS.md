# 系统接口与数据契约规范（CONTRACTS · V2）

本文档为金融数据治理与数据安全知识库及问答助手（V2）的**唯一权威契约**。**任何后续开发工作必须先更新 `docs/PRD.md` 与本文档，再修改代码或数据**；所有模块开发与联调须严格遵循本文档定义。

---

## 1. 仓库文件所有权矩阵（Strict File Ownership）

| 角色 / Worker | 独占拥有路径（Own） | 禁止修改路径（Do NOT Touch） |
| --- | --- | --- |
| `architect` | `docs/PRD.md`, `docs/CONTRACTS.md`, `requirements.txt`, `.env.example`, `.gitignore` | `scripts/`, `data/`, `backend/`, `frontend/`, `eval/`, `start.bat` |
| `data-eng` / `data-v2` | `scripts/`（含 `fetch_regulations.py`, `clean_regulation.py`）, `data/`（`data/regulations/*.md`, `data/standards/standards.json`） | `docs/`, `requirements.txt`, `.env.example`, `backend/`, `frontend/`, `eval/` |
| `backend-eng` / `rag-v2` | `backend/`（`__init__.py`, `config.py`, `models.py`, `textutil.py`, `logger.py`, `main.py`, `ingest/*`, `rag/*`）, `start.bat` | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `frontend/`, `eval/` |
| `frontend-eng` / `ui-v2` | `frontend/`（`index.html`, `app.js`, `styles.css`）, `README.md` | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `backend/`, `eval/`, `start.bat` |
| `qa-v2` | `eval/`（`eval/questions.jsonl`, `eval/dialog_rounds.jsonl`, `eval/run_eval.py`） | `docs/`, `requirements.txt`, `.env.example`, `scripts/`, `data/`, `backend/`, `frontend/`, `start.bat` |
| 运行时产物（Git 忽略） | `storage/qdrant/`, `storage/bm25_index.pkl`, `storage/manifest.json`, `storage/logs/app.log`, `storage/logs/ingest_history.jsonl`, `storage/logs/eval_summary.json` | 手工提交至 Git（保留 `storage/.gitkeep`） |

---

## 2. 环境变量契约（`.env` / `.env.example`）

`backend/config.py` 使用 `pydantic-settings` 读取根目录 `.env` 及进程环境变量，必须支持且仅使用以下精确变量名：

| 变量名 | 类型 | V2 默认值 / 推荐配置 | 说明 |
| --- | --- | --- | --- |
| `LLM_API_KEY` | `str` | `""` | DeepSeek / OpenAI-compatible 对话与改写 API 密钥 |
| `LLM_BASE_URL` | `str` | `https://api.deepseek.com` | 对话模型 OpenAI-compatible Base URL |
| `LLM_MODEL` | `str` | `deepseek-chat` | 对话与 Query 改写模型名称 |
| `EMBEDDING_API_KEY` | `str` | `local`（云端模式填真实 Key） | 本地 `fastembed` 模式填 `local`；云端模式填对应平台 API Key |
| `EMBEDDING_BASE_URL` | `str` | `local`（或云端 URL） | `local` / `fastembed` 启用本地 ONNX；否则走 OpenAI-compatible 或 DashScope SDK |
| `EMBEDDING_MODEL` | `str` | `BAAI/bge-small-zh-v1.5` | 本地 ONNX 模型或云端模型名（如 `BAAI/bge-m3` / `qwen3-vl-embedding`） |
| `EMBEDDING_DIM` | `int` | `512`（云端 `bge-m3` 等为 `1024`） | 向量维度（必须与 Qdrant Collection 维度一致） |
| `STORAGE_DIR` | `str` | `./storage` | 本地持久化根目录（存放 `bm25_index.pkl`、`manifest.json`、`logs/`） |
| `QDRANT_PATH` | `str` | `./storage/qdrant` | Qdrant 本地文件模式存储目录 |
| `APP_HOST` | `str` | `0.0.0.0` | FastAPI 监听地址 |
| `APP_PORT` | `int` | `8000` | FastAPI 监听端口 |

---

## 3. Tier 1 法规文件契约（`data/regulations/*.md`）

### 3.1 文件命名与清单
共 **9 个 `.md` 文件**，均置于 `data/regulations/` 下：

1. `data/regulations/01_data_security_law.md` — `doc_id: "dsl_2021"`，`doc_name: "中华人民共和国数据安全法"`，`issuer: "全国人大"`
2. `data/regulations/02_personal_information_protection_law.md` — `doc_id: "pipl_2021"`，`doc_name: "中华人民共和国个人信息保护法"`，`issuer: "全国人大"`
3. `data/regulations/03_network_data_security_regulation.md` — `doc_id: "ndsr_2024"`，`doc_name: "网络数据安全管理条例"`，`issuer: "国务院"`
4. `data/regulations/04_nfra_banking_insurance_data_security.md` — `doc_id: "nfra_ds_2024"`，`doc_name: "银行保险机构数据安全管理办法"`，`issuer: "国家金融监督管理总局"`（`status: "现行有效（同时废止银保监办发〔2022〕118号）"`）
5. `data/regulations/05_cbirc_banking_data_governance.md` — `doc_id: "cbirc_dg_2018"`，`doc_name: "银行业金融机构数据治理指引"`，`issuer: "原银保监会"`
6. `data/regulations/06_pboc_data_security_measures.md` — `doc_id: "pboc_ds_2025"`，`doc_name: "中国人民银行业务领域数据安全管理办法"`，`issuer: "中国人民银行"`
7. `data/regulations/07_cac_cross_border_data_flow.md` — `doc_id: "cac_cbdf_2024"`，`doc_name: "促进和规范数据跨境流动规定"`，`issuer: "国家网信办"`
8. `data/regulations/08_cybersecurity_law_2025.md` — `doc_id: "csl_2025"`，`doc_name: "中华人民共和国网络安全法（2025年修正）"`，`issuer: "全国人大"`
9. `data/regulations/09_pboc_consumer_protection.md` — `doc_id: "pbc_consumer_2020"`，`doc_name: "中国人民银行金融消费者权益保护实施办法"`，`issuer: "中国人民银行"`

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

### 4.2 标准项必填字段（12 个字段，缺一不可）
| 字段名 | 类型 | 约束 |
| --- | --- | --- |
| `standard_id` | `string` | 唯一 `snake_case` ID，仅含 `[a-z0-9_]` |
| `standard_no` | `string` | 精确标准编号，如 `"JR/T 0197-2020"` |
| `name` | `string` | 标准正式名称（不带书名号） |
| `issuer` | `string` | 发布机构（4 项 `JR/T` 为 `"中国人民银行"`；3 项 `GB/T` 为 `"国家市场监督管理总局、国家标准化管理委员会"`） |
| `publish_date` | `string` | 发布日期 `"YYYY-MM-DD"` |
| `implement_date` | `string` | 实施日期 `"YYYY-MM-DD"` |
| `status` | `string` | `"现行有效"` \| `"已废止"` \| `"被替代"` |
| `scope` | `string` | 适用范围简述（50~200 字） |
| `summary` | `string` | 核心内容结构化摘要（150~600 字；**严禁粘贴标准全文**） |
| `keywords` | `list[string]` | 5~12 个检索关键词 |
| `official_url` | `string` | 官方公开标准信息页面 URL（`https://...`） |
| `url_verified` | `bool` | `true` 表示直达具体标准详情页；`false` 表示为机构/标准平台首页（前端显示“链接待复核”） |

须包含的 7 项标准：
1. `jrt_0197_2020` / `JR/T 0197-2020` / `金融数据安全 数据安全分级指南`（`url_verified: false`）
2. `jrt_0223_2021` / `JR/T 0223-2021` / `金融数据安全 数据生命周期安全规范`（`url_verified: false`）
3. `jrt_0171_2020` / `JR/T 0171-2020` / `个人金融信息保护技术规范`（`url_verified: false`）
4. `jrt_0218_2021` / `JR/T 0218-2021` / `金融业数据能力建设指引`（`url_verified: false`）
5. `gbt_35273_2020` / `GB/T 35273-2020` / `信息安全技术 个人信息安全规范`（`url_verified: true`）
6. `gbt_36073_2018` / `GB/T 36073-2018` / `数据管理能力成熟度评估模型（DCMM）`（`url_verified: false`）
7. `gbt_43697_2024` / `GB/T 43697-2024` / `数据安全技术 数据分类分级规则`（`url_verified: false`）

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

### 6.2 增量入库与回滚 CLI（`python -m backend.ingest.run`）
- 支持 CLI 参数：
  - `--force`：清空 `fin_data_gov_kb` 集合与 `manifest.json` 后全量重建。
  - `--dry-run`：仅输出拟新增/更新/删除的文件与切片统计，**禁止**调用 Embedding 模型或写入 `storage/`。
  - `--mock-embedding`：按 `chunk_id` 的 SHA-256 种子生成确定性单位向量的 `EMBEDDING_DIM` 维浮点向量（L2 归一化），用于离线联调与测试。
  - `--rollback DOC_ID`：按 `doc_id` 删除 Qdrant 中该文档全部点位、更新 `manifest.json`、同步重建 BM25 并失效检索缓存。
- **V2 工程守卫**：
  - 非 `--force` 模式下校验 `manifest.json` 的 `embedding_model` 与 `embedding_dim`，不匹配即抛异常阻断混写。
  - 修改文件支持按 `(chunk_id, text_hash, embed_model)` 复用已有向量，仅重编码新增或变更条文；所有入库/回滚记录追加写入 `{STORAGE_DIR}/logs/ingest_history.jsonl`。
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
| `article_num` | `int` | `27` | `0` |
| `url_verified` | `bool` | `true` | `false`（或 `true`） |
| `text_hash` | `str` | `"a1b2c3d4e5f60718"` | `"9f8e7d6c5b4a3210"` |
| `embed_model` | `str` | `"BAAI/bge-small-zh-v1.5"` | `"BAAI/bge-small-zh-v1.5"` |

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
    "total_chunks": 555,
    "regulation_chunks": 548,
    "standard_chunks": 7,
    "regulations": 9,
    "standards": 7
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
      "url_verified": false,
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
    "regulations": 9,
    "standards": 7,
    "total_chunks": 555
  }
}
```
> 说明：`issuers` 为当前知识库中所有法规与标准的去重排序 `issuer` 列表；前端直接用其填充机构筛选下拉框。`regulations` 与 `standards` 直接读取 `data/regulations/*.md` 与 `data/standards/standards.json`，并结合 `manifest.json` 为每条法规及每项标准补充 `chunk_count`（未入库时为 `0`；入库后标准索引卡通常为 `1`）与 `url_verified`。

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
  },
  "top_k": 8,
  "min_cosine": 0.25
}
```
字段约束：
- `query`: 必填非空字符串（去除首尾空白后长度 `>= 1`，`<= 2000`；校验失败返回 HTTP `422`）。
- `history`: 可选数组，默认 `[]`；每项含 `role` (`"user" | "assistant"`) 与 `content` (`str`)，后端截断保留最近 6~10 轮以控制上下文长度。
- `filters`: 可选对象，默认 `{"doc_type": null, "issuer": null}`；`doc_type` 允许 `null`、`"regulation"` 或 `"standard"`；`issuer` 允许 `null` 或非空字符串。
- `top_k`: 可选整数（`1 <= top_k <= 20`），不传则使用检索器默认 `8`。
- `min_cosine`: 可选浮点数（`0.0 <= min_cosine <= 1.0`），不传则使用检索器默认 `0.25`。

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
     "was_rewritten": true,
     "fallback_reason": ""
   }
   ```
   > 若 `history` 为空或未触发 `needs_rewrite`（含 `topic_switch`），`was_rewritten` 为 `false`，`rewritten_query` 等于 `original_query`。若改写后触发质量回退，`fallback_reason` 为 `"rewritten_worse"` 或 `"rewritten_invalid"`。

2. **`event: citations`**（混合检索与 RRF 重排后的引用列表，在 `token` 之前必发 1 次；无命中或域外拦截时发空数组 `[]`）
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
         "status": "现行有效（同时废止银保监办发〔2022〕118号）",
         "breadcrumb": "《银行保险机构数据安全管理办法》 > 第六章 数据安全风险监测与处置 > 第四十五条",
         "article_no": "第四十五条",
         "excerpt": "……条文/摘要展示文本……",
         "standard_no": "",
         "official_url": "",
         "source_url": "https://...",
         "keywords": [],
         "score": 0.032787,
         "article_num": 45,
         "url_verified": true,
         "exact_match": false,
         "cosine_score": 0.8418
       }
     ]
   }
   ```
   > `index` 从 `1` 开始连续递增，与 `token` 流中出现的 `[1]`、`[2]` 行内引用徽章严格对应；`excerpt` 对应存储 Payload 中的 `raw_excerpt`；`keywords` 在 `doc_type == "standard"` 时返回标准关键词数组，在 `doc_type == "regulation"` 时返回 `[]`；`score` 为 RRF 融合得分，`exact_match` 标识是否命中精确条号直达，`cosine_score` 为原始向量余弦相似度。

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
     "citation_count": 4,
     "confidence": 0.8418,
     "need_human": false,
     "invalid_citations_removed": [],
     "degraded_llm": false
   }
   ```
   > 无命中或域外拦截拒答时发射 `done` 且 `has_coverage: false`, `citation_count: 0`, `need_human: true`。若大模型不可用但检索命中依据，发射 `has_coverage: true`, `degraded_llm: true`, `need_human: true`。`invalid_citations_removed` 记录后验引用审计发现的未召回法条引用列表。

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

- **纯标准检索确定性模板**：当召回结果仅含 `doc_type == "standard"` 时跳过大模型，直接输出标准号、名称、摘要与官方链接（`url_verified=False` 时附注 `（链接待复核）`）；若问句追问具体章节条款，强制追加 `该标准全文未收录，仅提供标准信息与官方链接。`。
- **含法规切片时分层输出**（前端识别中文全角括号标题做视觉分组高亮）：
  - `【法规依据】`：逐条引用召回法规，格式包含 `《{doc_name}》{article_no}` 与行内序号 `[n]`。
  - `【参考标准】`：仅在召回结果含 `doc_type == "standard"` 切片时输出，格式包含 `{standard_no}《{doc_name}》`、摘要要点及 `[官方标准链接]({official_url})`，严禁编造具体条号或标准全文。
  - `【实践建议】`：仅当用户问题涉及实操落地/整改方案时输出，且首句必须带免责说明（明确非监管强制条文）。
- **生成后引用审计与拒答**：LLM 流式结束后校验回答内全部 `《X》第Y条` 是否存在于召回 `citations` 中，未命中项记录至 `invalid_citations_removed`；当 `has_coverage == false`（未检索到有效依据或命中 `《X》` 域外拦截）时，直接输出清晰拒答与边界提示。

---

## 9. 前端契约（`frontend/`）

- 入口文件：`frontend/index.html`、`frontend/app.js`、`frontend/styles.css`。
- Tailwind CSS 通过官方 CDN（`https://cdn.tailwindcss.com`）引入，无任何 `npm` / `package.json` / 构建流程。
- `localStorage` 会话持久化 Key 固定为 `fin_dg_sessions_v1`（存储会话数组，含 `id`、`title`、`updatedAt`、`messages` 及每条助手消息对应的 `citations`、`rewrittenQuery`、`fallbackReason`、`needHuman`、`degradedLlm`、`invalidCitations`）。
- 交互硬性要求：
  1. 启动时并行请求 `GET /api/health` 与 `GET /api/kb/catalog` 渲染状态徽章、动态筛选器与目录弹窗数据；顶部控制栏提供折叠式 `Top-K`（3~12）与 `min_cosine`（0.20~0.60）参数面板，输入区底部常驻合规免责声明。
  2. 发送提问时调用 `POST /api/chat/stream`，使用 `fetch` + `ReadableStream` 解析 SSE `event:` 与 `data:` 行（正确处理分包跨 chunk 边界）。
  3. 助手消息中的 `[1]`、`[2]` 必须渲染为可点击 `<button>` 引用徽章；点击即打开右侧 **Citation Traceability Drawer** 并聚焦定位到对应 `index` 的引用卡片；当 `done.need_human === true && has_coverage`、`degraded_llm`、`invalid_citations_removed` 非空或 `rewrite.fallback_reason` 非空时展示对应提示横幅。
  4. 右侧抽屉对 `doc_type === "regulation"` 展示 `doc_name`（法规名称）、`article_no`（条号）、`exact_match`（`精确命中`徽章）、`breadcrumb`（面包屑路径）、`doc_number`/`status`/`effective_date`、`excerpt` 与 `source_url`；对 `doc_type === "standard"` 展示 `standard_no`、`doc_name`、`issuer`、`effective_date`（实施日期）、`excerpt`（摘要）、`keywords`（关键词标签）、`url_verified`（`官方直达` / `链接待复核`）与可点击的 `official_url`（跳转新标签页 `target="_blank" rel="noopener noreferrer"`）。
