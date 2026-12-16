"""Unit tests for team/bin/vdt_qa_browser.py."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import types

import pytest

PATH = Path(__file__).resolve().parent / "vdt_qa_browser.py"
SPEC = importlib.util.spec_from_file_location("vdt_qa_browser", PATH)
assert SPEC and SPEC.loader
vqb = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = vqb
SPEC.loader.exec_module(vqb)


def test_normalize_local_url_accepts_relative_and_local_3100() -> None:
    assert vqb.normalize_local_url("/todo") == "http://localhost:3100/todo"
    assert (
        vqb.normalize_local_url("/projects/vyductan?task=123#top")
        == "http://localhost:3100/projects/vyductan?task=123#top"
    )
    assert (
        vqb.normalize_local_url("http://127.0.0.1:3100/tools/deals?page=2")
        == "http://localhost:3100/tools/deals?page=2"
    )
    assert (
        vqb.normalize_local_url("http://localhost:3100")
        == "http://localhost:3100/"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "//evil.example/foo",
        "https://example.com/todo",
        "http://localhost:3000/todo",
        "http://127.0.0.1:8080/",
        "http://user:pass@localhost:3100/todo",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "/todo\nfoo",
        "/todo with space",
    ],
)
def test_normalize_local_url_rejects_unsafe_targets(bad_url: str) -> None:
    with pytest.raises(ValueError):
        vqb.normalize_local_url(bad_url)


def test_allowed_subcommands_build_clean_args(tmp_path: Path) -> None:
    shots = tmp_path / ".results" / "screenshots"

    assert vqb.build_agent_browser_args(["open", "/todo"], screenshot_dir=shots) == [
        "open",
        "--",
        "http://localhost:3100/todo",
    ]
    assert vqb.build_agent_browser_args(["goto", "http://127.0.0.1:3100/notes"], screenshot_dir=shots) == [
        "open",
        "--",
        "http://localhost:3100/notes",
    ]
    assert vqb.build_agent_browser_args(
        ["snapshot", "-i", "--delta", "-s", "#main", "-d", "4"], screenshot_dir=shots
    ) == ["snapshot", "-i", "--delta", "-s", "#main", "-d", "4"]
    assert vqb.build_agent_browser_args(["read", "--outline", "--filter", "Tasks"], screenshot_dir=shots) == [
        "read",
        "--outline",
        "--filter",
        "Tasks",
    ]
    assert vqb.build_agent_browser_args(["click", "--button", "right", "@e3"], screenshot_dir=shots) == [
        "click",
        "--button",
        "right",
        "--",
        "@e3",
    ]
    assert vqb.build_agent_browser_args(["fill", "@e2", "--weird-text"], screenshot_dir=shots) == [
        "fill",
        "@e2",
        "--",
        "--weird-text",
    ]
    assert vqb.build_agent_browser_args(["type", "@e2", "hello"], screenshot_dir=shots) == [
        "type",
        "@e2",
        "--",
        "hello",
    ]
    assert vqb.build_agent_browser_args(["press", "Control+a"], screenshot_dir=shots) == [
        "press",
        "Control+a",
    ]
    assert vqb.build_agent_browser_args(["keyboard", "inserttext", "Xin chào"], screenshot_dir=shots) == [
        "keyboard",
        "inserttext",
        "--",
        "Xin chào",
    ]
    assert vqb.build_agent_browser_args(["keyboard", "type", "- item"], screenshot_dir=shots) == [
        "keyboard",
        "type",
        "--",
        "- item",
    ]
    assert vqb.build_agent_browser_args(
        ["select", "@e5", "Option A", "Option B", "--by", "label"], screenshot_dir=shots
    ) == ["select", "@e5", "--by", "label", "--", "Option A", "Option B"]
    assert vqb.build_agent_browser_args(["wait", "--text", "Đã lưu"], screenshot_dir=shots) == [
        "wait",
        "--text",
        "Đã lưu",
    ]
    assert vqb.build_agent_browser_args(["wait", "1500"], screenshot_dir=shots) == ["wait", "1500"]
    assert vqb.build_agent_browser_args(["get", "attr", "@e1", "href"], screenshot_dir=shots) == [
        "get",
        "attr",
        "@e1",
        "href",
    ]
    assert vqb.build_agent_browser_args(["get", "text", "@e1"], screenshot_dir=shots) == [
        "get",
        "text",
        "@e1",
    ]
    assert vqb.build_agent_browser_args(["is", "visible", "@e1"], screenshot_dir=shots) == [
        "is",
        "visible",
        "@e1",
    ]
    assert vqb.build_agent_browser_args(
        ["network", "requests", "--filter", "/api/trpc", "--json"], screenshot_dir=shots
    ) == ["network", "requests", "--filter", "/api/trpc", "--json"]
    assert vqb.build_agent_browser_args(["network", "request", "req-1.2:3"], screenshot_dir=shots) == [
        "network",
        "request",
        "req-1.2:3",
    ]
    assert vqb.build_agent_browser_args(
        ["find", "role", "button", "click", "--name", "Lưu", "--exact"], screenshot_dir=shots
    ) == ["find", "role", "button", "click", "--name", "Lưu", "--exact"]
    assert vqb.build_agent_browser_args(["set", "viewport", "390", "844", "2"], screenshot_dir=shots) == [
        "set",
        "viewport",
        "390",
        "844",
        "2",
    ]
    assert vqb.build_agent_browser_args(["tab", "new", "/finance"], screenshot_dir=shots) == [
        "tab",
        "new",
        "http://localhost:3100/finance",
    ]
    assert vqb.build_agent_browser_args(["tab", "t1"], screenshot_dir=shots) == ["tab", "t1"]


def test_screenshot_confinement_pure_validation_symlink_and_hardlink_guards(tmp_path: Path) -> None:
    results = tmp_path / ".results"
    shots = results / "screenshots"
    args = vqb.build_agent_browser_args(
        ["screenshot", "--annotate", "abcd1234/01-before.png"], screenshot_dir=shots
    )
    expected = (tmp_path.resolve() / ".results" / "screenshots" / "abcd1234" / "01-before.png")
    assert args == ["screenshot", "--annotate", "--", str(expected)]
    assert not (shots / "abcd1234").exists()
    assert not results.exists()

    resolved_created = vqb.resolve_screenshot_path(
        "abcd1234/01-before.png", screenshot_dir=shots, create_dirs=True
    )
    assert resolved_created == expected
    assert (shots / "abcd1234").is_dir()

    default_args = vqb.build_agent_browser_args(["screenshot"], screenshot_dir=shots)
    assert default_args[:2] == ["screenshot", "--"]
    assert default_args[2].startswith(str(shots.resolve()) + "/shot-")
    assert default_args[2].endswith(".png")

    for bad_rel in ("../escape.png", "/tmp/evil.png", "a/b/c.png", "bad.jpg", ".hidden.png"):
        with pytest.raises(ValueError):
            vqb.build_agent_browser_args(["screenshot", bad_rel], screenshot_dir=shots)

    # Hard-linked existing target inside screenshots dir must be rejected.
    outside = tmp_path / "outside-target.png"
    outside.write_bytes(b"png")
    hard_target = shots / "hard.png"
    os.link(outside, hard_target)
    with pytest.raises(ValueError, match="hard-linked"):
        vqb.resolve_screenshot_path("hard.png", screenshot_dir=shots)

    # Symlink parent or subdir must be rejected even without creating directories.
    sym_dir = tmp_path / "sym"
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    sym_dir.symlink_to(outside_dir)
    sym_shots = sym_dir / "screenshots"
    with pytest.raises(ValueError, match="symlink"):
        vqb.resolve_screenshot_path("a.png", screenshot_dir=sym_shots)


@pytest.mark.parametrize(
    "bad_argv",
    [
        [],
        ["close"],
        ["connect", "9222"],
        ["eval", "1+1"],
        ["state", "save", "x.json"],
        ["cookies", "get"],
        ["storage", "local"],
        ["network", "route", "*"],
        ["network", "request", "--auto-connect"],
        ["get", "cdp-url"],
        ["read", "https://example.com"],
        ["upload", "@e1", "/etc/passwd"],
        ["download", "@e1", "/tmp/out"],
        ["open", "/todo", "--cdp", "9222"],
        ["snapshot", "--session", "other"],
        ["snapshot", "--allowed-domains=evil.com"],
        ["click", "--headed", "@e1"],
        ["click", "--new-tab", "--button", "right", "@e1"],
        ["click", "-e1"],
        ["press", "--headed"],
        ["tab", "--auto-connect"],
        ["tab", "--headed"],
        ["tab", "close", "--all"],
        ["tab", "new", "https://example.com"],
        ["set", "viewport", "99999", "800"],
        ["wait", "999999"],
        ["wait", "--text", "--allow-file-access"],
        ["wait", "--url", "--relaunch"],
        ["wait", "--fn", "--headed"],
        ["find", "role", "button", "dblclick"],
        ["find", "text", "--auto-connect", "click"],
        ["find", "role", "button", "fill", "--headed"],
    ],
)
def test_disallowed_commands_and_global_flags_rejected(
    bad_argv: list[str], tmp_path: Path
) -> None:
    with pytest.raises(ValueError):
        vqb.build_agent_browser_args(bad_argv, screenshot_dir=tmp_path)


def test_main_pins_cwd_uses_sanitized_env_creates_shot_dir_and_catches_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "agent-browser"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    ab_home = tmp_path / "e2e-stack" / "ab-home"
    (ab_home / "tmp").mkdir(parents=True)
    shots = tmp_path / ".results" / "screenshots"

    captured: dict[str, object] = {}

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        captured["env"] = env
        return types.SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(vqb.subprocess, "run", fake_run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-should-not-leak")
    monkeypatch.setenv("ORCA_PAIRING_CODE", "pair-should-not-leak")

    rc = vqb.main(
        ["screenshot", "abcd1234/01.png"],
        bin_path=fake_bin,
        ab_home=ab_home,
        screenshot_dir=shots,
    )
    assert rc == 0
    assert (shots / "abcd1234").is_dir()
    assert captured["cwd"] == str(ab_home)
    assert captured["cmd"] == [
        str(fake_bin),
        "--namespace",
        "vdt-qa",
        "--session",
        "qa",
        "--cdp",
        "3112",
        "screenshot",
        "--",
        str((shots / "abcd1234").resolve() / "01.png"),
    ]
    env = captured["env"]
    assert isinstance(env, dict)
    assert "ANTHROPIC_API_KEY" not in env
    assert "ORCA_PAIRING_CODE" not in env
    assert env["HOME"] == str(ab_home)
    assert env["TMPDIR"] == str(ab_home / "tmp")
    assert env["AGENT_BROWSER_NO_VERSION_CHECK"] == "1"
    assert env["AGENT_BROWSER_CONTENT_BOUNDARIES"] == "1"
    assert env["AGENT_BROWSER_SCREENSHOT_DIR"] == str(shots)

    # Validation/filesystem OSError during dir preparation exits 2 instead of crashing.
    def fail_dir(*_args, **_kwargs):
        raise PermissionError("simulated permission denied")

    monkeypatch.setattr(vqb, "_validate_dir_chain", fail_dir)
    rc_err = vqb.main(
        ["snapshot", "-i"],
        bin_path=fake_bin,
        ab_home=ab_home,
        screenshot_dir=shots,
    )
    assert rc_err == 2


@pytest.mark.skipif(
    not vqb.AGENT_BROWSER_BIN.is_file(), reason="agent-browser binary not installed"
)
def test_real_agent_browser_cli_contract() -> None:
    def help_text(sub: str) -> str:
        res = subprocess.run(
            [str(vqb.AGENT_BROWSER_BIN), sub, "--help"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return (res.stdout or "") + "\n" + (res.stderr or "")

    fill_help = help_text("fill")
    assert "fill <selector> [--] <text>" in fill_help

    type_help = help_text("type")
    assert "type <selector>" in type_help
    assert "[--] <text>" in type_help

    select_help = help_text("select")
    assert "select <selector> [--by value|label] [--] <value...>" in select_help

    get_help = help_text("get")
    for pattern in (
        "text <selector>",
        "html <selector>",
        "value <selector>",
        "attr <selector> <name>",
        "title",
    ):
        assert pattern in get_help

    is_help = help_text("is")
    for pattern in ("visible <selector>", "enabled <selector>", "checked <selector>"):
        assert pattern in is_help

    find_help = help_text("find")
    for locator in sorted(vqb.ALLOWED_FIND_LOCATORS):
        assert f"{locator} " in find_help
    for action in sorted(vqb.ALLOWED_FIND_ACTIONS):
        assert action in find_help
