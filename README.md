# 流程智驭 FlowPilot

> 企业级多 Agent 智能流程自动化与知识运营平台 —— 从员工的一句话到审批闭环的全链路落地。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-multi--agent-1C3C3C)
![Next.js](https://img.shields.io/badge/Next.js-14-black?logo=next.js&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow)

## 这是什么

FlowPilot 演示了一条完整的企业智能化流程：

```
员工一句话
   │
   ▼
意图识别 ──► Agent 拆解执行计划（LangGraph 编排）
   │              ├─ 查知识库：混合检索（PG 全文 + pgvector，RRF 融合）→ 引用式回答
   │              ├─ 查经营数据：按部门统计采购单（固定只读 SQL）
   │              └─ 提交采购：查预算 → 预算门 ─┬─ 预算内 → 创建待审批采购单 → 模拟 ERP
   │                                            └─ 超预算 → 挂起（HITL）→ 人工审批 → 恢复执行
   ▼
全程可观测（Langfuse 追踪 + Prometheus 指标）· 全程可评测（黄金集 + 质量门禁 + 回归基线）
```

超预算采购的真实闭环：**Agent 挂起等待 → 审批中心人工批准 → 图从断点恢复 → 采购单直接置为已批准**（拒绝则不建单）。

## 核心特性

| 模块 | 说明 |
| --- | --- |
| **RAG 全链路** | 解析（md/pdf/docx）→ 按 doc_type 定制分块 → 嵌入 → PG+pgvector；BM25 式全文检索 + 向量检索 RRF 融合；**分层拒答门控**（词法覆盖率 + 向量余弦）抑制域外幻觉；语义缓存（Redis） |
| **多 Agent 编排** | LangGraph：plan → execute（读取失败退避重试、建单只尝试一次）→ review；checkpointer 断点恢复；实体抽取驱动计划模板 |
| **HITL 审批流** | LangGraph `interrupt()` 挂起 + `Command(resume)` 恢复；审批单持久化（MySQL，thread 幂等）；重复决策 409 冲突；Celery 异步通知 + 超 30 分钟记录告警 |
| **MCP 工具层** | MCP stdio、Agent 和 HTTP 复用工具注册表，记录调用结果。HTTP 仅开放 4 个 ERP 工具 |
| **评测体系** | 3 个黄金集套件（意图/检索/Agent 端到端）+ LLM-as-judge 接口；**双门禁**：质量阈值 + 回归基线，CI 直接用退出码 |
| **可观测** | 自托管 Langfuse 全链路追踪（trace/span 与业务线程 ID 对齐）；Prometheus `/metrics`（HTTP + 6 类业务计数器）；Tracer 可插拔且永不破坏主流程 |
| **历史压测** | 全异步 FastAPI + 连接池调优；Redis 滑动窗口限流；locust 压测：**50 并发 60s，2696 请求 0 失败，p99 1.5s** |
| **前端管理台** | Next.js 14 + TypeScript：总览 / 对话演示 / Agent 运行轨迹 / 审批中心 / 知识库管理 |

## 技术栈

Python 3.12 · FastAPI · LangGraph · SQLAlchemy(async) · MySQL 8（业务/审计）· PostgreSQL 16 + pgvector（知识库）· Redis（缓存/限流/队列）· Celery · MCP · Langfuse（自托管）· Prometheus · locust · Next.js 14 / TypeScript / Tailwind · Docker Compose · GitHub Actions

## 运行边界

- 这是本地演示项目。对话页提供带引用的文档摘录，提交采购请使用「Agent 运行」。意图、参数和计划由规则识别，建议按页面示例输入。模拟 ERP 的预算为演示快照，订单不会自动扣减额度。
- 仅在可信环境使用。用户标识用于区分会话，尚未接入身份认证和角色授权。Compose 端口默认只绑定本机。请勿将演示 API 直接暴露到公网。
- 每次发起任务使用新的 `thread_id`，重复提交返回 409。审批记录存入 MySQL，执行断点保存在进程内存中。请用单进程运行并在重启前处理待审批项。断点缺失时返回 409，保留待审批状态。
- HTTP 不开放自定义 SQL 和 Python。MCP 默认提供四个 ERP 工具和只读 SQL。只有在隔离的可信环境中才可设置 `FLOWPILOT_ENABLE_MCP_PYTHON=1` 启用本机 Python 执行，子进程可访问宿主机资源。

## 快速开始

已有环境升级时请先安装依赖并执行 `alembic -n mysql upgrade head`，迁移 0005 增加运行中状态。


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

# 5. 启动前端管理台
cd web && npm install && npm run build && npm start   # http://localhost:3000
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

## 值得一看的工程决策

- **拒答门控用词法覆盖率而非余弦**：短查询（"年假有多少天"）单义词元全命中即放行，长域外问题（"…医院证明"）靠单词元偶然碰撞骗不过覆盖率——两类错误的判别信号不同。
- **预算不进工具参数**：`query_budget` 的结果只留在 trace 里，reviewer 从 trace 读——工具参数保持纯净，预算查询失败即停止执行。
- **interrupt 即审计语义**：挂起运行落库为 `needs_human`（而非 running），与审批中心状态机一致；重复决策在 DB 层抛冲突。
- **评测目标是生产代码路径**：evals 直接打 `rag.service.search` / `agent.graph.run_agent`，不用 test double；黄金集满分不是刷分，阈值门禁的价值在防回归。
- **Tracer 永不破坏主流程**：所有埋点方法吞异常，Langfuse 挂掉只是丢 trace，不是 500。
- **MCP 与 Agent 共用工具实现**：工具调用通过注册表审计，审计写入失败时记录警告。

## 路线图

- [x] R1 工程底座 · R2 RAG 链路 · R3a 无 LLM 对话闭环 · R4 MCP 工具层
- [x] R5 多 Agent 编排 · R6 HITL 审批流 + Celery
- [x] R7 评测体系 · R8 可观测 + 压测 · R9 前端管理台
- [ ] R3b LLM 接入（LLM Planner / 查询改写 / 生成式回答；`LLMJudge`、`IntentClassifier`、`Planner` 协议均已预留插槽）

## License

MIT
