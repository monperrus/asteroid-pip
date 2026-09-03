"""Plain-text console tables and JSON output. No dependency on a terminal
formatting library — this tool is about installing packages on a device that
doesn't have room for extras, so it doesn't carry any itself."""

from __future__ import annotations

import json
from typing import Any


def table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    lines = []
    lines.append("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    lines.append("  ".join("-" * w for w in widths))
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def as_json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)
