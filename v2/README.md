# agent-harness-v2

> 基于 [`cyx969/agent-workbench`](https://github.com/cyx969/agent-workbench) 的生产级 Harness 升级版，围绕「水利工程运维」同一业务场景，补齐 LangGraph 状态机、MCP、长期记忆、异步幂等、可观测与分层评测。
> 分支：`v2-langgraph`（本目录为 v2 升级骨架，v1 完整实现见仓库根目录）
> 状态：**开发中（2026.12.24 初始化）** — 下列「升级目标」为待实现项，完成前请勿作为已交付成果写入简历。

## 1. 项目定位

把离线可运行的单循环 Agent 工作台升级为具备显式状态、断点恢复、工具协议、上下文策略、稳定性边界与可量化评测的 Agent Harness。所有设计对应 2026 年 Agent 应用/Harness 实习岗位的真实工程要求。

## 2. 架构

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
    LG --> GU[guard_node: 步数/token预算/写操作二次确认]
    LG --> DB[(SQLite 状态与记忆持久化)]
    LG --> LF[Langfuse Trace]
    LF --> E[Eval Runner: 30 条分层评测]
```

## 3. 升级对照（从 v1 到 v2）

| 维度 | v1（`agent-workbench`） | v2 目标 |
|---|---|---|
| 编排 | LangChain `@tool` 手写主循环 | LangGraph StateGraph + checkpoint + 条件边 + 步数/预算约束 |
| 工具 | 6 个离线工具 + JSON Schema | 保留 6 个，封装 1–2 个为 MCP Server，另接 1 个外部 API 工具 |
| 记忆 | 6 轮滑动窗口 | SQLite 持久化：短期摘要 + 长期任务状态与偏好 |
| 检索 | TF-IDF（见 `water-rag-assistant`） | 稀疏 + Embedding/FAISS + RRF + Rerank |
| 稳定性 | 鉴权、限流、工具异常隔离 | 异步任务 + 超时重试 + 幂等键 + 写操作二次确认 |
| 可观测 | JSONL 审计日志 | Langfuse 全链路 trace + JSONL 兜底 |
| 评测 | 8 条标注用例 | 30 条分层评测集 + 优化前后对比报告 |

## 4. 我亲手实现的部分

- [x] v1 全部模块：`src/agent.py`、`tools.py`、`memory.py`、`guard.py`、`audit.py`、`evaluate.py`（见原仓库）
- [ ] v2：`src/state.py` 状态定义与节点骨架
- [ ] v2：LangGraph 编排与 checkpoint 恢复
- [ ] v2：MCP Server 封装与 Client 接入
- [ ] v2：SQLite 记忆持久化
- [ ] v2：异步任务、超时重试与幂等键
- [ ] v2：Langfuse trace 接入
- [ ] v2：30 条分层评测集与对比报告

## 5. 快速启动（待实现后补真实命令）

```bash
pip install -r requirements.txt
cp .env.example .env
python -m src.app
python -m eval.run --report reports/eval.md
python -m pytest tests -q
```

## 6. 评测与结果

评测集分层设计见 `eval/cases.jsonl`（当前仅含 schema 示例，非真实标注数据）。
完成后的对比报告将写入 `reports/`，包含：任务成功率、工具调用准确率、Hit@1、MRR@3、P95 延迟、平均 token 成本。

## 7. 已知局限

当前处于初始化阶段；v1 的 8 条评测用例样本量有限，规范库为离线示例数据，未接真实 LLM 与长程多步任务。
