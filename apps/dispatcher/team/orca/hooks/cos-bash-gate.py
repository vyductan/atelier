#!/usr/bin/env python3
"""PreToolUse hook for CoS on Orca: its Bash runs only `orca orchestration` mail.

On OpenMausBot CoS had no shell at all (settings deny `Bash`) and handed work out with the
`coordinate_bots` tool. On Orca the hand-off is a shell command, so the deny becomes this
allowlist. Under Orca's full-access mode every Bash call not refused here would run, so the
check is strict and refuses anything it does not recognise:

  1. one line:  orca orchestration check|inbox|run-current [flags]
  2. a send or reply whose body comes on stdin from a heredoc with a QUOTED delimiter (so the
     body is literal text, never expanded):

        orca orchestration send --to bot:Dev --type handoff --subject "Task 0690532a" --body-file - <<'BRIEF'
        ...any text...
        BRIEF

The command line itself may not hold shell metacharacters (; & | ` $ < > ( ) newline,
backslash) outside that one heredoc opener. Exit 2 with the reason on stderr refuses the call.
"""
from __future__ import annotations

import json
import re
import sys

SAFE = r"[^;&|`$<>()\\\n]*"  # one command line with no shell metacharacters
ONE_LINE = re.compile(rf"^orca orchestration (check|inbox|run-current)(?: {SAFE})?$")
OPENER = re.compile(rf"^orca orchestration (send|reply) ({SAFE}) --body-file - <<'([A-Z][A-Z_]{{2,20}})'$")


def verdict(command: str) -> str | None:
    """None when allowed, else the reason it is refused."""
    if ONE_LINE.match(command):
        return None
    lines = command.split("\n")
    m = OPENER.match(lines[0])
    if not m:
        return ("CoS's shell runs only `orca orchestration check|inbox|run-current` or a "
                "send/reply with its body in a quoted heredoc (`--body-file - <<'BRIEF'`).")
    tag = m.group(3)
    if len(lines) < 3 or lines[-1] != tag:
        return f"the heredoc must end with a line holding only {tag}."
    if tag in lines[1:-1]:
        return f"the body may not contain a line holding only {tag}."
    if "--body " in m.group(2) or "--body-file" in m.group(2):
        return "give the body once, through the heredoc."
    # A send goes to one of CoS's three workers, never to a terminal or chat of the owner's
    # (`--to term_…` would type into it), and never to another server.
    flags = m.group(2).split()
    if m.group(1) == "send":
        targets = [flags[i + 1] for i, f in enumerate(flags[:-1]) if f == "--to"]
        if targets not in (["bot:Dev"], ["bot:Review"], ["bot:Tester"]) or any(f.startswith("--to=") for f in flags):
            return "send goes to exactly one of --to bot:Dev, bot:Review or bot:Tester."
    if any(f in ("--on", "--on-client", "--environment", "--pairing-code") or f.startswith(("--on=", "--environment=", "--pairing-code=")) for f in flags):
        return "mail stays on this computer."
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
