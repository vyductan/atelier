"""Unit tests for vdt-precheck.py (no network, no real MCP tokens)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path
import sys

import pytest

PATH = Path(__file__).parent / "bin" / "vdt-precheck.py"
spec = importlib.util.spec_from_file_location("vdt_precheck", PATH)
assert spec and spec.loader
P = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = P
spec.loader.exec_module(P)


def fake_caller(triage=None, todo=None, testing=None, by_id=None):
    calls: list[tuple[str, dict]] = []

    def call(name: str, arguments: dict) -> dict:
        calls.append((name, arguments))
        if name == "list_tasks":
            st = arguments.get("status")
            if st == "triage":
                return {"tasks": triage or []}
            if st == "todo":
                return {"tasks": todo or []}
            if st == "testing":
                return {"tasks": testing or []}
        if name == "get_task":
            return {"task": (by_id or {})[arguments["taskId"]]}
        raise AssertionError(f"unexpected call {name} {arguments}")

    return call, calls


def test_parse_mcp_reply_supports_json_and_sse() -> None:
    json_body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "{\"tasks\": [1]}"}]}})
    assert P.parse_mcp_reply("application/json", json_body, 1) == {"tasks": [1]}

    sse_payload = json.dumps(
        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": '{"ok": true}'}]}}
    )
    sse_body = f"event: message\ndata: {sse_payload}\n\n"
    assert P.parse_mcp_reply("text/event-stream", sse_body, 2) == {"ok": True}


def test_triage_ignores_containers_and_catches_untriaged_todo() -> None:
    c1, _ = fake_caller(
        triage=[{"id": "c1", "type_code": "feature", "markers": []}],
        todo=[{"id": "t1", "type_code": "feat", "markers": ["Triage: ready-for-human"]}],
    )
    assert P.has_triage_work(c1) is False

    c2, _ = fake_caller(
        triage=[{"id": "t2", "type_code": "bug", "markers": []}],
        todo=[],
    )
    assert P.has_triage_work(c2) is True

    c3, _ = fake_caller(
        triage=[],
        todo=[{"id": "t3", "type_code": "refactor", "markers": []}],
    )
    assert P.has_triage_work(c3) is True


def test_dev_checks_markers_and_depends_completion() -> None:
    dep1 = "11111111-1111-4111-8111-111111111111"
    dep2 = "22222222-2222-4222-8222-222222222222"

    c_blocked, _ = fake_caller(
        todo=[
            {"id": "a", "type_code": "feat", "markers": ["Bot: Dev", "Triage: ready-for-human"]},
            {"id": "b", "type_code": "feat", "markers": ["Bot: Dev", "Plan: proposed"]},
            {"id": "c", "type_code": "feat", "markers": ["Bot: Dev", f"Depends: {dep1}"]},
            {"id": "cont", "type_code": "module", "markers": ["Bot: Dev"]},
        ],
        by_id={dep1: {"id": dep1, "status_code": "todo"}},
    )
    assert P.has_dev_work(c_blocked) is False

    c_ready, _ = fake_caller(
        todo=[
            {"id": "c", "type_code": "feat", "markers": ["Bot: Dev", f"Depends: {dep1}, {dep2}"]},
        ],
        by_id={
            dep1: {"id": dep1, "status_code": "completed"},
            dep2: {"id": dep2, "status_code": "completed"},
        },
    )
    assert P.has_dev_work(c_ready) is True


def test_testing_skips_containers_and_bot_test_or_triage_markers() -> None:
    c_none, _ = fake_caller(
        testing=[
            {"id": "1", "type_code": "feat", "markers": ["Bot-test: cannot (2026-12-04)"]},
            {"id": "2", "type_code": "bug", "markers": ["Triage: ready-for-human"]},
            {"id": "3", "type_code": "workspace", "markers": []},
        ]
    )
    assert P.has_testing_work(c_none) is False

    c_one, _ = fake_caller(
        testing=[
            {"id": "1", "type_code": "feat", "markers": ["Bot-test: cannot (2026-12-04)"]},
            {"id": "2", "type_code": "feat", "markers": []},
        ]
    )
    assert P.has_testing_work(c_one) is True


def test_main_missing_config_returns_2(tmp_path: Path) -> None:
    assert P.main(["dev"], config_path=tmp_path / "missing.json") == 2
    assert P.main(["invalid"], config_path=tmp_path / "missing.json") == 2


def test_all_mode_detects_any_of_triage_dev_or_testing() -> None:
    dep1 = "11111111-1111-4111-8111-111111111111"
    assert "all" in P.MODES

    c_empty, _ = fake_caller(
        triage=[{"id": "c1", "type_code": "feature", "markers": []}],
        todo=[
            {"id": "t1", "type_code": "feat", "markers": ["Triage: ready-for-human"]},
            {"id": "t2", "type_code": "feat", "markers": ["Bot: Dev", f"Depends: {dep1}"]},
        ],
        testing=[
            {"id": "x1", "type_code": "feat", "markers": ["Bot-test: cannot (2026-12-04)"]},
            {"id": "x2", "type_code": "workspace", "markers": []},
        ],
        by_id={dep1: {"id": dep1, "status_code": "todo"}},
    )
    assert P.has_any_work(c_empty) is False

    c_triage, _ = fake_caller(
        triage=[{"id": "t0", "type_code": "bug", "markers": []}],
        todo=[],
        testing=[],
    )
    assert P.has_any_work(c_triage) is True

    c_dev, _ = fake_caller(
        triage=[],
        todo=[{"id": "d1", "type_code": "feat", "markers": ["Bot: Dev"]}],
        testing=[],
    )
    assert P.has_any_work(c_dev) is True

    c_testing, _ = fake_caller(
        triage=[],
        todo=[],
        testing=[{"id": "s1", "type_code": "feat", "markers": []}],
    )
    assert P.has_any_work(c_testing) is True


def test_main_writes_night_flag_only_for_evening_all_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(P, "load_mcp_server", lambda _cfg: ("https://example.invalid", {}))

    night_dir = tmp_path / "night"
    evening = dt.datetime(2026, 12, 14, 20, 0, tzinfo=dt.timezone(dt.timedelta(hours=7)))
    daytime = dt.datetime(2026, 12, 14, 14, 0, tzinfo=dt.timezone(dt.timedelta(hours=7)))

    c_ready, _ = fake_caller(todo=[{"id": "d1", "type_code": "feat", "markers": ["Bot: Dev"]}])
    monkeypatch.setattr(P, "make_caller", lambda _u, _h: c_ready)
    assert P.main(["all"], night_dir=night_dir, now=evening) == 0
    flag_ready = json.loads((night_dir / "vyductan.json").read_text(encoding="utf-8"))
    assert flag_ready["night"] == "2026-12-14"
    assert flag_ready["done"] is False
    assert flag_ready["reason"] == "precheck-ready"

    c_empty, _ = fake_caller()
    monkeypatch.setattr(P, "make_caller", lambda _u, _h: c_empty)
    assert P.main(["all"], night_dir=night_dir, now=evening) == 1
    flag_empty = json.loads((night_dir / "vyductan.json").read_text(encoding="utf-8"))
    assert flag_empty["night"] == "2026-12-14"
    assert flag_empty["done"] is True
    assert flag_empty["reason"] == "precheck-no-work"

    day_dir = tmp_path / "day-night"
    monkeypatch.setattr(P, "make_caller", lambda _u, _h: c_ready)
    assert P.main(["all"], night_dir=day_dir, now=daytime) == 0
    assert not day_dir.exists()

    dev_dir = tmp_path / "dev-night"
    assert P.main(["dev"], night_dir=dev_dir, now=evening) == 0
    assert not dev_dir.exists()
