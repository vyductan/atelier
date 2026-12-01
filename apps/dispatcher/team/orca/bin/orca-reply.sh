#!/bin/zsh -f
# The one way Dev, Review and Tester answer CoS on Orca:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/orca/bin/orca-reply.sh <msg id> <body file>
#
# Orca delivers CoS's brief as mail, and the answer goes back with `orca orchestration reply`,
# which reads Orca's runtime file. That file holds the runtime's authToken: whoever reads it
# can start agents with no sandbox at all, so the bots' sandbox keeps it out of reach and
# this script, listed in their excludedCommands, sends the reply for them. It takes nothing
# else from the caller: a message id of Orca's form, a body file in that bot's own outbox
# (~/.vyductan-team/<bot>/outbox/, a regular file, at most 256 KB), and the calling Orca
# session (ORCA_AGENT_SESSION_ID, a UUID) so the reply comes from that chat. Every other
# variable is dropped. The body file is deleted once sent.
set -u
sess=${ORCA_AGENT_SESSION_ID:-}
for name in ${(f)"$(typeset +x)"}; do
  unset "$name" 2>/dev/null
done
export HOME=/Users/vyductan USER=vyductan LANG=en_US.UTF-8 PATH=/usr/bin:/bin

stop() { print -u2 "orca-reply: $1"; exit 2 }
(( $# == 2 )) || stop "usage: orca-reply.sh <msg id> <body file>"
id=$1 body=$2
[[ $id =~ '^msg_[0-9a-f]{8,40}$' ]] || stop "not a message id: $id"
[[ $sess =~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' ]] || stop "no Orca session (ORCA_AGENT_SESSION_ID)"
[[ $body =~ '^/Users/vyductan/\.vyductan-team/(dev|review|tester)/outbox/[A-Za-z0-9._-]{1,80}$' ]] ||
  stop "the body must be a file in ~/.vyductan-team/<your bot>/outbox/"
dir=${body:h}
[[ -d $dir && ! -L $dir && ! -L ${dir:h} && -f $body && ! -L $body ]] || stop "$body is not a regular file in a real outbox folder"
(( $(/usr/bin/stat -f %z "$body") <= 262144 )) || stop "the body is over 256 KB"

ORCA_AGENT_SESSION_ID=$sess /usr/local/bin/orca orchestration reply --id "$id" --body-file - < "$body" || stop "orca refused the reply"
/bin/rm -f -- "$body"
