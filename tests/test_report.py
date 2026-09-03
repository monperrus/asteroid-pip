from __future__ import annotations

import json

from asteroid_pip._report import as_json, table


def test_table_aligns_columns() -> None:
    out = table(["name", "version"], [["msgpack", "1.2.2"], ["cryptography", "50.0.1"]])
    lines = out.splitlines()
    assert lines[0].startswith("name")
    assert "version" in lines[0]
    # header/separator/2 rows
    assert len(lines) == 4
    # separator line is dashes matching column widths
    assert set(lines[1].replace(" ", "")) <= {"-"}


def test_table_empty_rows() -> None:
    out = table(["a", "b"], [])
    assert out.splitlines() == ["a  b", "-  -"]


def test_as_json_round_trips() -> None:
    data = [{"name": "requests", "ok": True}]
    assert json.loads(as_json(data)) == data


def test_as_json_handles_non_serializable_via_default_str() -> None:
    from pathlib import Path

    out = as_json({"path": Path("/tmp/x.whl")})
    assert json.loads(out) == {"path": "/tmp/x.whl"}
