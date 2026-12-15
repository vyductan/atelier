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
mkdir -p "$D" || exit 2
F="$D/${B//\//__}.json"
print -r -- "{\"branch\": \"$B\", \"sha\": \"$3\", \"verdict\": \"$1\", \"task\": \"$2\", \"at\": \"$(date '+%Y-%m-%d %H:%M')\"}" > "$F.tmp" \
  && mv "$F.tmp" "$F" && print "đã ghi: $1 cho $B @ $S"
