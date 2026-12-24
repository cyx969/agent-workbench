# 水利工程运维 Agent 工作台

一个**离线可运行**的 Agent 服务示例：把单轮问答升级为具备「多轮记忆 → 意图识别 → 工具调用 → 执行轨迹 → 结构化日志 → 鉴权限流 → 自动评测」的完整链路。不依赖任何外部 API 与大模型接口，clone 下来即可跑。

## 为什么做这个项目

真实工作里的 Agent 应用不只是「调一下大模型」，而是把模型/规则决策、工具编排、可观测性、稳定性边界串起来。本项目把这套工程能力完整实现并暴露出来，便于演示与讲解。

## 快速开始

```bash
pip install -r requirements.txt

# 命令行问答（--trace 打印工具调用轨迹）
python cli.py "裂缝宽度 0.3mm 怎么处理？" --trace

# 启动 API 服务
python app.py
# http://127.0.0.1:5002/v1/chat  Header: X-API-Key: local-dev-key

# 运行评测
python -m src.evaluate

# 重新生成静态 Demo 页
python demo/build_demo.py
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v1/health` | 健康检查与已注册工具列表 |
| GET | `/v1/tools` | 导出工具 JSON Schema（Function Calling 格式） |
| POST | `/v1/chat` | 对话，body: `{"question": "...", "session_id": "..."}` |
| GET | `/v1/logs?n=10` | 查看最近 n 条结构化请求日志 |

`POST /v1/chat` 返回示例：

```json
{
  "answer": "已检索规范库，相关条文如下：...",
  "intent": "search_specs",
  "session_id": "default",
  "request_id": "a1b2c3d4e5f6",
  "latency_ms": 65.3,
  "trace": [
    {
      "thought": "检索规范库，取回带编号的条文",
      "tool": "search_specs",
      "arguments": {"query": "裂缝宽度 0.3mm 怎么处理？"},
      "observation": "..."
    }
  ],
  "status": "ok"
}
```

## 目录结构

```
agent-workbench/
├── app.py                  # Flask API：/v1/chat /health /tools /logs
├── cli.py                  # 命令行入口
├── src/
│   ├── agent.py            # Agent 主循环：意图识别、规划、执行、轨迹
│   ├── tools.py            # 工具注册表 + 6 个离线工具
│   ├── memory.py           # 多轮对话记忆（滑动窗口）
│   ├── guard.py            # API Key 鉴权 + 滑动窗口限流
│   ├── audit.py            # 结构化日志（JSONL）
│   ├── service.py          # 服务装配与统一入口
│   ├── evaluate.py         # 评测脚本（意图/工具准确率）
│   └── config.py           # 集中配置（环境变量覆盖）
├── data/ops_specs.md       # 示例规范库（16 条，非真实工程标准）
├── tests/                  # 25 个单元测试
├── demo/index.html         # 静态演示页
├── reports/                # 评测报告与请求日志
└── v2/                     # v2-langgraph 分支升级实现（LangGraph + FastAPI，不影响 v1 运行）
```

## 核心设计

1. **工具注册机制**：`@tool` 装饰器注册工具，`schemas()` 导出标准 Function Calling JSON Schema，新增工具零改动 Agent。
2. **可解释轨迹**：每一步记录 `thought / tool / arguments / observation`，回答可溯源，面试可直接讲链路。
3. **多轮记忆**：`ConversationMemory` 用滑动窗口保留最近 6 轮，避免上下文无限增长。
4. **稳定性边界**：API Key 鉴权 + 按 client 的滑动窗口限流，工具异常不击穿主循环。
5. **可观测与评测**：每次请求落一行 JSONL；评测脚本统计意图/工具准确率并生成 Markdown 报告。

## 验证结果

- `python -m pytest tests -q` → **25 passed**
- `python -m src.evaluate` → 意图准确率 100%，工具准确率 100%
- 所有工具离线运行，无需外部 API 或大模型 Key

---

## v2 升级路线（`v2-langgraph` 分支，开发中）

> 状态：**2026.12.24 已实测通过**（LangGraph StateGraph + MemorySaver checkpoint + FastAPI + SQLite 持久化与冷启动回灌 + 30 条分层评测 + Harness 策略层与优化前后对比 + 异步任务幂等/超时重试 + Langfuse trace / JSONL 兜底 + MCP Server/Client 双传输接入，全部复用 v1 组件）；真实 LLM 接入仍为待实现目标。
> 升级内容全部放在 `v2/` 目录，本分支根目录的 v1 代码可继续独立运行；配置与依赖以根目录 `.env.example` / `requirements.txt` 为准（已包含 v2 增量注释）。

### 架构目标

```mermaid
flowchart TD
    C[Client: Flask API / CLI / Demo] --> G[Auth & RateLimit + request_id]
    G --> S[Service Layer: /task /task/async /task/{id} /eval]
    S --> A[AsyncTaskManager: 幂等键 + 超时 + 有限重试]
    A --> LG[LangGraph StateGraph + checkpoint]
    LG --> P[planner: 策略层 + 结构化计划]
    LG --> T[tool_node: MCP Client 或本地 @tool 混合路由]
    LG --> R[rag_node: 稀疏 + 稠密 + RRF + Rerank]
    LG --> M[memory_node: 短期摘要 + 长期记忆]
    LG --> RF[reflect_node: 失败归因与重试]
    LG --> GU[policy: 编号优先/澄清拒答/步数预算/写操作二次确认]
    LG --> DB[(SQLite 状态/记忆/异步任务)]
    A --> LF[Langfuse Trace + JSONL 兜底]
    LG --> LF
    LF --> E[Eval Runner: 30 条分层评测]
```

### 升级对照（v1 现状 → v2 目标）

| 维度 | v1（根目录已实现） | v2 目标 |
|---|---|---|
| 编排 | LangChain `@tool` 手写主循环 | ✅ 已实现：LangGraph StateGraph + MemorySaver checkpoint + 条件边 + 步数预算 + 失败归因 |
| 工具 | 6 个离线工具 + JSON Schema | ✅ 已实现：2 个规范工具封装为 MCP Server（`v2/mcp_server.py`），`v2/src/mcp_client.py` 以 memory/stdio 双传输接入 LangGraph，与其余 4 个本地工具混合路由；外部 API 工具待接 |
| 记忆 | `ConversationMemory` 6 轮滑动窗口 | ✅ 已实现：`v2/src/store.py` SQLite 持久化任务快照与全量对话历史，冷启动回灌 v1 短期窗口；长期偏好摘要待实现 |
| 检索 | `search_specs` 内 TF-IDF top_k（见 `water-rag-assistant`） | 升级该工具为 稀疏 + Embedding/FAISS + RRF + Rerank |
| 稳定性 | `guard.py` 鉴权、限流、工具异常隔离 | ✅ 已实现：`v2/src/policy.py` 编号白名单优先、YW-01 越界拒答、歧义澄清；`v2/src/async_tasks.py` 幂等键 + 超时 + 有限重试；复用 v1 守卫 + 步数预算 |
| 可观测 | `audit.py` JSONL 审计日志 | ✅ 已实现：`v2/src/tracing.py` Langfuse 全链路 trace（`agent.task` + `tool.*` 子 span），无 credentials 时自动降级 `reports/traces_v2.jsonl` |
| 评测 | 8 条标注用例（`src/evaluate.py` 硬编码） | ✅ 已实现：`v2/eval/cases.jsonl` 30 条分层集（8 baseline + 22 分层），`v2/eval/run.py` 输出分层指标、失败归因与报告，`v2/eval/compare.py` 生成优化前后对比 |

### 亲手实现清单

- [x] v1 全部模块：`src/agent.py`、`tools.py`、`memory.py`、`guard.py`、`audit.py`、`evaluate.py`、`service.py`、`config.py`
- [x] v2：`v2/src/state.py` 显式状态定义 + `Step → AgentState` 兼容转换（`_steps_from_state`）
- [x] v2：`v2/src/graph.py` LangGraph StateGraph、条件边、MemorySaver checkpoint、步数预算与失败归因
- [x] v2：`v2/src/app.py` FastAPI `/v2/task`、`/v2/task/async`、`/v2/task/async/{id}`、`/v2/tasks/async`、`/v2/task/{id}`、`/v2/tasks`、`/v2/memory/{session_id}`、`/v2/traces`、`/v2/eval`、`/v2/logs`，复用 v1 鉴权限流/记忆/审计
- [x] v2：`v2/src/store.py` SQLite 任务快照与长期记忆持久化，重启后按 `task_id` 恢复状态、冷启动回灌短期窗口
- [x] v2：`v2/eval/cases.jsonl` 30 条分层评测集 + `v2/eval/run.py` 分层指标、失败归因与报告（`reports/eval_v2.md`）
- [x] v2：`v2/src/policy.py` Harness 策略层（编号白名单优先 / YW-01 越界拒答 / 歧义澄清）+ `v2/eval/compare.py` 优化前后对比报告（`reports/eval_v2_compare.md`：90.0% → 100.0%）
- [x] v2：`v2/src/async_tasks.py` + `v2/src/store.py` 异步任务、幂等键唯一索引、超时与有限指数退避重试（结果落 SQLite）
- [x] v2：`v2/src/tracing.py` Langfuse trace（5.x SDK，`agent.task` + `tool.*` 子 span）+ JSONL 兜底与失败降级
- [x] v2：`v2/mcp_server.py` 封装 `search_specs` / `get_clause` 为 MCP Server；`v2/src/mcp_client.py` memory/stdio 双传输接入，`tool_calls.source` 标注 mcp/local，评测三传输一致（30/30）

### v2 启动命令（已实测）

```bash
pip install -r requirements.txt
pip install -r v2/requirements.txt   # v2 增量依赖
# v1 Flask 服务：http://127.0.0.1:5002
python app.py
# v2 FastAPI 服务：http://127.0.0.1:5003   Header: X-API-Key: local-dev-key
python -m v2.src.app
# 异步幂等提交（同 key 返回 200 回放，不重复执行）
curl -X POST http://127.0.0.1:5003/v2/task/async \
  -H "X-API-Key: local-dev-key" -H "Idempotency-Key: demo-001" \
  -H "Content-Type: application/json" \
  -d '{"question":"裂缝宽度 0.3mm 怎么处理？","session_id":"demo"}'
curl http://127.0.0.1:5003/v2/task/async/<task_id>
# 追踪事件（无 Langfuse credentials 时看 JSONL 兜底）
curl http://127.0.0.1:5003/v2/traces?n=10
# MCP：独立 stdio 模式启动 Server（默认 MCP_MODE=memory 进程内协议会话）
MCP_MODE=stdio python -m v2.src.app
curl http://127.0.0.1:5003/v2/mcp/tools
python -m v2.mcp_server   # 也可作为独立 MCP Server 供外部客户端接入
# 30 条分层评测（输出 reports/eval_v2.md 与 eval_v2.json）
python -m v2.eval.run
# 经 MCP 协议复测，验证与本地工具链路一致
python -m v2.eval.run --mcp memory     # 或 --mcp stdio
# 生成优化前后对比报告（reports/eval_v2_compare.md）
python -m v2.eval.compare
# 或 HTTP 评测：?layer=all|baseline|v2
curl -X POST http://127.0.0.1:5003/v2/eval
# 全量测试
python -m pytest tests v2/tests -q   # 45 passed
```

### MCP 接入说明

`v2/mcp_server.py` 用 FastMCP 把 v1 `ToolRegistry` 中的 `search_specs` / `get_clause` 按 MCP 协议暴露，可直接 `python -m v2.mcp_server`（stdio）供外部 MCP 客户端连接。`v2/src/mcp_client.py` 支持 `memory`（进程内 MCP 协议会话）与 `stdio`（跨进程子进程）两种传输，启动时由 `MCP_MODE` 控制；命中 MCP 工具列表的调用走 `MCPToolClient.call()`，其余仍走本地 v1 注册表，`tool_calls.source` 与 trace 事件标注 `mcp` / `local`；MCP 初始化失败时自动降级为本地工具，不中断服务。

### Langfuse 接入说明

在 `v2/.env.example` 中填 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` 并设为环境变量后，`/v2/health` 的 `tracing` 变为 `langfuse+jsonl`：每个任务上报根 `agent.task` span，每次工具调用上报 `tool.*` 子 span，附 intent、步数、反思、延迟与状态；`task_id` 经 MD5 映射为 Langfuse 要求的 32 位 hex `trace_id`。未配置或 SDK 异常时自动降级到本地 `reports/traces_v2.jsonl`（已 gitignore），主链路不受影响。

### v2 验证结果与已知局限

- `python -m pytest tests v2/tests -q` → **45 passed**（v1 25 + v2 20）
- `python -m v2.eval.run` → **30 条分层评测：通过率 100.0%（30/30）**，意图准确率 100%、工具准确率 100%、平均 0.97 步 / 约 6.5 ms，详见 `reports/eval_v2.md`
- **Harness 改进闭环**：优化前 27/30（90.0%）→ 优化后 30/30（100.0%），`v2-007`（编号优先）、`v2-021`（歧义澄清）、`v2-022`（YW-01 拒答）由策略层修复，未改评测集与 v1 业务代码，对比明细见 `reports/eval_v2_compare.md`
- `/v2/task` 已验证单工具检索、多步 `{{prev.level}}` 注入、策略层澄清/拒答、无 API Key 返回 401；**服务重启后** `GET /v2/task/{task_id}` 从 SQLite 恢复（`source: sqlite`），`/v2/memory/{session_id}` 长期记忆可读
- `/v2/task/async` 已验证 202 提交 / 同 key 200 回放不重复执行、超时重试与终态失败、状态落 SQLite；`/v2/traces` 可核验 `task.start → tool.span → task.end`
- MCP 接入已验证 memory / stdio 双传输、`/v2/mcp/tools` 工具 Schema、混合路由与评测一致性：`python -m v2.eval.run`、`--mcp memory`、`--mcp stdio` 均 **30/30（100%）**，平均延迟 6.39 / 7.40 / 8.72 ms
- 局限：策略层为 3 个 Bad Case 归纳的可解释边界规则，不是泛化意图分类模型；checkpointer 为进程内 `MemorySaver`（重启依赖 SQLite 快照回退）；异步超时依赖执行线程返回，超时后未强行终止后台线程；`mcp 1.19.0` 依赖 pydantic 2.11.x 内部 API，需锁定 `pydantic>=2.11.0,<2.12.0`，且 `langgraph 1.3.6` 与 `langchain-community 0.3.24` 对 `langchain-core` 版本约束存在警告（当前实测全绿，后续应迁 v1 TF-IDF 到原生 sklearn 或升级 community）；未接真实 LLM 与外部 API 工具，规范库为 16 条离线示例数据，30 条样本仅作功能验证与回归基线

