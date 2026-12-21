"""从真实 Agent 链路生成静态演示页 demo/index.html（无外部依赖）。"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.service import build_services
OUT = ROOT / "demo" / "index.html"

QUESTIONS = [
    "裂缝宽度 0.3mm 怎么处理？",
    "帮我判定裂缝 0.6mm 严重等级",
    "在A渠段发现锈蚀，报修",
    "GC-01 条文内容是什么",
    "现在几点",
]


def collect() -> list[dict]:
    svc = build_services()
    data = []
    for i, q in enumerate(QUESTIONS):
        r = svc.agent.run(q, session_id=f"demo-{i}")
        d = r.to_dict()
        d["question"] = q
        data.append(d)
    return data


def render(data: list[dict]) -> str:
    cards = []
    for i, item in enumerate(data):
        trace_rows = []
        for step in item["trace"]:
            trace_rows.append(
                "<div class='step'>"
                f"<div class='thought'>思考：{html.escape(step['thought'])}</div>"
                f"<div class='action'>调用：<b>{html.escape(str(step['tool']))}</b> "
                f"参数 {html.escape(json.dumps(step['arguments'], ensure_ascii=False))}</div>"
                f"<div class='obs'>观察：{html.escape(step['observation'][:200])}</div>"
                "</div>"
            )
        cards.append(
            "<article class='card'>"
            f"<div class='q'>问：{html.escape(item['question'] if 'question' in item else '')}</div>"
            f"<div class='meta'>意图 {html.escape(item['intent'])} · 耗时 {item['latency_ms']} ms</div>"
            "<div class='answer'>"
            + html.escape(item["answer"]).replace("\n", "<br>")
            + "</div>"
            "<details><summary>查看工具调用轨迹</summary>"
            + "".join(trace_rows)
            + "</details></article>"
        )
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent 工作台 · 演示</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#0f1420;color:#e6e9f0;font-family:-apple-system,"Microsoft YaHei",sans-serif;line-height:1.7}}
.wrap{{max-width:900px;margin:0 auto;padding:40px 20px}}
h1{{font-size:26px;margin:0 0 6px}} .sub{{color:#8b93a7;font-size:14px;margin-bottom:28px}}
.badge{{display:inline-block;background:#1c2740;color:#7fb0ff;border:1px solid #2c3d63;border-radius:6px;padding:2px 10px;font-size:12px;margin-right:8px}}
.card{{background:#161c2b;border:1px solid #232b3d;border-radius:10px;padding:18px 20px;margin-bottom:16px}}
.q{{font-size:16px;font-weight:600;color:#fff;margin-bottom:4px}}
.meta{{font-size:12px;color:#7fb0ff;margin-bottom:10px}}
.answer{{background:#111827;border-left:3px solid #4f8cff;border-radius:6px;padding:12px 14px;font-size:14px;color:#cfd6e4}}
details{{margin-top:12px}} summary{{cursor:pointer;font-size:13px;color:#8b93a7}}
.step{{margin-top:10px;padding:10px 12px;background:#101624;border-radius:6px;font-size:13px}}
.thought{{color:#c9a227}} .action{{color:#7fb0ff;margin-top:4px}} .obs{{color:#8b93a7;margin-top:4px}}
footer{{color:#5b6478;font-size:12px;text-align:center;margin-top:30px}}
</style></head><body><div class="wrap">
<h1>水利工程运维 Agent 工作台</h1>
<div class="sub"><span class="badge">离线运行</span><span class="badge">多轮记忆</span><span class="badge">工具调用</span><span class="badge">结构化日志</span></div>
{''.join(cards)}
<footer>由真实 Agent 链路生成 · 数据来自示例规范库</footer>
</div>
<script>window.__DEMO_DATA__={payload};</script></body></html>"""


def main() -> None:
    data = collect()
    OUT.write_text(render(data), encoding="utf-8")
    print(f"demo written: {OUT} ({len(data)} cases)")


if __name__ == "__main__":
    main()
