"""Static and AST security checks for excludedCommands shell & Python wrappers."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys

TEAM_DIR = Path(__file__).resolve().parent.parent

SHELL_WRAPPERS = (
    TEAM_DIR / "bin" / "vdt-qa-browser.sh",
    TEAM_DIR / "bin" / "vdt-night.sh",
    TEAM_DIR / "bin" / "vdt-countersign.sh",
    TEAM_DIR / "bin" / "review-verdict.sh",
    TEAM_DIR / "bin" / "tester-verdict.sh",
    TEAM_DIR / "orca" / "bin" / "vdt-bot-item.sh",
    TEAM_DIR / "orca" / "bin" / "orca-reply.sh",
)

PYTHON_WRAPPERS = (
    TEAM_DIR / "bin" / "vdt_repos.py",
    TEAM_DIR / "bin" / "vdt_qa_browser.py",
    TEAM_DIR / "bin" / "vdt_night.py",
    TEAM_DIR / "bin" / "vdt_gate.py",
    TEAM_DIR / "orca" / "bin" / "vdt_bot_item.py",
)

REGEX_FLAG_PAYLOADS = (
    "--auto-connect",
    "--headed",
    "--all",
    "--cdp",
    "-x",
    "-",
)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_excluded_shell_wrappers_use_zsh_f_and_isolated_python() -> None:
    for wrapper in SHELL_WRAPPERS:
        text = wrapper.read_text(encoding="utf-8")
        assert text.startswith("#!/bin/zsh -f\n"), f"{wrapper.name} must start with #!/bin/zsh -f"
        python_lines = [
            line.strip()
            for line in text.splitlines()
            if "/usr/bin/python3" in line and not line.lstrip().startswith("#")
        ]
        assert python_lines, f"{wrapper.name} should invoke /usr/bin/python3"
        for line in python_lines:
            assert re.search(r"/usr/bin/python3\s+-I\b", line), (
                f"{wrapper.name} must run /usr/bin/python3 -I: {line}"
            )


def test_gated_python_wrappers_never_use_shell_true() -> None:
    for script in PYTHON_WRAPPERS:
        tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if (
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    raise AssertionError(f"{script.name}:{node.lineno} passes shell=True")


def test_wrapper_id_regexes_reject_flag_injection() -> None:
    modules = (
        ("vdt_repos_sec", TEAM_DIR / "bin" / "vdt_repos.py"),
        ("vdt_qa_browser_sec", TEAM_DIR / "bin" / "vdt_qa_browser.py"),
        ("vdt_bot_item_sec", TEAM_DIR / "orca" / "bin" / "vdt_bot_item.py"),
    )
    checked: list[str] = []
    for mod_name, mod_path in modules:
        mod = _load_module(mod_name, mod_path)
        for attr in dir(mod):
            if not (attr.endswith("_ID_RE") or attr == "KEY_NAME_RE"):
                continue
            val = getattr(mod, attr)
            if not isinstance(val, re.Pattern):
                continue
            checked.append(f"{mod_path.name}:{attr}")
            for payload in REGEX_FLAG_PAYLOADS:
                assert val.match(payload) is None, (
                    f"{mod_path.name}:{attr} must reject flag-like payload {payload!r}"
                )
    assert len(checked) >= 4, f"expected >= 4 ID/key regexes checked, got {checked}"


def test_vdt_qa_browser_pins_cwd_and_checks_hardlinks() -> None:
    qa_py = TEAM_DIR / "bin" / "vdt_qa_browser.py"
    source = qa_py.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(qa_py))
    run_calls = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "run"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
        ):
            run_calls += 1
            assert any(kw.arg == "cwd" for kw in node.keywords), (
                f"vdt_qa_browser.py:{node.lineno} subprocess.run must pin cwd"
            )
    assert run_calls == 1
    assert "st_nlink" in source
    assert "S_ISREG" in source


def test_check_team_sh_reexecs_to_bash_safely_under_zsh() -> None:
    check_team = TEAM_DIR / "bin" / "check-team.sh"
    text = check_team.read_text(encoding="utf-8")
    expected_head = '#!/usr/bin/env bash\n[ -n "${BASH_VERSION:-}" ] || exec /usr/bin/env bash "$0" "$@"\n'
    assert text.startswith(expected_head)
    zsh = shutil.which("zsh")
    if zsh:
        res = subprocess.run([zsh, "-n", str(check_team)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, res.stderr
