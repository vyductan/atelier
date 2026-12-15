#!/bin/zsh -f
# Manages vyductan's night cutoff (02:00) check and sleep-coordination flag (`vyductan.json`).
#
# Usage:
#     /bin/zsh -f .../team/bin/vdt-night.sh <check|done|status>
emulate -L zsh
umask 077
HERE=${0:A:h}

if [[ $# -ne 1 ]] || [[ "$1" != (check|done|status) ]]; then
  print -u2 'usage: vdt-night.sh <check|done|status>'
  exit 2
fi

exec /usr/bin/python3 -I "$HERE/vdt_night.py" "$1"
