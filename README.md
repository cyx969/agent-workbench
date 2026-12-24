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

> 状态：**2026.12.24 最小可运行版已实测通过**（LangGraph StateGraph + MemorySaver checkpoint + FastAPI + 条件边 + 步数预算 + 失败归因，全部复用 v1 组件）；MCP、SQLite 持久化、异步幂等、Langfuse、30 条分层评测仍为待实现目标，请勿提前写入简历。
> 升级内容全部放在 `v2/` 目录，本分支根目录的 v1 代码可继续独立运行；配置与依赖以根目录 `.env.example` / `requirements.txt` 为准（已包含 v2 增量注释）。

### 架构目标

```mermaid
flowchart TD
    C[Client: Flask API / CLI / Demo] --> G[Auth & RateLimit + request_id]
    G --> S[Service Layer: /task /task/async /task/{id} /eval]
    S --> LG[LangGraph StateGraph + checkpoint]
    LG --> P[planner: 结构化计划]
    LG --> T[tool_node: @tool / MCP Client / 外部API]
    LG --> R[rag_node: 稀疏 + 稠密 + RRF + Rerank]
    LG --> M[memory_node: 短期摘要 + 长期记忆]
    LG --> RF[reflect_node: 失败归因与重试]
    LG --> GU[policy: 步数/token预算/写操作二次确认]
    LG --> DB[(SQLite 状态与记忆持久化)]
    LG --> LF[Langfuse Trace + JSONL 兜底]
    LF --> E[Eval Runner: 30 条分层评测]
```

### 升级对照（v1 现状 → v2 目标）

| 维度 | v1（根目录已实现） | v2 目标 |
|---|---|---|
| 编排 | LangChain `@tool` 手写主循环 | ✅ 已实现：LangGraph StateGraph + MemorySaver checkpoint + 条件边 + 步数预算 + 失败归因 |
| 工具 | 6 个离线工具 + JSON Schema | 保留 6 个，封装 1–2 个为 MCP Server，另接 1 个外部 API 工具 |
| 记忆 | `ConversationMemory` 6 轮滑动窗口 | 在其基础上扩展 SQLite 持久化：短期摘要 + 长期任务状态与偏好 |
| 检索 | `search_specs` 内 TF-IDF top_k（见 `water-rag-assistant`） | 升级该工具为 稀疏 + Embedding/FAISS + RRF + Rerank |
| 稳定性 | `guard.py` 鉴权、限流、工具异常隔离 | 复用 v1 守卫，新增 `policy.py` 做异步任务 + 超时重试 + 幂等键 + 写操作二次确认 |
| 可观测 | `audit.py` JSONL 审计日志 | Langfuse 全链路 trace，JSONL 保留兜底 |
| 评测 | 8 条标注用例（`src/evaluate.py` 硬编码） | `v2/eval/cases.jsonl` 外置分层评测集，先迁移 v1 的 8 条作 baseline，再扩到 30 条 |

### 亲手实现清单

- [x] v1 全部模块：`src/agent.py`、`tools.py`、`memory.py`、`guard.py`、`audit.py`、`evaluate.py`、`service.py`、`config.py`
- [x] v2：`v2/src/state.py` 显式状态定义 + `Step → AgentState` 兼容转换（`_steps_from_state`）
- [x] v2：`v2/src/graph.py` LangGraph StateGraph、条件边、MemorySaver checkpoint、步数预算与失败归因
- [x] v2：`v2/src/app.py` FastAPI `/v2/task`、`/v2/task/{id}`、`/v2/eval`、`/v2/logs`，复用 v1 鉴权限流/记忆/审计
- [ ] v2：MCP Server 封装与 Client 接入
- [ ] v2：SQLite 记忆持久化
- [ ] v2：异步任务、超时重试与幂等键（`policy.py`）
- [ ] v2：Langfuse trace 接入
- [ ] v2：30 条分层评测集与优化前后对比报告

### v2 启动命令（已实测）

```bash
pip install -r requirements.txt
# v1 Flask 服务：http://127.0.0.1:5002
python app.py
# v2 FastAPI 服务：http://127.0.0.1:5003   Header: X-API-Key: local-dev-key
python -m v2.src.app
# HTTP 评测（跑 8 条 v1 baseline）
curl -X POST http://127.0.0.1:5003/v2/eval
# 全量测试
python -m pytest tests v2/tests -q   # 31 passed
```

### v2 验证结果与已知局限

- `python -m pytest tests v2/tests -q` → **31 passed**（v1 25 + v2 6）
- `/v2/eval` → 8 条 baseline 意图准确率 100%、工具准确率 100%（8/8 功能验证，样本量有限）
- `/v2/task` 已验证单工具检索、多步 `{{prev.level}}` 注入、checkpoint 按 `task_id` 回查、无 API Key 返回 401
- `v2/eval/cases.jsonl` 含 8 条迁移的 v1 baseline + 3 条分层 schema 示例（`v2-demo-*`，非真实标注数据）
- 局限：checkpointer 为进程内 `MemorySaver`（重启即失）；未接 MCP / SQLite / 异步幂等 / Langfuse / 真实 LLM，规范库为离线示例数据

