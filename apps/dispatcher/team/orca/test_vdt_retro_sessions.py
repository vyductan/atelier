"""Unit tests for team/orca/bin/vdt-retro-sessions.py."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time

import pytest

PATH = Path(__file__).resolve().parent / "bin" / "vdt-retro-sessions.py"
SPEC = importlib.util.spec_from_file_location("vdt_retro_sessions", PATH)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = mod
SPEC.loader.exec_module(mod)


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def _make_roots(tmp_path: Path) -> tuple[Path, Path, Path]:
    claude_root = tmp_path / ".claude" / "projects"
    agy_root = tmp_path / "orca" / "agy-sessions"
    codex_root = tmp_path / ".codex" / "sessions"
    claude_root.mkdir(parents=True)
    agy_root.mkdir(parents=True)
    codex_root.mkdir(parents=True)
    return claude_root, agy_root, codex_root


def test_normalize_task_id8_and_invalid_cli_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert mod.normalize_task_id8("4d01eaca-25b4-4013-bc36-2793aa2ad628") == "4d01eaca"
    assert mod.normalize_task_id8(" 4D01EACA ") == "4d01eaca"
    assert mod.normalize_task_id8("not-a-task") is None

    c_root, a_root, x_root = _make_roots(tmp_path)
    rc = mod.main(
        ["--task", "bad_id"],
        claude_root=c_root,
        agy_root=a_root,
        codex_root=x_root,
    )
    assert rc == 2
    assert "invalid task id" in capsys.readouterr().err.lower()


def test_scrub_secrets_redacts_tokens() -> None:
    raw = (
        "Authorization: Bearer abcdef1234567890XYZ "
        "gh=ghp_1234567890abcdefghij1234 "
        "oa=sk-proj-1234567890abcdefghij "
        "sb=sbp_1234567890abcdefghij1234 "
        "aws=AKIAIOSFODNN7EXAMPLE "
        "bot=vdt-bot:dispatcher-bridge"
    )
    scrubbed = mod.scrub_secrets(raw)
    assert "abcdef1234567890XYZ" not in scrubbed
    assert "ghp_" not in scrubbed
    assert "sk-proj-" not in scrubbed
    assert "sbp_" not in scrubbed
    assert "AKIAIOSFODNN7EXAMPLE" not in scrubbed
    assert "vdt-bot:" not in scrubbed
    assert "Bearer [REDACTED]" in scrubbed


def test_agy_exact_lookup_errors_and_skips_retro_and_unrelated(tmp_path: Path) -> None:
    c_root, a_root, x_root = _make_roots(tmp_path)
    dev_uid = "7b54649d-3214-4703-8126-3fd1af17824e"
    dev_hash = hashlib.sha256(dev_uid.encode("utf-8")).hexdigest()[:32]

    dev_transcript = (
        a_root
        / dev_hash
        / "brain"
        / "ad0c9957-6cd3-4c5a-8d20-91cafda150c8"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    _write_jsonl(
        dev_transcript,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-15T02:50:10Z",
                "content": "<USER_REQUEST>\n──── From: ORCA_SESSION_ID:471939FC-00C8-4C12-9A34-2C4A915790B3 ────\nSubject: Task 4d01eaca\nNEW task\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-15T02:50:11Z",
                "model": "gemini-4-neon-high",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": '"/tmp/own-the-item/SKILL.md"'}},
                    {"name": "run_command", "args": {"CommandLine": '"pnpm test"'}},
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-15T02:50:12Z",
                "content": "Created At: 2026-12-15T09:50:12+07:00\nShowing lines 1-10 of 10\nSTOP: dirty tree",
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "created_at": "2026-12-15T02:52:35Z",
                "exit_code": 1,
                "content": "Command exited with code 1.\nCommand output:\nFAIL deals.test.ts",
            },
        ],
    )

    # Sibling brain under same folder from an older task -> must NOT match 4d01eaca
    older_brain = (
        a_root
        / dev_hash
        / "brain"
        / "old11111-1111-1111-1111-111111111111"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    _write_jsonl(
        older_brain,
        [{"step_index": 0, "type": "USER_INPUT", "content": "Unrelated old task deadbeef"}],
    )

    # Retro session mentioning 4d01eaca -> must be skipped
    retro_brain = (
        a_root
        / "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        / "brain"
        / "ret11111-1111-1111-1111-111111111111"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    _write_jsonl(
        retro_brain,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Subject: Task 4d01eaca\nRETRO RUN\ntask id: 4d01eaca",
            }
        ],
    )

    # Unrelated interactive chat that inspected 4d01eaca without Subject/handoff -> must be skipped
    chat_brain = (
        a_root
        / "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        / "brain"
        / "cht11111-1111-1111-1111-111111111111"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    _write_jsonl(
        chat_brain,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Let us check retro skill behavior on orca",
            },
            {
                "step_index": 1,
                "type": "GENERIC",
                "exit_code": 0,
                "content": "4d01eaca output",
            },
        ],
    )

    found = mod.discover_sessions(
        "4d01eaca",
        session_args=[f"dev={dev_uid}"],
        claude_root=c_root,
        agy_root=a_root,
        codex_root=x_root,
    )
    assert len(found) == 1
    assert found[0].path == dev_transcript
    assert found[0].role == "dev"

    parsed = mod.parse_agy_jsonl(found[0].path, role=found[0].role, session_id=found[0].session_id)
    assert parsed.model == "gemini-4-neon-high"
    # Step 2 (read_file dump containing "STOP:") must NOT be marked as an error; step 3 (exit 1) MUST.
    errors = [e for e in parsed.events if e.is_error]
    assert len(errors) == 1
    assert "FAIL deals.test.ts" in errors[0].detail


def test_claude_parsing_cos_auto_extraction_and_run_isolation(tmp_path: Path) -> None:
    c_root, a_root, x_root = _make_roots(tmp_path)
    cos_dir = c_root / "-Users-vyductan--orca-bots-cos"
    rev_dir = c_root / "-Users-vyductan--orca-bots-review"
    cos_uid = "471939fc-00c8-4c12-9a34-2c4a915790b3"
    dev_uid = "7b54649d-3214-4703-8126-3fd1af17824e"
    handoff_uid = "f42af1b5-0d5e-488d-9ae2-1975e090b80b"

    # CoS JSONL receives handoff + Dev AGY reply; also has reply footer mentioning cos_uid
    cos_file = cos_dir / "5988e509-2407-4a81-8cd7-9ef3b8498a69.jsonl"
    _write_jsonl(
        cos_file,
        [
            {"type": "custom-title", "customTitle": "Handoff 4d01eaca"},
            {
                "type": "user",
                "timestamp": "2026-12-15T02:49:25Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"──── From: ORCA_SESSION_ID:{handoff_uid.upper()} "
                                f"(orca_session_id:{handoff_uid}) (handoff) ────\n"
                                "Subject: Handoff Deals\nHANDOFF from interactive session\n"
                                "tasks:\n- 4d01eaca-25b4-4013-bc36-2793aa2ad628\n"
                                f"[Reply: orca orchestration reply --id msg_1 --from orca_session_id:{cos_uid} --body '...']"
                            ),
                        }
                    ],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-15T02:49:34Z",
                "message": {
                    "model": "claude-opus-5-5",
                    "content": [
                        {"type": "tool_use", "id": "tu_bad", "name": "Bash", "input": {"command": "ls ~"}}
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-12-15T02:49:35Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tu_bad",
                            "is_error": True,
                            "content": "PreToolUse:Bash hook error: Refused: CoS's shell runs only...",
                        }
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-12-15T02:59:20Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"──── From: ORCA_SESSION_ID:{dev_uid.upper()} "
                                f"(orca_session_id:{dev_uid}) (status) ────\n"
                                "Subject: Re: Task 4d01eaca\nready\nTest: vitest passed"
                            ),
                        }
                    ],
                },
            },
        ],
    )

    # Look-around CoS session should be ignored
    _write_jsonl(
        cos_dir / "lookaround.jsonl",
        [
            {"type": "custom-title", "customTitle": "Look around"},
            {"type": "user", "message": {"role": "user", "content": f"4d01eaca {cos_uid}"}},
        ],
    )

    # Older Review run (different cos session) vs current Review run (mentions cos_uid)
    rev_old = rev_dir / "old-review.jsonl"
    _write_jsonl(
        rev_old,
        [
            {"type": "user", "message": {"role": "user", "content": "From: ORCA_SESSION_ID:00000000-0000-0000-0000-000000000001\nSubject: Task 4d01eaca"}},
        ],
    )
    rev_new = rev_dir / "new-review.jsonl"
    _write_jsonl(
        rev_new,
        [
            {"type": "api-request-blob", "message": {"content": "should be ignored"}},
            {
                "type": "user",
                "timestamp": "2026-12-15T03:00:00Z",
                "message": {
                    "role": "user",
                    "content": f"From: ORCA_SESSION_ID:{cos_uid.upper()}\nSubject: Task 4d01eaca\nREVIEW",
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-15T03:00:05Z",
                "message": {
                    "model": "claude-opus-5-5",
                    "content": [
                        {"type": "tool_use", "id": "tu_rev", "name": "Bash", "input": {"command": "pnpm test"}}
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-12-15T03:00:10Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tu_rev",
                            "is_error": True,
                            "content": "Exit code 1\nFAIL deals.test.ts",
                        }
                    ],
                },
            },
        ],
    )

    # Dev AGY + Handoff AGY discovered ONLY via CoS auto-extraction (no --session passed!)
    dev_hash = hashlib.sha256(dev_uid.encode("utf-8")).hexdigest()[:32]
    dev_agy = a_root / dev_hash / "brain" / "dev-brain" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        dev_agy,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": f"From: ORCA_SESSION_ID:{cos_uid.upper()}\nSubject: Task 4d01eaca\nNEW task",
            }
        ],
    )

    handoff_hash = hashlib.sha256(handoff_uid.encode("utf-8")).hexdigest()[:32]
    handoff_agy = a_root / handoff_hash / "brain" / "handoff-brain" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        handoff_agy,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "Grill Deals offers -> 4d01eaca"},
        ],
    )

    found = mod.discover_sessions(
        "4d01eaca",
        cos_session=cos_uid,
        claude_root=c_root,
        agy_root=a_root,
        codex_root=x_root,
    )
    roles_and_paths = [(d.role, d.path) for d in found]
    assert roles_and_paths == [
        ("handoff", handoff_agy),
        ("cos", cos_file),
        ("dev", dev_agy),
        ("review", rev_new),
    ]

    cos_parsed = mod.parse_claude_jsonl(cos_file, role="cos")
    assert cos_parsed.title == "Handoff 4d01eaca"
    assert any(e.is_error and "Refused:" in e.detail for e in cos_parsed.events)

    rev_parsed = mod.parse_claude_jsonl(rev_new, role="review")
    assert all("should be ignored" not in e.detail for e in rev_parsed.events)
    assert any(e.is_error and "Bash(pnpm test)" in e.summary for e in rev_parsed.events)


def test_codex_jsonl_parsing_and_discovery(tmp_path: Path) -> None:
    c_root, a_root, x_root = _make_roots(tmp_path)
    codex_file = x_root / "2026" / "12" / "15" / "review-4d01eaca.jsonl"
    _write_jsonl(
        codex_file,
        [
            {"timestamp": "2026-12-15T03:00:00Z", "type": "session_meta", "payload": {"id": "cx-123", "cwd": "/tmp/repo"}},
            {"timestamp": "2026-12-15T03:00:01Z", "type": "turn_context", "payload": {"model": "gpt-5.3-codex"}},
            {
                "timestamp": "2026-12-15T03:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Subject: Task 4d01eaca\nREVIEW\nCheck diff"}],
                },
            },
            {
                "timestamp": "2026-12-15T03:00:03Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "exec_command",
                    "arguments": json.dumps({"cmd": "pnpm test"}),
                },
            },
            {
                "timestamp": "2026-12-15T03:00:05Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call_1",
                    "output": "Process exited with code 1\nAssertionError",
                },
            },
        ],
    )

    found = mod.discover_sessions("4d01eaca", claude_root=c_root, agy_root=a_root, codex_root=x_root)
    assert len(found) == 1
    assert found[0].runtime == "codex"
    assert found[0].role == "review"

    parsed = mod.parse_codex_jsonl(codex_file, role="review")
    assert parsed.model == "gpt-5.3-codex"
    assert parsed.session_id == "cx-123"
    assert any(e.kind == "TOOL" and "exec_command" in e.summary for e in parsed.events)
    assert any(e.is_error and "AssertionError" in e.detail for e in parsed.events)


def test_long_transcript_windowing_around_task_and_inspect_guard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    c_root, a_root, x_root = _make_roots(tmp_path)
    handoff_file = c_root / "-Users-vyductan-Developer-vyductan" / "huge-handoff.jsonl"
    records = []
    for i in range(210):
        records.append({
            "type": "assistant",
            "timestamp": f"2026-12-15T01:{i // 60:02d}:{i % 60:02d}Z",
            "message": {
                "model": "claude-opus-5-5",
                "content": [
                    {
                        "type": "tool_use",
                        "id": f"tu_{i}",
                        "name": "Read",
                        "input": {"file_path": f"/tmp/file_{i}.ts"},
                    }
                ],
            },
        })
    # Task handoff only appears near the end (step 210)
    records.append({
        "type": "assistant",
        "timestamp": "2026-12-15T02:49:00Z",
        "message": {
            "model": "claude-opus-5-5",
            "content": [
                {
                    "type": "tool_use",
                    "id": "tu_send",
                    "name": "Bash",
                    "input": {"command": "orca orchestration send --to bot:CoS --body 4d01eaca"},
                }
            ],
        },
    })
    _write_jsonl(handoff_file, records)

    parsed = mod.parse_claude_jsonl(handoff_file, role="handoff")
    summary = mod.format_session_summary(parsed, "4d01eaca", max_steps=40)
    assert "windowed to steps" in summary
    assert "orca orchestration send" in summary
    assert "file_0.ts" not in summary

    # Valid --inspect range works
    rc_ok = mod.main(
        ["--inspect", str(handoff_file), "--steps", "209:211", "--max-chars", "200"],
        claude_root=c_root,
        agy_root=a_root,
        codex_root=x_root,
    )
    assert rc_ok == 0
    out = capsys.readouterr().out
    assert "file_209.ts" in out
    assert "4d01eaca" in out

    # Disallowed path outside session roots must fail with exit 2
    secret_file = tmp_path / "orca-runtime.json"
    secret_file.write_text('{"authToken": "secret"}')
    rc_bad = mod.main(
        ["--inspect", str(secret_file)],
        claude_root=c_root,
        agy_root=a_root,
        codex_root=x_root,
    )
    assert rc_bad == 2
    assert "outside allowed" in capsys.readouterr().err.lower()

    # Keep mtime ordering check happy even on coarse filesystems
    assert time.time() > 0
