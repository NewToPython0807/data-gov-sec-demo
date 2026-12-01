# 金融行业数据治理与数据安全知识库及合规问答助手（V2）

面向中国金融行业（聚焦银行业与保险业）的**数据治理与数据安全知识库及 Web 合规咨询助手**。采用“法规全量条文 + 金融/国家标准索引卡”双层知识库架构，结合 Qdrant 向量检索、`rank_bm25`（法律分词增强 + `jieba`）RRF 混合检索与精确条款匹配三路召回，输出可逐条溯源、严格防幻觉的分层合规回答。

## 知识库内容

### Tier 1 — 9 部核心法规全文（`data/regulations/*.md`，共 548 条）
| 序号 | `doc_id` | 法规名称 | 发文机关 |
| --- | --- | --- | --- |
| 1 | `dsl_2021` | 中华人民共和国数据安全法 | 全国人大 |
| 2 | `pipl_2021` | 中华人民共和国个人信息保护法 | 全国人大 |
| 3 | `ndsr_2024` | 网络数据安全管理条例 | 国务院 |
| 4 | `nfra_ds_2024` | 银行保险机构数据安全管理办法 | 国家金融监督管理总局 |
| 5 | `cbirc_dg_2018` | 银行业金融机构数据治理指引 | 原银保监会 |
| 6 | `pboc_ds_2025` | 中国人民银行业务领域数据安全管理办法 | 中国人民银行 |
| 7 | `cac_cbdf_2024` | 促进和规范数据跨境流动规定 | 国家网信办 |
| 8 | `csl_2025` | 中华人民共和国网络安全法（2025年修正） | 全国人大 |
| 9 | `pbc_consumer_2020` | 中国人民银行金融消费者权益保护实施办法 | 中国人民银行 |

### Tier 2 — 7 项标准索引卡（`data/standards/standards.json`，仅含元信息、摘要与官方链接，不含标准全文）
- `JR/T 0197-2020` 金融数据安全 数据安全分级指南
- `JR/T 0223-2021` 金融数据安全 数据生命周期安全规范
- `JR/T 0171-2020` 个人金融信息保护技术规范
- `JR/T 0218-2021` 金融业数据能力建设指引
- `GB/T 35273-2020` 信息安全技术 个人信息安全规范（`url_verified: true`）
- `GB/T 36073-2018` 数据管理能力成熟度评估模型（DCMM）
- `GB/T 43697-2024` 数据安全技术 数据分类分级规则

## V2 安全与精度增强特性

- **域外法规拦截门控（Out-of-Scope Gate）**：检索前识别问句中的 `《法规名》` 并动态解析别名，若未收录于知识库则立即拦截拒答并列出已收录法规清单，避免张冠李戴。
- **三路混合检索与精确条文命中（`exact_match`）**：除 Qdrant 语义向量与 BM25 法律分词（`tokenize_legal_zh` 显式保留第X条/标准号/`DCMM`）外，对 `《法规》第X条` 触发精确条款通道，优先置顶并在前端引用面板标注 `精确命中`。
- **监管主体智能消歧**：针对“银行/商业银行”等无明确人行后缀的提问，结合 `ENTITY_DOC_PREFERENCE` 优先提升《银行保险机构数据安全管理办法》《银行业金融机构数据治理指引》权重。
- **智能改写门控与质量回退**：仅在多轮指代追问时触发改写；若改写后无命中、丢失精确条款或 Top-1 相似度显著下降（`rewritten_worse` / `rewritten_invalid`），自动回退原问句检索并在前端显示回退提示。
- **纯标准检索确定性卡片模板**：命中纯标准索引卡时免调用 LLM 直接输出结构化卡片；依据 `url_verified` 区分展示 `官方直达` 与 `链接待复核`，并在追问标准细则章节时明确提示“该标准全文未收录”。
- **生成后验审计与优雅降级**：对生成文本中的 `《法规》第X条` 执行后验核验，未在检索原文中命中的引用记入 `invalid_citations_removed` 并在界面提示核对；LLM 密钥缺失或调用异常时自动降级展示已检出原文证据并触发 `need_human` 人工复核横幅。
- **前端可控检索与合规免责**：顶部支持折叠式「检索参数」面板（调节 `Top-K: 3..12` 与 `min_cosine: 0.20..0.60`），输入区常驻合规免责声明。

## 技术栈与目录结构

- **后端与检索**：Python 3.12、FastAPI、Qdrant 本地文件模式、`rank_bm25` + `jieba`、RRF 融合
- **模型接入**：DeepSeek API（对话与多轮 Query 改写）、本地 ONNX（`fastembed` + `BAAI/bge-small-zh-v1.5`）或云端 Embedding API
- **前端界面**：Tailwind CSS CDN + 原生 JS 单页应用（由 FastAPI 直接托管，零构建依赖）

```text
├── backend/
│   ├── config.py           # 环境变量配置
│   ├── logger.py           # 脱敏结构化 JSONL 日志（storage/logs/app.log）
│   ├── models.py           # Pydantic 数据与 SSE 接口模型
│   ├── textutil.py         # 中文条号解析、法规别名、监管主体映射与法律分词
│   ├── main.py             # FastAPI 入口与静态资源托管
│   ├── ingest/             # 中文法条切分、向量 NaN/Inf 校验、增量/复用入库与 --rollback
│   └── rag/                # 三路混合检索、改写门控、确定性标准卡、后验审计与流式管线
├── data/
│   ├── regulations/        # 9 部核心法规规范 Markdown（带 YAML Frontmatter）
│   └── standards/          # 7 项标准索引卡 JSON（含 url_verified 标识）
├── docs/
│   ├── PRD.md              # 产品需求文档
│   └── CONTRACTS.md        # 接口与数据契约规范
├── eval/
│   ├── questions.jsonl     # 12 题基准评测集（法规/标准/域外拒答）
│   ├── dialog_rounds.jsonl # 3 轮银行监管主体消歧评测场景
│   └── run_eval.py         # 离线/端到端回归评测脚本
├── frontend/               # 单页 Web 咨询界面（对话、参数面板、引用溯源抽屉、目录弹窗）
├── scripts/                # 官方网页抓取、条文格式清洗与连续性校验脚本
├── start.bat               # Windows 一键启动脚本（端口检测与自动打开浏览器）
├── .env.example            # 环境变量模板
└── requirements.txt        # Python 运行依赖
```

## 快速启动

### 方式一：Windows 一键启动（推荐）
完成依赖安装、`.env` 配置与首次索引构建后，直接双击或在终端运行：
```powershell
.\start.bat
```
`start.bat` 会自动检测 `http://127.0.0.1:8000/api/health`：若服务已在运行则直接打开浏览器；若端口 8000 被其他程序占用，则自动回退至 `8001` 端口启动并打开浏览器。

### 方式二：手动命令行启动
1. **安装依赖**（建议使用 Python 3.12）：
   ```powershell
   pip install -r requirements.txt
   ```

2. **配置环境变量**：
   ```powershell
   Copy-Item .env.example .env
   ```
   编辑 `.env` 填入你的 `LLM_API_KEY`（DeepSeek API Key）。向量模型默认使用本地 ONNX `BAAI/bge-small-zh-v1.5`（首次入库自动下载约 90MB 模型，无需额外向量 API Key）；如需切换硅基流动或阿里云百炼，可参考 `.env.example` 注释调整。

3. **构建本地知识库索引**：
   ```powershell
   python -m backend.ingest.run --force
   ```

4. **启动 Web 服务**：
   ```powershell
   uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```
   浏览器访问 `http://127.0.0.1:8000` 即可使用。

## 增量入库、回滚与质量评测

### 增量入库与单文档回滚（`--rollback`）
- 新增法规：将符合 YAML Frontmatter 规范的 Markdown 文件放入 `data/regulations/`（或通过 `scripts/clean_regulation.py --check-continuity` 清洗校验）。
- 新增标准卡：在 `data/standards/standards.json` 中追加标准索引项并标注 `url_verified`。
- 增量更新：`python -m backend.ingest.run` 会依据 `storage/manifest.json` 的 SHA-256 与 chunk 级 `text_hash` 仅对变更切片重新生成向量（若切换 Embedding 模型或维度，将触发一致性保护并提示使用 `--force` 全量重建）。
- 单文档回滚：如需下线或撤回某个已入库法规/标准（例如 `csl_2025`），可执行：
  ```powershell
  python -m backend.ingest.run --rollback csl_2025
  ```
  该命令会删除 Qdrant 中对应 `doc_id` 向量点、更新 `storage/manifest.json`、重建 BM25 索引、清理进程内检索缓存，并在 `storage/logs/ingest_history.jsonl` 记录审计日志。

### 自动化评测（`eval/run_eval.py`）
项目内置可离线执行的回归评测套件，覆盖 12 道固定合规问句、3 轮银行业多轮消歧对话以及标准全文拒答校验：
```powershell
# 离线检索与确定性门控评测（无需调用外部 LLM）
python -m eval.run_eval --top-k 8 --min-cosine 0.25

# 包含 DeepSeek 在线生成的端到端评测
python -m eval.run_eval --with-llm
```
评测摘要将保存至 `storage/logs/eval_summary.json`；当综合命中率 `>= 0.85`、域外拒答 `2/2`、银行业 R2 消歧通过且 `T-01`（《数据安全法》第31条）精确命中并排名第 1 时返回退出码 `0`。
