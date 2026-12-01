#!/usr/bin/env python3
"""PreToolUse hook for CoS on Orca: its Bash runs only `orca orchestration` mail.

On OpenMausBot CoS had no shell at all (settings deny `Bash`) and handed work out with the
`coordinate_bots` tool. On Orca the hand-off is a shell command, so the deny becomes this
allowlist. Under Orca's full-access mode every Bash call not refused here would run.

It is a fixed grammar, not a filter: the command must be exactly one of these forms, with
no quote, escape or shell character anywhere the shell would read it (a security review
2026-12-01 showed that letting quotes through lets a "body" close a quote opened on the
command line, so the heredoc is never a heredoc and its lines run as commands):

  orca orchestration check [--wait] [--timeout-ms <digits>]
  orca orchestration inbox
  orca orchestration send --to bot:<Dev|Review|Tester> --type <handoff|question> --chat new --subject "<words>" --body-file - <<'BRIEF'
  <any lines but BRIEF>
  BRIEF

The subject's words are letters, digits, spaces and . _ : - only. With the delimiter quoted,
the body is literal text to the shell. Exit 2 with the reason on stderr refuses the call.
"""
from __future__ import annotations

import json
import re
import sys

ONE_LINE = re.compile(r"^orca orchestration (?:inbox|check(?: --wait)?(?: --timeout-ms [0-9]{1,7})?)$")
OPENER = re.compile(
    r"^orca orchestration send --to bot:(?:Dev|Review|Tester) --type (?:handoff|question) --chat new"
    r' --subject "[A-Za-z0-9 ._:-]{1,80}" --body-file - <<' r"'BRIEF'$"
)
FORMS = ("CoS's shell runs only `orca orchestration check [--wait] [--timeout-ms N]`, `orca orchestration inbox`, "
         "or exactly: orca orchestration send --to bot:<Dev|Review|Tester> --type <handoff|question> --chat new "
         "--subject \"<letters, digits, spaces, . _ : ->\" --body-file - <<'BRIEF' … BRIEF")


def verdict(command: str) -> str | None:
    """None when allowed, else the reason it is refused."""
    if ONE_LINE.match(command):
        return None
    lines = command.split("\n")
    if not OPENER.match(lines[0]):
        return FORMS
    if len(lines) < 3 or lines[-1] != "BRIEF":
        return "the heredoc must end with a line holding only BRIEF, and nothing may follow it."
    if "BRIEF" in lines[1:-1]:
        return "the body may not contain a line holding only BRIEF."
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
