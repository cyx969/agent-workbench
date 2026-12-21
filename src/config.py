"""集中配置：全部可用环境变量覆盖，便于部署时零改代码。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    data_path: Path = ROOT / "data" / "ops_specs.md"
    log_dir: Path = ROOT / "reports"
    api_key: str = os.getenv("AGENT_API_KEY", "local-dev-key")
    rate_limit: int = int(os.getenv("AGENT_RATE_LIMIT", "60"))  # 每分钟请求数
    memory_window: int = int(os.getenv("AGENT_MEMORY_WINDOW", "6"))  # 保留轮数
    top_k: int = int(os.getenv("AGENT_TOP_K", "3"))
    max_tool_steps: int = int(os.getenv("AGENT_MAX_STEPS", "4"))


def get_settings() -> Settings:
    return Settings()
