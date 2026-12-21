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
└── reports/                # 评测报告与请求日志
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

## 简历描述（可直接复制）

> **水利工程运维 Agent 工作台｜个人项目　2026.12**
> - 设计并实现「意图识别 → 工具规划 → 执行 → 观察」的 Agent 主循环，以 `@tool` 装饰器注册 6 个离线工具并导出 Function Calling JSON Schema，完整记录每步 thought/action/observation 执行轨迹。
> - 实现多轮会话记忆（滑动窗口）、API Key 鉴权与滑动窗口限流，工具异常隔离不击穿主循环；每次请求落 JSONL 结构化日志，支持请求全链路追溯。
> - 编写评测脚本覆盖 8 个标注用例，意图与工具调用准确率均达 100%；25 个单元测试全部通过，提供 Flask API、CLI 与静态 Demo 页三种交付形态。
