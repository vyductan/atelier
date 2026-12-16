"""Unit tests for team/orca/bin/vdt_bot_item.py and vdt-bot-item.sh."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SH_PATH = Path(__file__).resolve().parent / "bin" / "vdt-bot-item.sh"
PY_PATH = Path(__file__).resolve().parent / "bin" / "vdt_bot_item.py"
SPEC = importlib.util.spec_from_file_location("vdt_bot_item", PY_PATH)
assert SPEC and SPEC.loader
vbi = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = vbi
SPEC.loader.exec_module(vbi)


def _capture_call(payload: dict) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Run run_payload with a fake subprocess runner, saving temp `-file` contents."""
    recorded: dict[str, object] = {}
    file_contents: dict[str, str] = {}

    def fake_runner(argv: list[str], *, env: dict[str, str], check: bool) -> SimpleNamespace:
        assert check is False
        recorded["argv"] = argv
        recorded["env"] = env
        for idx, tok in enumerate(argv):
            if tok.endswith("-file") and idx + 1 < len(argv):
                p = Path(argv[idx + 1])
                mode = stat.S_IMODE(p.stat().st_mode)
                assert mode == 0o600
                file_contents[tok] = p.read_text(encoding="utf-8")
                recorded.setdefault("tmp_dir", p.parent)
        return SimpleNamespace(returncode=0)

    rc = vbi.run_payload(
        json.dumps(payload),
        runner=fake_runner,
        orca_bin="/usr/local/bin/orca",
    )
    assert rc == 0
    if "tmp_dir" in recorded:
        assert not Path(recorded["tmp_dir"]).exists()  # type: ignore[arg-type]
    return recorded["argv"], recorded["env"], file_contents  # type: ignore[return-value]


def test_list_action_and_clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORCA_PAIRING_CODE", "orca://secret")
    monkeypatch.setenv("ORCA_REMOTE_PAIRING", "1")
    monkeypatch.setenv("ORCA_ENVIRONMENT", "devbox")
    monkeypatch.setenv("ORCA_AGENT_SESSION_ID", "11111111-2222-4333-8444-555555555555")

    argv, env, _ = _capture_call(
        {
            "action": "list",
            "status": ["needs-you", "in-progress"],
            "all": True,
            "here": True,
            "link": "https://www.vyductan.dev/projects/vyductan?task=4d01eaca-25b4-4013-bc36-2793aa2ad628",
            "limit": 25,
            "json": True,
        }
    )
    assert argv == [
        "/usr/local/bin/orca",
        "bot",
        "item",
        "list",
        "--status",
        "needs-you,in-progress",
        "--all",
        "--here",
        "--link",
        "https://www.vyductan.dev/projects/vyductan?task=4d01eaca-25b4-4013-bc36-2793aa2ad628",
        "--limit",
        "25",
        "--json",
    ]
    assert "ORCA_PAIRING_CODE" not in env
    assert "ORCA_REMOTE_PAIRING" not in env
    assert "ORCA_ENVIRONMENT" not in env
    assert env["ORCA_AGENT_SESSION_ID"] == "11111111-2222-4333-8444-555555555555"


def test_show_add_set_comment_link_done_cancel_actions() -> None:
    argv_show, _, _ = _capture_call({"action": "show", "id": 12, "after": "e41", "json": True})
    assert argv_show == ["/usr/local/bin/orca", "bot", "item", "show", "12", "--after", "e41", "--json"]

    md_desc = "---\n- Bullet starting with hyphen\n`backticks` & \"quotes\" Tiếng Việt"
    argv_add, _, files_add = _capture_call(
        {
            "action": "add",
            "title": "Duyệt plan tách task Deals",
            "description": md_desc,
            "done_means": "Owner approves or rejects the split plan",
            "status": "in-progress",
            "links": [
                "https://www.vyductan.dev/projects/vyductan?task=4d01eaca-25b4-4013-bc36-2793aa2ad628",
                "pr:vyductan/vyductan.dev#137",
            ],
            "json": True,
        }
    )
    assert argv_add[:5] == ["/usr/local/bin/orca", "bot", "item", "add", "--title"]
    assert "Duyệt plan tách task Deals" in argv_add
    assert "--description-file" in argv_add
    assert "--done-means-file" in argv_add
    assert files_add["--description-file"] == md_desc
    assert files_add["--done-means-file"] == "Owner approves or rejects the split plan"
    assert "--status" in argv_add and "in-progress" in argv_add
    assert argv_add.count("--link") == 2

    argv_set, _, files_set = _capture_call(
        {
            "action": "set",
            "id": "item_abc1",
            "expected_version": 3,
            "title": "Updated title",
            "description": "",
            "done_means": "Decision captured",
            "status": "needs-you",
            "comment": "DEPLOY LỖI trên PR #137 — cần bạn chọn hướng xử lý.",
            "questions": [
                {
                    "ask": "Chọn hướng xử lý cho PR #137?",
                    "options": ["Revert commit | giữ bản cũ", "Tạo hotfix mới"],
                    "recommended": 1,
                },
                {
                    "ask": "Áp dụng thêm check nào?",
                    "options": ["CI", "Precheck"],
                    "multi": True,
                },
            ],
            "note": "Waiting on owner",
            "reason": "Build failed",
            "force": True,
            "json": True,
        }
    )
    assert argv_set[:5] == ["/usr/local/bin/orca", "bot", "item", "set", "item_abc1"]
    for tok in (
        "--expected-version",
        "3",
        "--title",
        "Updated title",
        "--description-file",
        "--done-means-file",
        "--status",
        "needs-you",
        "--comment-file",
        "--ask",
        "--option",
        "--recommended",
        "--multi",
        "--note-file",
        "--reason-file",
        "--force",
        "--json",
    ):
        assert tok in argv_set
    assert files_set["--description-file"] == ""
    assert "DEPLOY LỖI" in files_set["--comment-file"]

    argv_comment, _, files_comment = _capture_call(
        {"action": "comment", "id": 7, "text": "- Owner note", "json": True}
    )
    assert argv_comment[:5] == ["/usr/local/bin/orca", "bot", "item", "comment", "7"]
    assert files_comment["--text-file"] == "- Owner note"

    argv_link, _, _ = _capture_call(
        {"action": "link", "id": 7, "links": ["pr:vyductan/vyductan.dev#140"], "json": False}
    )
    assert argv_link == [
        "/usr/local/bin/orca",
        "bot",
        "item",
        "link",
        "7",
        "pr:vyductan/vyductan.dev#140",
    ]

    argv_done, _, files_done = _capture_call(
        {"action": "done", "id": 7, "note": "Completed", "reason": "Manual close", "force": True, "json": True}
    )
    assert argv_done[:5] == ["/usr/local/bin/orca", "bot", "item", "done", "7"]
    assert files_done["--note-file"] == "Completed"
    assert files_done["--reason-file"] == "Manual close"
    assert "--force" in argv_done

    argv_cancel, _, files_cancel = _capture_call(
        {"action": "cancel", "id": 7, "reason": "Dropped by owner", "force": True}
    )
    assert argv_cancel[:5] == ["/usr/local/bin/orca", "bot", "item", "cancel", "7"]
    assert files_cancel["--reason-file"] == "Dropped by owner"
    assert "--force" in argv_cancel


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "reassign", "id": 1, "to": "bot:Dev"},
        {"action": "delete", "id": 1},
        {"action": "add", "title": "x", "for": "bot:Dev"},
        {"action": "add", "title": "x", "chat": "chat_1"},
        {"action": "list", "bot": "Dev"},
        {"action": "list", "everyone": True},
        {"action": "list", "environment": "devbox"},
        {"action": "list", "pairing_code": "orca://x"},
        {"action": "comment", "id": 1, "text": "hi", "file": "/etc/passwd"},
        {"action": "add", "title": "x", "links": ["/Users/vyductan/.ssh/id_rsa"]},
        {"action": "add", "title": "x", "links": ["file:///etc/passwd"]},
        {"action": "add", "title": "x", "links": ["http://vyductan.dev"]},
        {"action": "add", "title": "x", "links": ["dispatch:abc123"]},
        {"action": "link", "id": 1, "links": []},
        {"action": "link", "id": 1, "links": ["https://example.com\n--flag"]},
        {"action": "add", "title": "--help"},
        {"action": "add", "title": "Line 1\nLine 2"},
        {"action": "add", "title": "   "},
        {"action": "add", "title": "x", "status": "needs-you"},
        {"action": "set", "id": 1, "status": "bogus"},
        {"action": "list", "status": []},
        {"action": "list", "status": "bogus"},
        {"action": "show", "id": "--help"},
        {"action": "show", "id": "../secret"},
        {"action": "show", "id": True},
        {"action": "show", "id": 0},
        {"action": "show", "id": "12\n"},
        {"action": "list", "limit": True},
        {"action": "list", "limit": 0},
        {"action": "list", "limit": 101},
        {"action": "set", "id": 1, "expected_version": True, "title": "ok"},
        {"action": "set", "id": 1},
        {"action": "set", "id": 1, "questions": []},
        {"action": "set", "id": 1, "questions": [{"ask": "--evil"}]},
        {"action": "set", "id": 1, "questions": [{"ask": "Q?", "options": ["-flag", "ok"]}]},
        {"action": "set", "id": 1, "questions": [{"ask": "Q?", "recommended": 1}]},
        {"action": "set", "id": 1, "questions": [{"ask": "Q?", "options": ["A"], "recommended": 2}]},
        {"action": "set", "id": 1, "questions": [{"ask": "Q?", "options": ["A"], "recommended": True}]},
        {"action": "set", "id": 1, "questions": [{"ask": "Q?", "multi": True}]},
        {"action": "cancel", "id": 1, "reason": "   "},
    ],
)
def test_rejected_payloads(payload: dict) -> None:
    with tempfile_dir() as tmp:
        with pytest.raises(ValueError):
            vbi.build_command(payload, tmp)


def test_invalid_json_non_dict_and_oversized_payload() -> None:
    for bad in ("{not json", "[1, 2]", json.dumps({"action": "list", "pad": "a" * vbi.MAX_PAYLOAD_BYTES})):
        with pytest.raises(ValueError):
            vbi.run_payload(bad, orca_bin="/usr/local/bin/orca")


def test_shell_wrapper_rejects_positional_args_and_invalid_json() -> None:
    bad_args = subprocess.run(
        ["/bin/zsh", "-f", str(SH_PATH), "--bot", "Dev"],
        input='{"action": "list"}',
        capture_output=True,
        text=True,
    )
    assert bad_args.returncode == 2
    assert "no positional args" in bad_args.stderr

    bad_json = subprocess.run(
        ["/bin/zsh", "-f", str(SH_PATH)],
        input='{"action": "reassign", "id": 1}',
        capture_output=True,
        text=True,
    )
    assert bad_json.returncode == 2
    assert "unsupported action" in bad_json.stderr


class tempfile_dir:
    def __init__(self) -> None:
        self._dir: Path | None = None

    def __enter__(self) -> Path:
        import tempfile

        self._td = tempfile.TemporaryDirectory()
        self._dir = Path(self._td.__enter__())
        return self._dir

    def __exit__(self, *args: object) -> None:
        self._td.__exit__(*args)


def test_clean_env_handles_empty_mapping() -> None:
    env = vbi.clean_env({"PATH": "/usr/bin", "ORCA_ENVIRONMENT": "remote", "ORCA_PAIRING_CODE": "p"})
    assert env == {"PATH": "/usr/bin"}
    assert os.access(SH_PATH, os.X_OK)
