#!/usr/bin/env python3
"""PreToolUse hook for CoS on Orca: its Bash runs only allowed `orca orchestration`,
`vdt-gate.sh`, `vdt-countersign.sh`, `vdt-night.sh`, or `vdt-bot-item.sh` commands.

Fixed grammar, not a blocklist: every command must match one exact pattern with no
unexpected quotes, escapes, chaining, or path overrides. Exit 2 with reason on stderr refuses.
"""
from __future__ import annotations

import json
import re
import sys

ONE_LINE = re.compile(r"^orca orchestration (?:inbox|check(?: --wait)?(?: --timeout-ms [0-9]{1,7})?)$")
GATE_CMD = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-gate\.sh$"
)
COUNTERSIGN_CMD = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-countersign\.sh "
    r'agent/[0-9a-f]{8} [0-9a-f]{40} "[A-Za-z0-9 ._:/,+()-]{5,160}"$'
)
NIGHT_CMD = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-night\.sh (?:check|done)$"
)
DB_MIGRATIONS_CMD = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-db-probe\.sh migrations$"
)
DB_SQL_OPENER = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-db-probe\.sh sql <<'SQL'$"
)
OPENER = re.compile(
    r"^orca orchestration send --to bot:(?:Dev|Review|Tester|QA|Retro) --type (?:handoff|question) --chat new"
    r' --subject "[A-Za-z0-9 ._:-]{1,80}" --body-file - <<' r"'BRIEF'$"
)
BOT_ITEM_OPENER = re.compile(
    r"^/bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/orca/bin/vdt-bot-item\.sh <<'ITEM'$"
)
FORMS = (
    "CoS's shell runs only: `orca orchestration check [--wait] [--timeout-ms N]`, `orca orchestration inbox`, "
    "`/bin/zsh -f .../team/bin/vdt-gate.sh`, "
    '`/bin/zsh -f .../team/bin/vdt-countersign.sh agent/<8 hex> <sha40> "<reason>"`, '
    "`/bin/zsh -f .../team/bin/vdt-night.sh <check|done>`, "
    "`/bin/zsh -f .../team/bin/vdt-db-probe.sh migrations`, "
    "`/bin/zsh -f .../team/bin/vdt-db-probe.sh sql <<'SQL' ... SQL`, "
    "`/bin/zsh -f .../team/orca/bin/vdt-bot-item.sh <<'ITEM' ... ITEM`, "
    "or `orca orchestration send --to bot:<Dev|Review|QA|Tester|Retro> --type <handoff|question> --chat new "
    '--subject "<words>" --body-file - <<\'BRIEF\' ... BRIEF`'
)


def verdict(command: str) -> str | None:
    """None when allowed, else the reason it is refused."""
    if (
        ONE_LINE.match(command)
        or GATE_CMD.match(command)
        or COUNTERSIGN_CMD.match(command)
        or NIGHT_CMD.match(command)
        or DB_MIGRATIONS_CMD.match(command)
    ):
        return None
    lines = command.split("\n")
    if OPENER.match(lines[0]):
        delim = "BRIEF"
    elif BOT_ITEM_OPENER.match(lines[0]):
        delim = "ITEM"
    elif DB_SQL_OPENER.match(lines[0]):
        delim = "SQL"
    else:
        return FORMS
    if len(lines) < 3 or lines[-1] != delim:
        return f"the heredoc must end with a line holding only {delim}, and nothing may follow it."
    if delim in lines[1:-1]:
        return f"the body may not contain a line holding only {delim}."
    return None


def main() -> int:
    event = json.load(sys.stdin)
    if event.get("tool_name") != "Bash":
        return 0
    command = (event.get("tool_input") or {}).get("command", "")
    reason = verdict(command.strip("\n"))
    if reason is None:
        return 0
    print(f"Refused: {reason}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
