#!/bin/zsh -f
# Tester's pre-merge verdict, read alongside Review's verdict by vdt_gate.py:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/tester-verdict.sh <pass|fail|cannot|env> <task id> <tested sha>
#
# Mirrors review-verdict.sh: fixed paths, no environment overrides, runs OUTSIDE Tester's
# sandbox (`excludedCommands`), and verifies Dev's worktree still holds the exact branch & SHA.
emulate -L zsh
W=/Users/vyductan/Developer/vyductan-agent
WT_ROOT=/Users/vyductan/Developer/vyductan-wt
D=/Users/vyductan/.vyductan-team/verdicts/test
REPOS_JSON=/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json
VDT_REPOS=/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt_repos.py
if [[ $# -ne 3 || ! "$1" =~ '^(pass|fail|cannot|env)$' || ! "$2" =~ '^[0-9a-f]{8}(-[0-9a-f-]+)?$' || ! "$3" =~ '^[0-9a-f]{40}$' ]]; then
  print -u2 "dùng: tester-verdict.sh <pass|fail|cannot|env> <task id> <sha đã test>"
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
if [[ "$S" != "$3" ]]; then
  print -u2 "HEAD là $S, Tester chạy $3: nhánh đã đổi sau khi test — kiểm lại"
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
