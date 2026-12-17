#!/bin/zsh -f
# CoS's countersign when a branch legitimately updates/deletes an existing test file:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-countersign.sh agent/<8 hex> <40-char sha> "<reason>"
#
# Writes `~/.vyductan-team/countersign/<branch>.json`, which no worker sandbox can write.
# Requires a matching Review `pass` verdict at the exact same sha.
emulate -L zsh
umask 077
V=/Users/vyductan/.vyductan-team/verdicts
C=/Users/vyductan/.vyductan-team/countersign
if [[ $# -ne 3 || ! "$1" =~ '^agent/[0-9a-f]{8}$' || ! "$2" =~ '^[0-9a-f]{40}$' ]]; then
  print -u2 'dùng: vdt-countersign.sh agent/<8 hex> <40-char sha> "<lý do>"'
  exit 2
fi
if [[ ${#3} -lt 5 || ${#3} -gt 200 || ! "$3" =~ '^[A-Za-z0-9 ._:/,+()-]+$' ]]; then
  print -u2 "lý do phải dài 5..200 ký tự ASCII an toàn"
  exit 2
fi
VF="$V/${1//\//__}.json"
if [[ ! -f "$VF" || -L "$VF" ]]; then
  print -u2 "chưa có verdict của Review cho $1"
  exit 2
fi
mkdir -p "$C" || exit 2
[[ ! -L "$C" ]] || { print -u2 "$C là symlink — dừng"; exit 2; }
CF="$C/${1//\//__}.json"
/usr/bin/python3 -I - "$VF" "$CF" "$1" "$2" "$3" <<'PY'
import json, pathlib, sys
from datetime import datetime

vf, cf, branch, sha, why = [a for a in sys.argv[1:]]
verdict = json.loads(pathlib.Path(vf).read_text(encoding="utf-8"))
if verdict.get("verdict") != "pass" or verdict.get("branch") != branch or verdict.get("sha") != sha:
    print(f"Review verdict không khớp pass @ {branch} {sha[:9]}", file=sys.stderr)
    sys.exit(2)
out = {
    "branch": branch,
    "sha": sha,
    "countersign": True,
    "why": why,
    "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
}
if verdict.get("repo"):
    out["repo"] = verdict["repo"]
tmp = pathlib.Path(cf + ".tmp")
tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
tmp.replace(cf)
print(f"đã ký xác nhận sửa test: {branch} @ {sha[:9]}")
PY
