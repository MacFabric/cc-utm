# /// script
# requires-python = ">=3.12"
# dependencies = ["mcp>=2.3,<3"]
# ///
"""Entry point for the utm MCP server (stdio). Launched by Claude Code via `uv run --script`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from utm.allowlist import AllowList, default_path  # noqa: E402
from utm.app import build_server  # noqa: E402
from utm.backend import UTM, Awake  # noqa: E402


def main() -> None:
    build_server(UTM(), AllowList(default_path()), Awake()).run("stdio")


if __name__ == "__main__":
    main()
