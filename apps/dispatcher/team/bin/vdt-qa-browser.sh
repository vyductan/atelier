#!/bin/zsh -f
# Safe interactive headless-browser wrapper for QA (Tester) over e2e-stack.sh CDP (:3112).
emulate -L zsh
umask 077
HERE=${0:A:h}
exec /usr/bin/python3 -I "$HERE/vdt_qa_browser.py" "$@"
