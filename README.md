# FlowPilot · 流程智驭

**用一笔采购申请，走通企业制度检索、预算校验、人工审批和订单创建。**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-workflow-1C3C3C)
![Next.js](https://img.shields.io/badge/Next.js-14-black?logo=next.js&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow)

[快速开始](#快速开始) · [上手演示](#上手演示) · [系统架构](#系统架构) · [接口速查](#接口速查) · [常见问题](#常见问题) · [项目结构](#项目结构)

FlowPilot 是一个面向本地演示和二次开发的企业流程助手。员工可以查制度原文、统计各部门采购单，也可以提交采购申请。每次任务都有独立的执行记录，方便开发者追踪系统为什么建单、拒绝或停下来等待审批。

**默认演示不需要大模型密钥。** 意图分类和采购参数提取使用规则，LangGraph 负责执行步骤，知识问答返回带出处的文档摘录。数据查询目前采用固定的部门统计 SQL。文末单列了开发中的多模态扩展。

| 想完成的事 | 管理台入口 | 预期结果 |
| --- | --- | --- |
| 查看服务和最近任务 | 总览 | 运行记录、知识库统计和待办数量 |
| 录入报销制度 | 知识库 | 新文档编号及分块数量 |
| 查询住宿标准 | 对话演示 | 制度原文与引用，证据不足时拒答 |
| 发起采购或查询统计 | Agent 运行 | 执行计划、工具结果、耗时和最终状态 |
| 处理超预算申请 | 审批中心 | 批准后创建已批准订单，拒绝后不建单 |

## 技术栈

Python 3.12 · FastAPI · LangGraph · SQLAlchemy(async) · MySQL 8（业务/审计）· PostgreSQL 16 + pgvector（知识库）· Redis（缓存/限流/队列）· Celery · MCP · Langfuse（自托管）· Prometheus · locust · Next.js 14 / TypeScript / Tailwind · Docker Compose · GitHub Actions

## 快速开始

准备 Python 3.12、Node.js 20、npm 和带 Compose 的 Docker 环境。在仓库根目录执行后端命令，建议使用独立虚拟环境。Compose 负责中间件，前后端分别在本机运行。

已有环境升级时请先安装依赖并执行 `alembic -n mysql upgrade head`，迁移 0005 增加运行中状态，0006 创建个人记忆表，0007 增加去重键与到期时间。


```bash
# 1. 中间件（MySQL / PostgreSQL+pgvector / Redis；可选：langfuse、prometheus）
docker compose up -d mysql postgres redis --wait

# 2. 安装（建议 conda 独立环境）
pip install -e ".[dev]"

# 3. 建表迁移（两个库）
alembic upgrade head              # PostgreSQL（知识库）
alembic -n mysql upgrade head     # MySQL（业务/审计/审批）

# 首次演示采购时初始化部门预算，已有部门会跳过
python -c "import asyncio; from app.tools.erp import seed_budgets; asyncio.run(seed_budgets())"

# 4. 启动后端
uvicorn app.main:app --port 8000  # API 文档：http://127.0.0.1:8000/docs

```

后端保持运行。在另一个终端从项目根目录启动前端。

```bash
# 5. 启动前端管理台
cd web
npm ci
npm run build
npm start   # http://localhost:3000
```

体验建议：在「Agent 运行」页点示例 `帮我提交一个采购申请，买5台服务器，单价62000元，财务部`（超预算）→ 到「审批中心」批准 → 观察订单 `PO-*` 直接置为已批准。

### 可选组件

```bash
# Celery worker + beat（审批通知/超时升级）
celery -A app.tasks.celery_app worker --pool=solo -l info      # Windows 需 solo
celery -A app.tasks.celery_app beat --pool=solo -l info

# MCP 工具服务器（stdio）
python -m mcp_server.server

# Langfuse 追踪（需先建库）
docker exec flowpilot-postgres psql -U flowpilot -d flowpilot -c "CREATE DATABASE langfuse;"
docker compose up -d langfuse prometheus
python deploy/seed_langfuse.py    # 种子 org/project/账号/API key（幂等）
# 之后以 FLOWPILOT_OBSERVABILITY_PROVIDER=langfuse 启动后端
# Langfuse UI: http://localhost:3100 （demo@flowpilot.local / FlowpilotDemo123）
```

## 上手演示

打开 [管理台](http://localhost:3000) 和 [接口文档](http://127.0.0.1:8000/docs)。先访问 [就绪探针](http://127.0.0.1:8000/readyz)，确认 MySQL、PostgreSQL 和 Redis 均返回 `ok: true`。仅访问 `/healthz` 无法判断数据库是否连接成功。

### 先验证一条能追溯来源的回答

进入「知识库」，标题填「差旅管理办法」，文档类型选 `policy`，粘贴以下示例并入库。

```markdown
# 差旅管理办法
## 住宿标准
员工在一线城市出差，住宿费每晚不超过 400 元。
## 报销时限
出差结束后 10 个工作日内提交报销单据。
```

进入「对话演示」，新建会话并提问「出差住宿费标准是什么？」。检查结果中是否包含 400 元的原文，以及对应的文档标题和分块编号。再问一个资料未涉及的问题，观察系统是否拒答。对话页可以查制度，真正发起任务请切换到「Agent 运行」。

### 再比较两笔采购

以下金额依据首次初始化的演示预算计算。初始化脚本会跳过已有部门，复用旧库时请先核对实际余额。

| 输入「Agent 运行」的示例 | 计算过程 | 预期行为 |
| --- | --- | --- |
| 帮我提交一个采购申请，买2台服务器，单价62000元，技术部 | 124,000 元 ≤ 318,000 元 | 创建 `pending_approval` 订单 |
| 帮我提交一个采购申请，买5台服务器，单价62000元，财务部 | 310,000 元 > 127,200 元 | 任务进入 `needs_human`，此时尚未建单 |

第二笔任务挂起后，在「审批中心」找到同一线程。选择批准，返回的 `order_no` 可用于查询 ERP 订单。要体验拒绝分支，请重新提交一笔新任务，再选择拒绝。

**运行成功与订单获批是两个不同的状态。** 例如，审批人拒绝申请后，工作流已按要求完成，因此运行状态可以是 `succeeded`，但不会有订单号。预算内的 `pending_approval` 是 ERP 订单状态，也不会出现在超预算待办列表里。

## 系统架构

```mermaid
flowchart TD
    Web[Next.js 管理台] --> API[FastAPI]
    API --> Chat[对话与问题改写]
    API --> KB[文档入库与检索]
    API --> Graph[LangGraph 工作流]
    Chat --> KB
    Chat --> Redis[(Redis 缓存与限流)]
    KB --> PG[(PostgreSQL + pgvector)]
    Graph --> KB
    Graph --> Tools[工具注册表]
    MCP[MCP stdio] --> Tools
    Tools --> ERP[模拟 ERP]
    ERP --> SQL[(MySQL)]
    Chat --> SQL
    Graph --> SQL
    Graph --> Gate[超预算审批]
    Gate --> SQL
    Gate --> Worker[Celery 通知与超时检查]
    Worker --> Redis
```

### 一次检索如何得到答案

1. **整理文档。** [解析器](app/rag/parsing.py) 提取文本，[分块器](app/rag/chunking.py) 为制度保留章节路径，尽量把表格和上下文放在一起。重复正文通过内容摘要识别。
2. **构建索引。** 同一分块保存中文词项和向量。默认使用本地特征哈希向量，便于离线复现。更换向量模型后，应在独立库重新构建索引，避免混用不同模型的向量。
3. **处理追问。** [问题改写器](app/chat/rewriter.py) 从最近的用户消息中提取主题，尝试替换「它」等代词。会话历史保存在 MySQL，可选择开启跨会话个人记忆。
4. **合并候选。** [检索器](app/rag/retriever.py) 从全文和向量两路各取最多 20 条候选。RRF 根据各自的名次合并分数，让两路都靠前的片段优先出现。
5. **判断证据是否充分。** 先检查词法覆盖率，无词项命中时才允许向量相似度兜底。默认返回前 5 个片段，[对话服务](app/chat/service.py) 最多摘录其中 3 个。文档变更后会尝试清理旧答案缓存。

### 一次采购如何避免重复建单

[计划器](app/agent/planner.py) 选择受支持的流程，[执行图](app/agent/graph.py) 逐步执行，[审批模块](app/agent/approvals.py) 记录人工决策。

- **发起任务**时，先在 MySQL 登记唯一线程编号。重复编号会触发冲突，避免重复执行已开始的任务。
- **查询预算**失败时，读取操作最多尝试三次。仍然失败就终止任务，不会把缺失预算当成零元处理。
- **超额挂起**时，审批记录落库后才通知审批人。恢复时会重放当前节点，因此只在首次创建待办时发送通知。
- **执行建单**时只尝试一次。若网络超时导致结果不确定，先查询订单和执行轨迹，再决定是否重新申请。

## 接口速查

默认业务前缀为 `/api/v1`。下表省略此前缀，健康探针和指标接口直接位于根路径。

| 方法与路径 | 用途 |
| --- | --- |
| `POST /kb/documents/file` | 用表单字段 `file`、`title`、`doc_type` 上传文件，支持有文本层的 PDF、DOCX、Markdown 和 TXT |
| `GET /kb/search` | 指定 `query` 和可选的 `top_k`，独立检查检索结果 |
| `POST /chat/sessions` | 创建会话并取得 `session_id` |
| `POST /chat/messages` | 使用同一用户标识和会话编号提交问题 |
| `POST /agent/run` | 发起一次任务，省略 `thread_id` 时服务端自动生成 |
| `GET /agent/runs` | 查看最近任务与执行轨迹 |
| `GET /agent/approvals?status=pending` | 列出超预算待办 |
| `POST /agent/approvals/{thread_id}/decision` | 提交 `approved` 或 `rejected` 决定 |
| `GET /erp/orders/{order_no}` | 核对订单金额和状态 |
| `GET /tools` | 查看 HTTP 可调用的工具 |

下面的 Bash 示例可验证任务入口。它只执行部门统计，不会创建采购订单。

```bash
curl -sS http://127.0.0.1:8000/api/v1/agent/run \
  -H 'Content-Type: application/json' \
  -d '{"query":"统计一下各部门的采购单总数"}'
```

## 配置与排查

默认值见 [配置源码](app/core/config.py)，本地覆盖项可参考 [.env.example](.env.example)。修改后重启相应进程。不要把含密钥的 `.env` 提交到仓库。

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `FLOWPILOT_EMBEDDING_PROVIDER` | `hashing` | 选择本地向量或兼容的嵌入服务 |
| `FLOWPILOT_EMBEDDING_DIM` | `1024` | 需与数据库向量列维度一致 |
| `FLOWPILOT_MIN_LEXICAL_COVERAGE` | `0.15` | 检索证据的最低词法覆盖率 |
| `FLOWPILOT_VECTOR_REFUSAL_THRESHOLD` | `0.45` | 无词项命中时的向量阈值 |
| `FLOWPILOT_SEMANTIC_CACHE_THRESHOLD` | `0.92` | 复用聊天回答所需的相似度 |
| `FLOWPILOT_RATE_LIMIT_PER_MINUTE` | `60` | 聊天消息每个来源 IP 的分钟配额 |
| `NEXT_PUBLIC_API_BASE` | `http://127.0.0.1:8000` | 前端构建时使用的后端地址，不含业务前缀 |

## 对话上下文与断点

- 最近消息默认限制为 40 条、4000 字符。改写器仅使用用户提问，当前输入单独计入预算。已移出窗口的问答按消息编号增量摘录，每次最多补处理 64 条，摘要与游标保存在 MySQL 的会话元数据里。摘要读取失败时仍可使用近期问题。
- 默认上下文预算为 8192，预留输出 1024，摘要上限 512。当前仅统计文字改写阶段的输入和历史，不包含附件、检索结果或未来模型的协议开销。默认按 UTF-8 字节保守估算。配置 tiktoken 编码名后按该编码计算，首次加载可能下载词表，失败时回退到字节估算。请通过响应中的 `context.encoding` 核对计数方式。
- 单机断点默认保存到启动目录下的 `.flowpilot/checkpoints.sqlite`。请限制该目录访问权限，使用持久卷或明确配置绝对路径。重启恢复针对已经挂起且尚未决策的审批，不保证在审批提交、ERP 写入和审计更新之间崩溃时自动恢复。不要跨环境共用文件。
- 语义缓存按用户与会话分区，更新知识库后通过全局版本使旧缓存失效。用户标识不替代认证。

## 常见问题

| 现象 | 排查顺序 |
| --- | --- |
| 页面能打开，统计为空 | 检查 `/readyz`、`docker compose ps` 和两个库的迁移版本。空库本身也可能没有记录 |
| 采购提示找不到预算 | 确认已执行预算初始化，核对部门名称，使用 `GET /api/v1/erp/budgets/{department}` 查询 |
| 上传 PDF 后没有分块 | 检查文字能否复制。仅含扫描图片的 PDF 需要先提取文字 |
| 审批返回 409 | 核对是否已决策、断点文件是否存在以及重启后是否使用相同路径 |
| 收到 429 | 按响应中的 `Retry-After` 等待，再检查调用频率 |
| 看不到审批通知 | 确认 Celery worker 已运行，定时检查还需 beat。演示通知写入日志，不会发真实邮件 |

## 运行边界

- 这是本地演示项目。对话页提供带引用的文档摘录，提交采购请使用「Agent 运行」。意图、参数和计划由规则识别，建议按页面示例输入。模拟 ERP 的预算为演示快照，订单不会自动扣减额度。
- 仅在可信环境使用。用户标识用于区分会话，尚未接入身份认证和角色授权。Compose 端口默认只绑定本机。请勿将演示 API 直接暴露到公网。
- 每次发起任务使用新的 `thread_id`，重复提交返回 409。审批记录存入 MySQL，新任务的执行断点保存在本机 SQLite 文件中，重启时需保留原文件和原 MySQL 数据。旧版本的内存断点无法迁移。断点缺失时返回 409，保留待审批状态。
- HTTP 不开放自定义 SQL 和 Python。MCP 默认提供四个 ERP 工具和只读 SQL。只有在隔离的可信环境中才可设置 `FLOWPILOT_ENABLE_MCP_PYTHON=1` 启用本机 Python 执行，子进程可访问宿主机资源。

## 测试 · 评测 · 压测

**集成测试和检索、Agent 评测会清空知识库、会话、订单或审批数据。** 先为测试单独配置 MySQL、PostgreSQL 和 Redis 并完成迁移。下方临时环境变量仅用于一次性测试环境，勿写入日常开发的 .env。GitHub CI 在独立环境中自动执行迁移和集成测试。

```bash
# 日常本地验证，无需数据库
pytest -m "not integration" -q
python -m evals --suites intent

# 仅在可清空的测试环境运行（Bash）
FLOWPILOT_ALLOW_TEST_RESET=1 pytest -m integration -q
FLOWPILOT_ALLOW_TEST_RESET=1 python -m evals

# 压测（先以限流放开的 profile 启动后端）
locust -f loadtest/locustfile.py --headless -u 50 -r 10 \
    --run-time 60s --host http://127.0.0.1:8000 --csv loadtest/reports/run --only-summary

# Lint
ruff check app tests evals mcp_server loadtest deploy
```

## 项目结构

```
flowpilot/
├── app/
│   ├── agent/        # LangGraph 编排（plan/execute/review）、实体抽取、审批、运行审计
│   ├── rag/          # 解析、分块、嵌入、混合检索、拒答门控、知识库服务
│   ├── chat/         # 意图识别、查询改写、会话、问答编排
│   ├── tools/        # 工具注册表 + 6 个工具（采购/ERP/只读 SQL/Python）
│   ├── tasks/        # Celery 通知与升级任务
│   ├── observability/# Tracer 抽象（noop/langfuse）+ Prometheus 指标
│   ├── cache/        # 语义缓存、滑动窗口限流
│   ├── api/          # REST 路由（kb/chat/erp/agent/tools/health）
│   ├── db/           # MySQL/PG/Redis 引擎 + ORM 模型
│   └── core/         # 配置、结构化日志
├── mcp_server/       # MCP stdio 服务器
├── evals/            # 评测框架：黄金集、指标、judge、runner（双门禁）
├── loadtest/         # locust 压测脚本
├── web/              # Next.js 14 管理台（TypeScript）
├── deploy/           # prometheus.yml、langfuse 种子脚本
├── alembic/          # PG 迁移（+ alembic_mysql/ MySQL 迁移）
└── .github/workflows/ci.yml   # lint + 单测 + 集成 + 前端 build
```

## 开发预览

> 下表展示包含媒体扩展的开发版本。当前默认分支已有知识库文件上传 API，前端文件选择、回答导出、图片、视频与语音功能尚未随代码发布。仅在包含对应源码和 `media` 依赖组的版本使用以下步骤。

| 信息类型 | 输入 | 输出 |
| --- | --- | --- |
| 文本 | 对话提问、Agent 任务、知识库粘贴 | 屏幕文字、引用、运行轨迹 |
| 文档 | 知识库支持 PDF 文本层、DOCX 正文和表格、UTF-8 TXT 与 Markdown，每份最多 10 MiB | 对话和 Agent 的单条回答可下载 DOCX、TXT，或通过浏览器打印另存 PDF |
| 图片 | JPEG、PNG、WebP，本地 OCR 或选配视觉模型 | 识别文本或画面回答，不生成图片 |
| 视频 | MP4、WebM 采样画面，不含音轨 | 分帧文字或视觉回答，不生成视频 |
| 语音 | 浏览器普通话听写，可编辑草稿 | 浏览器朗读回答，可停止，不生成音频文件 |

在「知识库」选择文件后点「入库」，再在「对话演示」中提问。导出的是当前回答，原始文件的排版和插图不会随回答导出。加密 PDF 需先解密，扫描件可先对截图进行文字识别。暂不直接解析旧版 DOC、Excel 或 PowerPoint。

### 图片、视频与语音

在「对话演示」新建会话，选择「添加图片 / 视频」。首次安装请执行 `pip install -e ".[dev,media]"`。不安装媒体扩展时，纯文字功能仍可使用。

- **本地提取文字**使用 RapidOCR 识别截图、票据和视频中的文字。可以将结果填回提问框，核对金额、姓名和编号之后手动提问。
- **视觉问答**需要配置支持多图片的 Chat Completions 接口。在本地环境设置 `FLOWPILOT_VISION_URL`（完整接口地址）、`FLOWPILOT_VISION_MODEL` 和按需设置的 `FLOWPILOT_VISION_KEY`。默认关闭，启用后用户确认才发送采样图片和问题。外部服务可能收费，勿上传未获授权的资料。
- 支持 JPEG、PNG、WebP 和浏览器可解码的 MP4、WebM，最大 50 MiB。视频最长两分钟，最多均匀采样 6 帧，不解析音轨，可能遗漏短暂动作。每帧长边不超过 1280 像素，压缩后最多 1 MiB。历史只保存问题和回答，后续看图追问需重新附图。
- **语音输入**通过浏览器普通话听写生成草稿，不自动提交。仅在支持该接口且允许麦克风访问的浏览器中使用，识别服务可能联网。当前不支持上传录音文件。
- **朗读回答**可在对话和 Agent 最终结果中手动播放或停止。中文音色和可用性取决于设备与浏览器。

## 开发与验证

[持续集成工作流](.github/workflows/ci.yml) 在推送到主分支或提交拉取请求时执行检查。后端先运行 Ruff、单元测试和离线意图评测，再启动一次性中间件、执行迁移和集成测试。前端单独安装锁定依赖并构建。

建议从 [采购集成测试](tests/test_integration_agent.py)、[审批恢复测试](tests/test_integration_hitl.py) 和 [回归测试](tests/test_regressions.py) 开始阅读。修改检索策略时，再看 [评测入口](evals/runner.py) 如何比较质量阈值与历史基线。

## License

本项目使用 [MIT 许可证](LICENSE)。

## 个人记忆（默认关闭）

先执行 MySQL 迁移，再在聊天页开启个人记忆并新建会话。开关在当前标签页生效，普通会话与个人会话分开显示。浏览器生成随机凭证，通过 X-FlowPilot-Memory 请求头访问，服务器仅将摘要作为归属标识。请使用本机或 HTTPS 环境。凭证保存在 localStorage，同一浏览器配置的其他使用者可以访问，清除站点数据后无法凭用户名恢复。企业部署仍需接入账户认证。

- 发送“记住：我偏好简洁回答”，后续知识库回答优先展示第一条摘录。发送“记住：我希望详细回答”恢复默认篇幅。
- 发送“记住：我负责设备采购”或“记住：上周完成了设备验收”，再到另一个会话发送“回忆：设备”。也可查询“回忆：偏好”“回忆：事实”“回忆：经历”或“查看记忆”。
- 每次保存一条，限 240 字。分类使用关键词规则。主题召回在最近 100 条中按字面包含和本地字符二元组向量相似度排序，最多显示 5 条，不能保证识别同义词。内容属于用户自述，不能作为审批依据。
- 记忆指令和回复只在当前界面临时显示。记忆本身以明文单独存入 MySQL，关闭开关、删除会话均不会清除。敏感词过滤仅作辅助，请勿输入秘密或个人敏感数据。普通问答、附件和模型回答不会自动写入个人记忆。

### 记忆管理与保留期限

开启个人记忆后，展开「管理个人记忆」可分页查看来源、类别、到期时间及逐条永久删除。面板已打开时可点击刷新。删除仅影响个人记忆表，当前屏幕已显示的文字不会被撤回。

- 相同内容不重复写入，也不续期。单独声明的简洁回答和详细回答偏好互相替换。其他事实不自动推断冲突，变更时请删除旧条目。
- 新增经历保留 90 天，到期后在下次保存、查询或打开管理面板时清理。偏好、事实与迁移前的记录默认长期保留。没有后台定时清理任务。
- 运行 pytest tests/test_memory_phase3.py tests/test_memory_phase4.py 可离线检查召回、凭证隔离及记忆生命周期。

### 可选的大模型记忆决策

先运行 alembic -n mysql upgrade head 应用 0008。默认仍使用本地规则。管理员可配置 FLOWPILOT_MEMORY_URL（完整的 OpenAI 兼容 Chat Completions HTTPS 地址，本机允许 HTTP）、FLOWPILOT_MEMORY_MODEL 和可选的 FLOWPILOT_MEMORY_KEY。启用前须确认模型服务可以处理这些数据，并告知使用者。

开启后，显式“记住：”会将本次自述和最多五条同一用户的候选记忆发给模型。明确的回答篇幅偏好仍在本地处理。候选从最近 100 条中按字符向量筛选，无命中时取最近三条。模型给出分类、原文片段和关系建议，程序保留完整原话。每次请只提交一个事实。

新增直接保存，重复提示后忽略。更新、合并或疑似冲突会展示旧内容与可编辑的确认指令，只有发送该指令才替换。合并采用原文拼接。模型异常或返回无效目标时按本地规则保存，可能产生语义重复。管理面板保留最近五个旧版本，删除或到期时一并清除。旧版本不会送给模型。
