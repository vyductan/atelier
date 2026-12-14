#!/bin/zsh -f
# The one way Dev, Review, Tester (QA), and Retro answer CoS on Orca:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/orca/bin/orca-reply.sh <bot> <msg id> <body file>
#
# Orca delivers CoS's brief as mail, and the answer goes back with `orca orchestration reply`,
# which reads Orca's runtime file. That file holds the runtime's authToken: whoever reads it
# can start agents with no sandbox at all, so the bots' sandbox keeps it out of reach and
# this script sends the reply for them. Each bot's excludedCommands lists it with that bot's
# own name as the first argument (`… orca-reply.sh review *`), so a bot can only send from its
# own outbox: the same call with another bot's name is not excluded and fails in the sandbox.
#
# It takes nothing else from the caller: a message id of Orca's form, a body file in
# ~/.vyductan-team/<bot>/outbox/ and the calling Orca session (ORCA_AGENT_SESSION_ID, a UUID).
# The file is opened once, without following a symlink, and must be a regular file with one
# link, owned by this user, at most 256 KB: a hard link to a file the bot may not read (a key,
# a token) is refused (security review 2026-12-01). Orca reads the bytes from that same
# descriptor, and the file is removed afterwards. Every other variable is dropped.
set -u
sess=${ORCA_AGENT_SESSION_ID:-}
for name in ${(f)"$(typeset +x)"}; do
  unset "$name" 2>/dev/null
done
export HOME=/Users/vyductan USER=vyductan LANG=en_US.UTF-8 PATH=/usr/bin:/bin

stop() { print -u2 "orca-reply: $1"; exit 2 }
(( $# == 3 )) || stop "usage: orca-reply.sh <bot> <msg id> <body file>"
bot=$1 id=$2 body=$3
[[ $bot == (dev|review|tester|retro) ]] || stop "unknown bot: $bot"
[[ $id =~ '^msg_[0-9a-f]{8,40}$' ]] || stop "not a message id: $id"
[[ $sess =~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' ]] || stop "no Orca session (ORCA_AGENT_SESSION_ID)"
outbox=/Users/vyductan/.vyductan-team/$bot/outbox
[[ $body =~ "^${outbox}/[A-Za-z0-9._-]{1,80}\$" ]] || stop "the body must be a file in $outbox/"
[[ -d $outbox && ! -L $outbox && ! -L ${outbox:h} && ${outbox:A} == $outbox ]] || stop "$outbox is not a real folder"

# Open once (O_NOFOLLOW), check the descriptor, stream the same descriptor to orca.
ORCA_AGENT_SESSION_ID=$sess /usr/bin/python3 -I -c '
import os, stat, subprocess, sys
path, msg = sys.argv[1], sys.argv[2]
try:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
except OSError as e:
    sys.exit(f"orca-reply: cannot open the body: {e.strerror}")
st = os.fstat(fd)
if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_size > 262144:
    sys.exit("orca-reply: the body must be a regular file you wrote, with one link, at most 256 KB")
sys.exit(subprocess.run(["/usr/local/bin/orca", "orchestration", "reply", "--id", msg, "--body-file", "-"], stdin=fd).returncode)
' "$body" "$id" || stop "the reply was not sent"
/bin/rm -f -- "$body"
