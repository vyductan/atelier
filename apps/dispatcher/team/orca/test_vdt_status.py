"""Unit tests for vdt-status.py (no network or live subprocesses)."""
from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path
import sys

import pytest

PATH = Path(__file__).parent / "bin" / "vdt-status.py"
SPEC = importlib.util.spec_from_file_location("vdt_status", PATH)
assert SPEC and SPEC.loader
S = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = S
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
    assert "1c73fe2d-0000" in chat
    assert chat.endswith("...")


def test_format_queues_and_gate_tail(tmp_path: Path) -> None:
    assert S.format_queues(tmp_path) == [
        f"Queues ({tmp_path}): verdicts=['-'] test=['-'] countersign=['-']",
        "Recent done (3): ['-']",
    ]
    assert S._display_path(Path.home() / ".vyductan-team") == "~/.vyductan-team"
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


def test_format_parallel_worktrees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt_root = tmp_path / "vyductan-wt"
    assert S.format_parallel_worktrees(wt_root) == ["Task worktrees: none"]

    wt_root.mkdir()
    (wt_root / "wt-1111aaaa").mkdir()
    (wt_root / "wt-2222bbbb").mkdir()

    def fake_run(args: list[str], timeout: int = 10):
        cmd = " ".join(args)
        if "wt-1111aaaa" in cmd and "branch --show-current" in cmd:
            return 0, "agent/1111aaaa", ""
        if "wt-2222bbbb" in cmd and "branch --show-current" in cmd:
            return 0, "agent/2222bbbb", ""
        if "wt-1111aaaa" in cmd and "status --porcelain" in cmd:
            return 0, "", ""
        if "wt-2222bbbb" in cmd and "status --porcelain" in cmd:
            return 0, " M foo.ts", ""
        return 1, "", ""

    monkeypatch.setattr(S, "run_cmd", fake_run)
    all_lines = S.format_parallel_worktrees(wt_root)
    assert all_lines == [
        "Task worktree wt-1111aaaa: agent/1111aaaa | clean",
        "Task worktree wt-2222bbbb: agent/2222bbbb | DIRTY (1)",
    ]
    assert S.format_parallel_worktrees(wt_root, id8="1111aaaa") == [
        "Task worktree wt-1111aaaa: agent/1111aaaa | clean",
    ]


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


def test_parse_runtime_procs_ignores_pytest_and_matches_real_scripts() -> None:
    sample = "\n".join(
        [
            "11248 uv run --with pytest pytest -q team/bin/test_vdt_gate.py team/orca/test_vdt_status.py",
            "11256 /Users/vyductan/.local/bin/pytest team/bin/test_e2e_stack.py",
            "99900 python3 /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/orca/bin/vdt-status.py",
            "101 /usr/bin/python3 /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt_gate.py",
            "202 /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/e2e-stack.sh branch",
            "303 /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-qa-browser.sh snapshot -i",
        ]
    )
    assert S.parse_runtime_procs(sample) == ["101:vdt_gate.py", "202:e2e-stack.sh", "303:vdt-qa-browser.sh"]


def test_read_latest_cos_report_picks_newest_non_empty_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    import os

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert S.read_latest_cos_report(empty_dir) == "Latest CoS report: none"

    old_file = tmp_path / "old.jsonl"
    old_file.write_text(
        json.dumps(
            {
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Old report"}],
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    older_time = 1_700_000_000.0
    os.utime(old_file, (older_time, older_time))

    report_file = tmp_path / "report.jsonl"
    report_file.write_text(
        "\n".join(
            [
                "not-json",
                json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "Intermediate"}]}}),
                json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "Final CoS report"}]}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    mid_time = 1_700_000_100.0
    os.utime(report_file, (mid_time, mid_time))

    tools_only_file = tmp_path / "tools-only.jsonl"
    tools_only_file.write_text(
        json.dumps({"message": {"role": "assistant", "content": [{"type": "tool_use", "id": "1"}]}}) + "\n",
        encoding="utf-8",
    )
    newest_time = 1_700_000_200.0
    os.utime(tools_only_file, (newest_time, newest_time))

    look_around_file = tmp_path / "look-around.jsonl"
    look_around_file.write_text(
        "\n".join(
            [
                json.dumps({"type": "custom-title", "customTitle": "Look around"}),
                json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "I couldn't do the look-around"}]}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    look_around_time = 1_700_000_300.0
    os.utime(look_around_file, (look_around_time, look_around_time))

    out = S.read_latest_cos_report(tmp_path)
    assert out == "=== report.jsonl ===\nFinal CoS report"

    monkeypatch.setattr(S, "COS_LOGS_DIR", tmp_path)
    assert S.main(["--last-report"]) == 0
    assert "Final CoS report" in capsys.readouterr().out


def test_invalid_id8_returns_2() -> None:
    assert S.main(["not-hex-id"]) == 2


def test_format_pending_handoffs() -> None:
    assert S.format_pending_handoffs([], [], {}) == []

    wt_stats = {
        "0b1a589b": {"name": "wt-0b1a589b", "branch": "agent/0b1a589b", "dirty": "clean", "commits": 2},
        "b85d09e1": {"name": "wt-b85d09e1", "branch": "agent/b85d09e1", "dirty": "DIRTY (1)", "commits": 1},
    }
    dev_chats = [
        {"id": "92245b75-10e5-4a71-b0d0-1a0d0e18570f", "lastActivityAt": 1797388923897},
    ]
    messages = [
        {
            "id": "msg_ping1",
            "type": "handoff",
            "to": "orca_session_id:92245b75-10e5-4a71-b0d0-1a0d0e18570f",
            "subject": "Resume Task b85d09e1",
        },
        {
            "id": "msg_status1",
            "type": "status",
            "subject": "Re: Task 0b1a589b",
            "payload": {"requestId": "msg_done1"},
        },
        {
            "id": "msg_pending1",
            "type": "handoff",
            "to": "orca_session_id:92245b75-10e5-4a71-b0d0-1a0d0e18570f",
            "subject": "Task b85d09e1",
        },
        {
            "id": "msg_done1",
            "type": "handoff",
            "to": "orca_session_id:db956602-257a-4e29-a191-7f26dfca0397",
            "subject": "Task 0b1a589b",
        },
    ]

    lines = S.format_pending_handoffs(messages, dev_chats, wt_stats)
    expected_last = S.fmt_ts(1797388923897)
    assert lines == [
        f"Pending handoff b85d09e1: bot:Dev chat:92245b75-10e5-4a71-b0d0-1a0d0e18570f orig=msg_pending1 last={expected_last} (1c, DIRTY (1))"
    ]
    assert S.format_pending_handoffs([messages[1], messages[3]], dev_chats, {"0b1a589b": wt_stats["0b1a589b"]}) == [
        "Pending handoffs: none"
    ]


def test_parallel_worktrees_show_non_default_repo_tag(tmp_path: Path) -> None:
    import json
    import subprocess

    apps = tmp_path / "apps"
    dc = apps / "design-canvas"
    dc.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(dc)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(dc), "config", k, v], check=True)
    (dc / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(dc), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(dc), "commit", "-qm", "init"], check=True)

    wt_root = tmp_path / "wt"
    wt = wt_root / "wt-1234abcd"
    wt_root.mkdir()
    subprocess.run(["git", "-C", str(dc), "worktree", "add", "-q", "-b", "agent/1234abcd", str(wt), "main"], check=True)

    cfg_path = tmp_path / "repos.json"
    cfg_path.write_text(
        json.dumps(
            {
                "default": "vyductan.dev",
                "repos": {
                    "vyductan.dev": {
                        "path": str(apps / "vyductan.dev"),
                        "default_branch": "main",
                        "base_ref": "origin/main",
                        "has_remote": True,
                        "gh_repo": "vyductan/vyductan.dev",
                        "ship_mode": "github-pr-vercel",
                        "qa_mode": "vyductan-e2e",
                        "allow_prefix": ["apps/web/src/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": ["lint"],
                        "check_steps": [],
                    },
                    "design-canvas": {
                        "path": str(dc),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["crates/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": "web",
                        "has_cargo": True,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [["./scripts/check.sh"]],
                    },
                },
            }
        )
    )
    repos = S._REPOS.load_repos(cfg_path, home=tmp_path)
    stats = S.collect_parallel_wt_stats(wt_root, repos=repos)
    assert stats["1234abcd"]["repo"] == "design-canvas"
    lines = S._format_parallel_lines(stats)
    assert lines == ["Task worktree wt-1234abcd: agent/1234abcd [design-canvas] | clean"]
