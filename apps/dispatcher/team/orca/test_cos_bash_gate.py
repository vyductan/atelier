"""cos-bash-gate.py: what CoS's shell may run on Orca.

    PYTHONDONTWRITEBYTECODE=1 uv run --with pytest pytest -q team/orca/test_cos_bash_gate.py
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
sys.modules[spec.name] = gate
spec.loader.exec_module(gate)

SEND = "orca orchestration send --to bot:Dev --type handoff --chat new --subject \"Task 0690532a\" --body-file - <<'BRIEF'"
VDT_GATE = "/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-gate.sh"
VDT_COUNTERSIGN = (
    "/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-countersign.sh "
    'agent/0123abcd 0123456789abcdef0123456789abcdef01234567 "old test asserted buggy behavior"'
)
VDT_NIGHT = "/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-night.sh"
VDT_DB_PROBE = "/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-db-probe.sh"
VDT_BOT_ITEM = "/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/orca/bin/vdt-bot-item.sh <<'ITEM'"


@pytest.mark.parametrize("command", [
    "orca orchestration check",
    "orca orchestration check --wait --timeout-ms 540000",
    "orca orchestration inbox",
    VDT_GATE,
    VDT_COUNTERSIGN,
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", "additions only (+406 -0), Review approved"),
    VDT_NIGHT + " check",
    VDT_NIGHT + " done",
    VDT_BOT_ITEM + '\n{"action": "list", "json": true}\nITEM',
    VDT_BOT_ITEM + '\n{\n  "action": "set",\n  "id": 12,\n  "status": "needs-you",\n  "comment": "Text with $HOME, `ticks`, \\"quotes\\", Tiếng Việt"\n}\nITEM',
    SEND + "\nNEW task 0690532a\nBody with $HOME, `ticks`; && | > < (parens) \"quotes' and \\ stays literal\nBRIEF",
    SEND.replace("bot:Dev", "bot:Review").replace("handoff", "question") + "\nx\nBRIEF",
    SEND.replace("bot:Dev", "bot:Tester").replace("Task 0690532a", "Test branch 0690532a") + "\nx\nBRIEF",
    SEND.replace("bot:Dev", "bot:QA").replace("Task 0690532a", "Verify branch 0690532a") + "\nx\nBRIEF",
    SEND.replace("bot:Dev", "bot:Retro").replace("Task 0690532a", "Retro 0690532a") + "\nx\nBRIEF",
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
    VDT_GATE + " --check",
    VDT_GATE + "; id",
    VDT_GATE + "\nid",
    VDT_COUNTERSIGN.replace("0123456789abcdef0123456789abcdef01234567", "short"),
    VDT_COUNTERSIGN.replace("agent/0123abcd", "main"),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", 'a"; rm -rf ~ #'),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", "$(x) test"),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", "`id` test"),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", r"a\b test"),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", 'a"b test'),
    VDT_COUNTERSIGN.replace("old test asserted buggy behavior", "abc"),  # < 5 chars
    VDT_COUNTERSIGN + " && id",
    VDT_NIGHT + " status",
    VDT_NIGHT + " done; id",
    VDT_NIGHT + " done --extra",
    VDT_NIGHT,
    "VDT_NIGHT_DIR=/tmp " + VDT_NIGHT + " done",
    SEND.replace("'BRIEF'", "BRIEF") + "\nx\nBRIEF",
    SEND + "\nx\nBRIEF\nrm -rf ~",
    SEND + "\nx",
    SEND + "\nBRIEF\nmore\nBRIEF",
    SEND.replace("bot:Dev", "term_abc123") + "\nx\nBRIEF",
    SEND.replace("bot:Dev", "bot:Intake") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to bot:Dev --to term_abc") + "\nx\nBRIEF",
    SEND.replace("--to bot:Dev", "--to bot:Dev '--to' term_abc") + "\nx\nBRIEF",
    SEND.replace("--chat new", "--chat new \"--on\" devbox") + "\nx\nBRIEF",
    SEND.replace("--chat new", "--chat new --pairing-code orca://x") + "\nx\nBRIEF",
    "orca orchestration send --to bot:Dev --type handoff --chat new --subject \"x --body-file - <<'BRIEF'\n\"\nrm -rf ~\nBRIEF",
    SEND.replace("Task 0690532a", "Task \" ; rm -rf ~ ; \"") + "\nx\nBRIEF",
    SEND.replace("Task 0690532a", "it's") + "\nx\nBRIEF",
    SEND.replace("--chat new ", "") + "\nx\nBRIEF",
    "orca bot item list",
    'orca bot item add --title "x"',
    VDT_BOT_ITEM.replace(" <<'ITEM'", " --bot CoS <<'ITEM'") + '\n{"action": "list"}\nITEM',
    VDT_BOT_ITEM.replace("'ITEM'", "ITEM") + '\n{"action": "list"}\nITEM',
    VDT_BOT_ITEM + '\n{"action": "list"}\nITEM\nrm -rf ~',
    VDT_BOT_ITEM + '\n{"action": "list"}\nITEM\nmore\nITEM',
    VDT_BOT_ITEM + '; id\n{"action": "list"}\nITEM',
    'ORCA_PAIRING_CODE=x ' + VDT_BOT_ITEM + '\n{"action": "list"}\nITEM',
])
def test_refused(command: str) -> None:
    assert gate.verdict(command) is not None


def run(event: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True)


def test_hook_exit_codes() -> None:
    assert run({"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 2
    assert run({"tool_name": "Bash", "tool_input": {"command": "orca orchestration inbox"}}).returncode == 0
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_GATE}}).returncode == 0
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_BOT_ITEM + '\n{"action":"list"}\nITEM'}}).returncode == 0
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_DB_PROBE + " migrations"}}).returncode == 0
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_DB_PROBE + " sql <<'SQL'\nSELECT 1\nSQL"}}).returncode == 0
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_DB_PROBE + " push"}}).returncode == 2
    assert run({"tool_name": "Bash", "tool_input": {"command": VDT_DB_PROBE + " migrations; id"}}).returncode == 2
    assert run({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}).returncode == 0
