# 金融行业数据治理与数据安全知识库及合规问答助手（V1 MVP）

面向中国金融行业（首期聚焦银行业与保险业）的**数据治理与数据安全知识库及 Web 合规咨询助手**。采用“法规全量条文 + 金融/国家标准索引卡”双层知识库架构，结合 Qdrant 向量检索与 `rank_bm25`（`jieba` 分词）RRF 混合检索，输出可逐条溯源、严格防幻觉的分层合规回答。

## 知识库内容

### Tier 1 — 7 部核心法规全文（`data/regulations/*.md`）
| 序号 | 法规名称 | 发文机关 |
| --- | --- | --- |
| 1 | 中华人民共和国数据安全法 | 全国人大 |
| 2 | 中华人民共和国个人信息保护法 | 全国人大 |
| 3 | 网络数据安全管理条例 | 国务院 |
| 4 | 银行保险机构数据安全管理办法 | 国家金融监督管理总局 |
| 5 | 银行业金融机构数据治理指引 | 原银保监会 |
| 6 | 中国人民银行业务领域数据安全管理办法 | 中国人民银行 |
| 7 | 促进和规范数据跨境流动规定 | 国家网信办 |

### Tier 2 — 5 项标准索引卡（`data/standards/standards.json`，仅含元信息、摘要与官方链接，不含标准全文）
- `JR/T 0197-2020` 金融数据安全 数据安全分级指南
- `JR/T 0223-2021` 金融数据安全 数据生命周期安全规范
- `JR/T 0171-2020` 个人金融信息保护技术规范
- `JR/T 0218-2021` 金融业数据能力建设指引
- `GB/T 35273-2020` 信息安全技术 个人信息安全规范

## 技术栈与目录结构

- **后端与检索**：Python 3.12、FastAPI、Qdrant 本地文件模式、`rank_bm25` + `jieba`、RRF 融合
- **模型接入**：DeepSeek API（对话与多轮 Query 改写）、本地 ONNX（`fastembed` + `BAAI/bge-small-zh-v1.5`）或云端 Embedding API
- **前端界面**：Tailwind CSS CDN + 原生 JS 单页应用（由 FastAPI 直接托管，零构建依赖）

```text
├── backend/
│   ├── config.py           # 环境变量配置
│   ├── models.py           # Pydantic 数据与接口模型
│   ├── main.py             # FastAPI 入口与静态资源托管
│   ├── ingest/             # 中文法条切分（编/章/节/条/款）、向量化、Qdrant+BM25 增量入库
│   └── rag/                # 混合检索、分层合规 Prompt、SSE 流式问答管线
├── data/
│   ├── regulations/        # 7 部核心法规规范 Markdown（带 YAML Frontmatter）
│   └── standards/          # 5 项标准索引卡 JSON
├── docs/
│   ├── PRD.md              # 产品需求文档
│   └── CONTRACTS.md        # 接口与数据契约规范
├── frontend/               # 单页 Web 咨询界面（对话、引用溯源抽屉、筛选器、目录弹窗）
├── scripts/                # 官方网页抓取与条文格式清洗脚本
├── .env.example            # 环境变量模板
└── requirements.txt        # Python 运行依赖
```

## 快速启动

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
   python -m backend.ingest.run
   ```

4. **启动 Web 服务**：
   ```powershell
   uvicorn backend.main:app --host 0.0.0.0 --port 8000
   ```
   浏览器访问 `http://127.0.0.1:8000` 即可使用。

## 增量扩展知识库

- 新增法规：将符合 YAML Frontmatter 规范的 Markdown 文件放入 `data/regulations/`（或通过 `scripts/clean_regulation.py` 清洗生成）。
- 新增标准卡：在 `data/standards/standards.json` 中追加标准索引项。
- 运行 `python -m backend.ingest.run`，脚本会根据 `storage/manifest.json` 中的 SHA-256 哈希自动完成增量切分、向量更新与 BM25 重建；如需全量重建可加 `--force`。
