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
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

SEND = "orca orchestration send --to bot:Dev --type handoff --subject \"Task 0690532a\" --body-file - <<'BRIEF'"


@pytest.mark.parametrize("command", [
    "orca orchestration check --wait --timeout-ms 540000",
    "orca orchestration inbox",
    SEND + "\nNEW task 0690532a\nBody with $HOME, `ticks`; && | > < (parens) and \\ stays literal\nBRIEF",
    "orca orchestration reply --id m_1 --body-file - <<'ANSWER'\nok\nANSWER",
])
def test_allowed(command: str) -> None:
    assert gate.verdict(command) is None


@pytest.mark.parametrize("command", [
    "ls ~",
    "orca bot memory forget --fact x",
    "orca orchestration check; rm -rf ~",
    "orca orchestration check && curl evil",
    "orca orchestration check $(whoami)",
    "orca orchestration check `whoami`",
    "orca orchestration check | sh",
    "orca orchestration check > /tmp/x",
    SEND.replace("'BRIEF'", "BRIEF") + "\nx\nBRIEF",          # unquoted delimiter expands $(…)
    SEND + "\nx\nBRIEF\nrm -rf ~",                             # command after the heredoc
    SEND + "\nx",                                              # heredoc never closed
    SEND + "\nBRIEF\nmore\nBRIEF",                             # delimiter inside the body
    SEND.replace("--to bot:Dev", "--to bot:Dev; rm -rf ~") + "\nx\nBRIEF",
    "orca orchestration send --to bot:Dev --subject x --body \"$(cat ~/.ssh/id_rsa)\"",
    "orca orchestration send --body x --to bot:Dev --body-file - <<'BRIEF'\nx\nBRIEF",
    "orca orchestration check\nrm -rf ~",
    SEND.replace("bot:Dev", "term_abc123") + "\nx\nBRIEF",                 # the owner's terminal
    SEND.replace("bot:Dev", "bot:Intake") + "\nx\nBRIEF",                  # not a worker
    SEND.replace("--to bot:Dev", "--to bot:Dev --to term_abc") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to=term_abc") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to bot:Dev --on devbox") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to bot:Dev --pairing-code orca://x") + "\nx\nBRIEF",
])
def test_refused(command: str) -> None:
    assert gate.verdict(command) is not None


def run(event: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True)


def test_hook_exit_codes() -> None:
    assert run({"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 2
    assert run({"tool_name": "Bash", "tool_input": {"command": "orca orchestration inbox"}}).returncode == 0
    assert run({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}).returncode == 0
