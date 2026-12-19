#!/bin/zsh
# Read-only prod Supabase probe for CoS (called via cos-bash-gate.py).
#   vdt-db-probe.sh migrations
#   vdt-db-probe.sh sql <<'SQL'
#   SELECT ...
#   SQL
set -euo pipefail
for name in ${(f)"$(typeset +x)"}; do
  unset "$name" 2>/dev/null || true
done
export HOME=/Users/vyductan USER=vyductan LANG=en_US.UTF-8 PATH=/usr/bin:/bin:/usr/sbin:/sbin
exec /usr/bin/python3 -I /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt_db_probe.py "$@"
