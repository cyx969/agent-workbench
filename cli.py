"""命令行入口：python cli.py "问题" [--session s1] [--trace] """

from __future__ import annotations

import argparse
import json

from src.service import build_services, handle


def main() -> None:
    parser = argparse.ArgumentParser(description="水利工程运维 Agent（离线）")
    parser.add_argument("question", help="要问的问题")
    parser.add_argument("--session", default="default", help="会话 ID，用于多轮对话")
    parser.add_argument("--trace", action="store_true", help="打印工具调用轨迹")
    parser.add_argument("--key", default="local-dev-key", help="API Key")
    args = parser.parse_args()

    svc = build_services()
    result = handle(svc, args.question, args.session, api_key=args.key)
    print(f"\n[意图] {result.get('intent', '-')}  [耗时] {result.get('latency_ms')}ms")
    print(f"\n{result['answer']}")
    if args.trace:
        print("\n--- 执行轨迹 ---")
        print(json.dumps(result.get("trace", []), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
