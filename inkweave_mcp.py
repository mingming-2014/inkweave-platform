#!/usr/bin/env python3
"""InkWeave Hub 的 MCP stdio 启动器（任意工作目录可运行）。

MCP 客户端配置示例：
  command: python3
  args: ["/abs/path/to/inkweave_mcp.py", "--db", "/abs/path/to/output/inkweave.db"]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inkweave.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["mcp"] + sys.argv[1:]))
