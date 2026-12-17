#!/bin/zsh -f
# Review's verdict, as a file the vyductan gate (vdt_gate.py) reads:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/review-verdict.sh <pass|fail> <task id> <reviewed sha>
#
# The branch comes from Dev's worktree, and its HEAD must still be the sha Review pinned when it
# started reading (Dev committing meanwhile = refused). The task id must match the branch.
# Writes `~/.vyductan-team/verdicts/<branch>.json`, a folder no bot's sandbox can write: Review
# runs Dev's code (tests, installs) in its sandbox, so a verdict there could be forged by the
# branch itself. This script is Review's `excludedCommands` entry and the ONLY writer. A pass
# there DEPLOYS production (team/bin/vdt_gate.py).
emulate -L zsh
# Fixed paths, no environment overrides: this runs OUTSIDE the sandbox, so nothing the caller
# sets may redirect it (tests run a copy with these two lines swapped).
W=/Users/vyductan/Developer/vyductan-agent
WT_ROOT=/Users/vyductan/Developer/vyductan-wt
D=/Users/vyductan/.vyductan-team/verdicts
REPOS_JSON=/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json
VDT_REPOS=/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt_repos.py
if [[ $# -ne 3 || ! "$1" =~ '^(pass|fail)$' || ! "$2" =~ '^[0-9a-f]{8}(-[0-9a-f-]+)?$' || ! "$3" =~ '^[0-9a-f]{40}$' ]]; then
  print -u2 "dùng: review-verdict.sh <pass|fail> <task id> <sha đã review>"
  exit 2
fi
ID8="${2[1,8]}"
WT="$W"
if [[ -d "$WT_ROOT/wt-$ID8" && ! -L "$WT_ROOT/wt-$ID8" ]]; then
  WT="$WT_ROOT/wt-$ID8"
fi
B="$(git -C "$WT" branch --show-current)"
S="$(git -C "$WT" rev-parse HEAD)"
if [[ "$B" != "agent/$ID8" ]]; then
  print -u2 "worktree đang ở '$B', không phải agent/$ID8 của task $2"
  exit 2
fi
if [[ "$S" != "$3" ]]; then  # full 40-char sha, exact: a prefix can be brute-forced
  print -u2 "HEAD là $S, Review đọc $3: có commit mới sau khi review — review lại"
  exit 2
fi
REPO_SLUG=""
if [[ -f "$REPOS_JSON" && -f "$VDT_REPOS" ]]; then
  REPO_SLUG="$(/usr/bin/python3 -I "$VDT_REPOS" detect-wt "$WT" --config "$REPOS_JSON" 2>/dev/null || true)"
fi
mkdir -p "$D" || exit 2
F="$D/${B//\//__}.json"
/usr/bin/python3 -I - "$F" "$B" "$3" "$1" "$2" "$(date '+%Y-%m-%d %H:%M')" "$REPO_SLUG" <<'PY' && print "đã ghi: $1 cho $B @ $S"
import json
import pathlib
import sys

f, branch, sha, verdict, task, at, repo = sys.argv[1:8]
out = {"branch": branch, "sha": sha, "verdict": verdict, "task": task, "at": at}
if repo:
    out["repo"] = repo
target = pathlib.Path(f)
tmp = pathlib.Path(f + ".tmp")
tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
tmp.replace(target)
PY
