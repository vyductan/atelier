#!/bin/zsh -f
# Runs vyductan.dev merge/CI/deploy gate (`team/bin/vdt_gate.py`) for CoS (and manual checks).
# Mirrors bl3q/tools/gate.sh: detached background run so CoS's 10-min Bash call never kills a
# running CI/deploy wait, waits up to 8 min, and prints only the newly appended lines of gate.log.
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-gate.sh
emulate -L zsh
HERE=${0:A:h}
LOG=/Users/vyductan/.vyductan-team/gate/gate.log
OUT=/Users/vyductan/.vyductan-team/gate/gate.out
mkdir -p /Users/vyductan/.vyductan-team/gate || exit 2
dang_chay() { pgrep -f "/team/bin/vdt_gate\.py$" >/dev/null; }
TRUOC=$(wc -l < "$LOG" 2>/dev/null || echo 0)
if dang_chay; then
  print "gate đang chạy từ trước — chờ lượt ấy"
else
  env -i PATH=/Users/vyductan/.cargo/bin:/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin \
    HOME=/Users/vyductan LANG=en_US.UTF-8 USER=vyductan \
    /usr/bin/nohup /usr/bin/python3 "$HERE/vdt_gate.py" >> "$OUT" 2>&1 &
fi
for _ in {1..96}; do
  sleep 5
  dang_chay || break
done
tail -n "+$(( TRUOC + 1 ))" "$LOG" 2>/dev/null | cut -c1-300
if dang_chay; then
  print "GATE CÒN CHẠY (quá 8 phút) — gọi lại lệnh này sau để xem kết quả"
else
  print "gate xong"
fi
