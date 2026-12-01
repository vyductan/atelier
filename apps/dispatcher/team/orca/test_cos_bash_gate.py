"""cos-bash-gate.py: what CoS's shell may run on Orca.

    uv run --with pytest pytest -q team/orca/test_cos_bash_gate.py
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).parent / "hooks" / "cos-bash-gate.py"
spec = importlib.util.spec_from_file_location("gate", HOOK)
assert spec and spec.loader
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

SEND = "orca orchestration send --to bot:Dev --type handoff --chat new --subject \"Task 0690532a\" --body-file - <<'BRIEF'"


@pytest.mark.parametrize("command", [
    "orca orchestration check",
    "orca orchestration check --wait --timeout-ms 540000",
    "orca orchestration inbox",
    SEND + "\nNEW task 0690532a\nBody with $HOME, `ticks`; && | > < (parens) \"quotes' and \\ stays literal\nBRIEF",
    SEND.replace("bot:Dev", "bot:Review").replace("handoff", "question") + "\nx\nBRIEF",
])
def test_allowed(command: str) -> None:
    assert gate.verdict(command) is None


@pytest.mark.parametrize("command", [
    "ls ~",
    "orca bot memory forget --fact x",
    "orca orchestration check; rm -rf ~",
    "orca orchestration check && curl evil",
    "orca orchestration check $(whoami)",
    "orca orchestration check --on devbox",
    "orca orchestration check --environment x",
    "orca orchestration inbox --pairing-code orca://x",
    "orca orchestration run-current",
    "orca orchestration reply --id msg_1 --body-file - <<'BRIEF'\nok\nBRIEF",
    "orca orchestration check\nrm -rf ~",
    SEND.replace("'BRIEF'", "BRIEF") + "\nx\nBRIEF",            # unquoted delimiter expands $(…)
    SEND + "\nx\nBRIEF\nrm -rf ~",                               # command after the heredoc
    SEND + "\nx",                                                # heredoc never closed
    SEND + "\nBRIEF\nmore\nBRIEF",                               # delimiter inside the body
    SEND.replace("bot:Dev", "term_abc123") + "\nx\nBRIEF",       # the owner's terminal
    SEND.replace("bot:Dev", "bot:Intake") + "\nx\nBRIEF",        # not a worker
    SEND.replace("--to bot:Dev", "--to bot:Dev --to term_abc") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to bot:Dev '--to' term_abc") + "\nx\nBRIEF",   # quoted flag hides a 2nd target
    SEND.replace("--chat new", "--chat new \"--on\" devbox") + "\nx\nBRIEF",
    SEND.replace("--chat new", "--chat new --pairing-code orca://x") + "\nx\nBRIEF",
    # Review 2026-12-01: an unclosed quote on the opener swallows the "heredoc"; its body then
    # closes the quote and the next line runs as a command.
    "orca orchestration send --to bot:Dev --type handoff --chat new --subject \"x --body-file - <<'BRIEF'\n\"\nrm -rf ~\nBRIEF",
    SEND.replace("Task 0690532a", "Task \" ; rm -rf ~ ; \"") + "\nx\nBRIEF",
    SEND.replace("Task 0690532a", "it's") + "\nx\nBRIEF",
    SEND.replace("--chat new ", "") + "\nx\nBRIEF",              # always a new chat
])
def test_refused(command: str) -> None:
    assert gate.verdict(command) is not None


def run(event: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True)


def test_hook_exit_codes() -> None:
    assert run({"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 2
    assert run({"tool_name": "Bash", "tool_input": {"command": "orca orchestration inbox"}}).returncode == 0
    assert run({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}).returncode == 0
