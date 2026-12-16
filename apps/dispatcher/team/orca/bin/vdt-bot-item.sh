#!/bin/zsh -f
# Safe Orca Bot Item wrapper for CoS (Needs you decisions & tracking).
#
# Usage:
#     /bin/zsh -f .../team/orca/bin/vdt-bot-item.sh <<'ITEM'
#     {"action": "list"}
#     ITEM
emulate -L zsh
umask 077
HERE=${0:A:h}

if [[ $# -ne 0 ]]; then
  print -u2 "usage: vdt-bot-item.sh <<'ITEM' (no positional args; pass JSON on stdin)"
  exit 2
fi

exec /usr/bin/python3 -I "$HERE/vdt_bot_item.py"
