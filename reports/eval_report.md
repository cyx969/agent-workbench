# Agent 评测报告

- 生成时间：2026-12-21T04:41:31.976308+00:00
- 用例总数：8
- 意图识别准确率：**100%**
- 工具调用准确率：**100%**

| 问题 | 期望意图 | 实际意图 | 工具 | 结果 |
| --- | --- | --- | --- | --- |
| 裂缝宽度 0.3mm 怎么处理？ | search_specs | search_specs | search_specs | 通过 |
| 渗漏流量持续增大怎么办 | search_specs | search_specs | search_specs | 通过 |
| GC-01 条文内容是什么 | get_clause | get_clause | get_clause | 通过 |
| 帮我判定裂缝 0.6mm 严重等级 | check_severity | check_severity | check_severity | 通过 |
| 现在几点 | current_time | current_time | current_time | 通过 |
| 你好 | chitchat | chitchat | - | 通过 |
| 查一下工单 WO-20261221-0001 的状态 | get_ticket | get_ticket | get_ticket | 通过 |
| 锈蚀到什么程度要做防腐 | search_specs | search_specs | search_specs | 通过 |
