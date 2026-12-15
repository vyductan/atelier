"""Unit tests for vdt-status.py (no network or live subprocesses)."""
from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).parent / "bin" / "vdt-status.py"
SPEC = importlib.util.spec_from_file_location("vdt_status", PATH)
assert SPEC and SPEC.loader
S = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(S)


def test_format_cos_schedules_and_chat() -> None:
    autos = [
        {
            "id": "5861eafd-b75f-4ed9-9e72-1d2e8aa7e21b",
            "name": "CoS xử lý việc vyductan 20:00",
            "enabled": True,
            "nextRunAt": 1797166800000,
            "bot": {"botId": S.COS_BOT_ID},
            "precheck": {"command": "/usr/bin/python3 .../vdt-precheck.py all"},
        },
        {
            "id": "other",
            "name": "Disabled",
            "enabled": False,
            "bot": {"botId": S.COS_BOT_ID},
        },
    ]
    lines = S.format_cos_schedules(autos)
    assert len(lines) == 1
    assert "5861eafd" in lines[0]
    assert "precheck=all" in lines[0]

    chat = S.format_cos_chat([{"id": "1c73fe2d-0000", "title": "Run 7", "lastActivityAt": 1797154250904, "lastSaid": "Done  " * 30}])
    assert "1c73fe2d" in chat
    assert chat.endswith("...")


def test_format_queues_and_gate_tail(tmp_path: Path) -> None:
    assert S.format_queues(tmp_path) == [
        "Queues: verdicts=['-'] test=['-'] countersign=['-']",
        "Recent done (3): ['-']",
    ]
    assert S.format_gate_tail(tmp_path) == ["Gate log: (missing)"]

    (tmp_path / "verdicts" / "test").mkdir(parents=True)
    (tmp_path / "verdicts" / "agent__11111111.json").write_text("{}")
    (tmp_path / "verdicts" / "test" / "agent__11111111.json").write_text("{}")
    (tmp_path / "gate" / "done").mkdir(parents=True)
    (tmp_path / "gate" / "gate.log").write_text("\n".join(f"line {i}" for i in range(8)) + "\n")

    q = S.format_queues(tmp_path)
    assert "agent__11111111.json" in q[0]
    tail = S.format_gate_tail(tmp_path, n=3)
    assert tail == ["Gate log tail:", "  line 5", "  line 6", "  line 7"]


def test_format_pr_rollups_and_stale_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prs = [
        {
            "number": 133,
            "headRefName": "agent/b74b12bf",
            "url": "https://github.com/vyductan/vyductan.dev/pull/133",
            "statusCheckRollup": [
                {"name": "lint", "conclusion": "SUCCESS"},
                {"name": "test-web", "status": "IN_PROGRESS", "conclusion": ""},
                {"context": "Vercel", "state": "SUCCESS"},
                {"name": "Vercel Preview Comments", "conclusion": "SUCCESS"},
            ],
        },
        {"number": 99, "headRefName": "feat/other", "url": "https://example.com", "statusCheckRollup": []},
    ]
    lines = S.format_pr_rollups(prs)
    assert len(lines) == 1
    assert "PR #133 (agent/b74b12bf)" in lines[0]
    assert "lint=success" in lines[0]
    assert "test-web=in_progress" in lines[0]
    assert "Vercel=success" in lines[0]
    assert "Vercel Preview Comments" not in lines[0]

    def fake_run(args: list[str], timeout: int = 10):
        cmd = " ".join(args)
        if "branch --show-current" in cmd:
            return 0, "agent/b74b12bf", ""
        if "status --porcelain" in cmd:
            return 0, "", ""
        if "rev-parse --verify" in cmd:
            return 0, "a9bf6a39f000", ""
        if "merge-base --is-ancestor" in cmd:
            return 1, "", ""
        return 1, "", ""

    monkeypatch.setattr(S, "run_cmd", fake_run)
    wt = S.format_worktree(tmp_path, id8="d12ad10a")
    assert "| clean" in wt
    assert "agent/d12ad10a=a9bf6a39f (STALE: behind origin/main)" in wt


def test_format_worktree_reports_dirty_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(args: list[str], timeout: int = 10):
        cmd = " ".join(args)
        if "branch --show-current" in cmd:
            return 0, "HEAD", ""
        if "status --porcelain" in cmd:
            return 0, "?? .pnpm-store/\n M foo.ts", ""
        return 1, "", ""

    monkeypatch.setattr(S, "run_cmd", fake_run)
    wt = S.format_worktree(tmp_path)
    assert wt == "Dev worktree: HEAD | DIRTY (2: ?? .pnpm-store/, M foo.ts)"


def test_format_bots_healthy_warning_and_missing(tmp_path: Path) -> None:
    configs = {
        "cos": {"name": "CoS", "agent": "claude"},
        "dev": {"name": "Dev", "agent": "antigravity"},
        "review": {"name": "Review", "agent": "claude"},
        "qa": {"name": "QA", "agent": "claude"},
        "retro": {"name": "Retro", "agent": "antigravity"},
        "ops": {"name": "Ops", "agent": "claude"},
    }
    import json

    for slug, payload in configs.items():
        d = tmp_path / slug
        d.mkdir()
        (d / "bot.json").write_text(json.dumps(payload))

    line = S.format_bots(tmp_path)
    assert "CoS(claude)" in line
    assert "Dev(antigravity)" in line
    assert "QA(claude)" in line
    assert "intake(missing)" in line
    assert "[WARN: Retro needs claude sandbox, got antigravity]" in line

    (tmp_path / "retro" / "bot.json").write_text('{"name": "Retro", "agent": "claude"}')
    (tmp_path / "intake").mkdir()
    (tmp_path / "intake" / "bot.json").write_text('{"name": "Intake", "agent": "antigravity"}')
    clean_line = S.format_bots(tmp_path)
    assert "[WARN:" not in clean_line
    assert "Retro(claude)" in clean_line
    assert "Intake(antigravity)" in clean_line


def test_format_night_flags(tmp_path: Path) -> None:
    import json

    tz = dt.timezone(dt.timedelta(hours=7))
    now_late = dt.datetime(2026, 12, 15, 1, 30, tzinfo=tz)
    assert (
        S.format_night_flags(tmp_path, now=now_late)
        == "Night flags (2026-12-14): vyductan=false(missing) bl3q=false(missing)"
    )

    (tmp_path / "vyductan.json").write_text(
        json.dumps({"night": "2026-12-14", "done": True, "reason": "cos-done"}),
        encoding="utf-8",
    )
    (tmp_path / "bl3q.json").write_text(
        json.dumps({"night": "2026-12-13", "done": True, "reason": "bl3q-quiet"}),
        encoding="utf-8",
    )
    assert (
        S.format_night_flags(tmp_path, now=now_late)
        == "Night flags (2026-12-14): vyductan=true(cos-done) bl3q=false(stale:2026-12-13)"
    )


def test_invalid_id8_returns_2() -> None:
    assert S.main(["not-hex-id"]) == 2
