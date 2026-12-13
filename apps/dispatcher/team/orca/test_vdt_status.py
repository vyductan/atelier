"""Unit tests for vdt-status.py (no network or live subprocesses)."""
from __future__ import annotations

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
        if "rev-parse --verify" in cmd:
            return 0, "a9bf6a39f000", ""
        if "merge-base --is-ancestor" in cmd:
            return 1, "", ""
        return 1, "", ""

    monkeypatch.setattr(S, "run_cmd", fake_run)
    wt = S.format_worktree(tmp_path, id8="d12ad10a")
    assert "agent/d12ad10a=a9bf6a39f (STALE: behind origin/main)" in wt


def test_invalid_id8_returns_2() -> None:
    assert S.main(["not-hex-id"]) == 2
