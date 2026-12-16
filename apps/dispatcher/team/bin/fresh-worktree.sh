#!/bin/zsh
# Puts Dev's worktree on a fresh origin/main before a NEW task (owner 2026-11-21: CoS hands
# Dev its tasks itself, so the bridge no longer prepares the worktree). Dev calls exactly
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/fresh-worktree.sh
#
# as its one command outside the sandbox (excludedCommands in team/settings/dev.json): the
# fetch needs the main repo's git data, which the sandbox does not let Dev write. No
# arguments, so nothing Dev passes reaches this unsandboxed shell.
#   1. Dev's installed settings (both worktree and Orca bot copy) must equal the reviewed templates;
#   2. the worktree must be clean;
#   3. fetch origin main, detach at it, ensure `.audit/` is excluded, and ensure `node_modules`
#      matches origin/main's trusted lockfile so Dev can run CI-parity checks without network.
# A rework stays on its branch and never runs this.
#
# Unsandboxed git must not FIND its repo through files Dev can write: `$WT/.git` and the
# worktree's admin dir (`.git/worktrees/vyductan-agent`, in Dev's allowWrite) could point
# it at a config of Dev's making (core.sshCommand, a filter, an alias), which would run
# here outside the sandbox. So the repo is pinned with GIT_DIR/GIT_WORK_TREE, the pointer
# files must hold exactly what `git worktree add` wrote, and a per-worktree config (which
# the admin dir could carry) is refused. The main repo's .git/config stays out of Dev's
# reach (not in its allowWrite).
set -u
# `-f` skips zsh startup files. Then every exported variable is dropped and only a fixed
# set is exported again, unconditionally: nothing the caller sets (PATH, HOME, ZDOTDIR,
# GIT_*, SSH_*, or a marker meant to skip this step) reaches git or ssh. HOME is fixed,
# not inherited: git reads the owner's global config (credentials) from it.
for name in ${(f)"$(typeset +x)"}; do
  unset "$name" 2>/dev/null
done
export HOME=/Users/vyductan USER=vyductan LANG=en_US.UTF-8 PATH=/usr/bin:/bin:/usr/sbin:/sbin
# Belt and braces (the loop above already dropped them): the variables that make git or
# ssh run a program of the caller's choosing, named one by one.
unset GIT_SSH GIT_SSH_COMMAND GIT_SSH_VARIANT GIT_EXEC_PATH GIT_ASKPASS SSH_ASKPASS \
  SSH_ASKPASS_REQUIRE GIT_EDITOR GIT_PAGER GIT_PROXY_COMMAND GIT_EXTERNAL_DIFF \
  GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM GIT_TEMPLATE_DIR GIT_TRACE GIT_TRACE2 \
  GIT_TRACE2_EVENT GIT_TRACE2_PERF GIT_ALLOW_PROTOCOL GIT_PROTOCOL_FROM_USER \
  LD_PRELOAD DYLD_INSERT_LIBRARIES DYLD_LIBRARY_PATH ZDOTDIR BASH_ENV ENV 2>/dev/null
ID8=""
if (( $# == 0 )); then
  :
elif (( $# == 1 )) && [[ "$1" =~ '^[0-9a-f]{8}$' ]]; then
  ID8="$1"
else
  echo "STOP: usage: fresh-worktree.sh [<8-hex-task-id>]"
  exit 2
fi

WT=/Users/vyductan/Developer/vyductan-agent
ADMIN=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git/worktrees/vyductan-agent
WT_ROOT=/Users/vyductan/Developer/vyductan-wt
GIT_COMMON_DIR=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git
TEMPLATE=${0:A:h:h}/settings/dev.json
ORCA_TEMPLATE=${0:A:h:h}/orca/settings/dev.json
ORCA_INSTALLED=/Users/vyductan/.orca/bots/dev/.claude/settings.json
DEV_RUN=/Users/vyductan/.vyductan-team/dev
REVIEW_PNPM=/Users/vyductan/.vyductan-team/review/pnpm
STORE_DIR="$REVIEW_PNPM/store"

stop() { echo "STOP: $1"; exit "${2:-6}"; }

export GIT_CONFIG_NOSYSTEM=1
unset GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT GIT_DIR GIT_WORK_TREE

[[ "$(/usr/bin/git --git-dir="$GIT_COMMON_DIR" config --get extensions.worktreeConfig)" != true ]] ||
  stop "the main repo enables per-worktree config; the owner must check it."
if [[ -f /Users/vyductan/.orca/bots/dev/bot.json ]]; then
  if [[ ! -f "$ORCA_INSTALLED" ]] || ! /usr/bin/cmp -s "$ORCA_TEMPLATE" "$ORCA_INSTALLED"; then
    echo "STOP: Orca Dev settings differ from team/orca/settings/dev.json; run install-orca.py."
    exit 2
  fi
fi

if [[ -n "$ID8" ]]; then
  WT="$WT_ROOT/wt-$ID8"
  BR="agent/$ID8"
  /bin/mkdir -p "$DEV_RUN" "$WT_ROOT"
  [[ -d "$DEV_RUN" && ! -L "$DEV_RUN" ]] || stop "$DEV_RUN is not a real folder."
  [[ -d "$WT_ROOT" && ! -L "$WT_ROOT" ]] || stop "$WT_ROOT is not a real folder."

  /usr/bin/python3 -I - \
    "$DEV_RUN/git-worktree.lock" \
    "/usr/bin/git" \
    "$GIT_COMMON_DIR" \
    "$WT" \
    "$BR" \
    "$ID8" \
    "-c protocol.https.allow=always" <<'PY' || exit $?
import fcntl
import pathlib
import subprocess
import sys

lock_path, git_bin, common_dir, wt_str, branch, id8, proto_flag = sys.argv[1:]
proto_parts = proto_flag.split()
git_base = [
    git_bin,
    "--git-dir=" + common_dir,
    "-c", "core.fsmonitor=",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.sshCommand=ssh",
    "-c", "protocol.allow=never",
    *proto_parts,
    "-c", "protocol.ssh.allow=always",
    "-c", "submodule.recurse=false",
    "-c", "fetch.recurseSubmodules=false",
    "-c", "diff.ignoreSubmodules=all",
    "-c", "core.attributesFile=/dev/null",
    "-c", "core.pager=cat",
]

with open(lock_path, "w", encoding="utf-8") as lock_fh:
    fcntl.flock(lock_fh, fcntl.LOCK_EX)
    wt = pathlib.Path(wt_str)
    if wt.exists() or wt.is_symlink():
        print(f"STOP: worktree {wt} already exists (active or uncleaned task {id8}).")
        sys.exit(3)

    info_dir = pathlib.Path(common_dir) / "info"
    info_dir.mkdir(parents=True, exist_ok=True)
    exclude = info_dir / "exclude"
    existing_excl = exclude.read_text(encoding="utf-8").splitlines() if exclude.is_file() else []
    if ".audit/" not in existing_excl:
        with exclude.open("a", encoding="utf-8") as efh:
            if existing_excl and not exclude.read_text(encoding="utf-8").endswith("\n"):
                efh.write("\n")
            efh.write(".audit/\n")

    if subprocess.run([*git_base, "fetch", "-q", "origin", "main"], check=False).returncode != 0:
        print("STOP: git fetch origin main failed.")
        sys.exit(4)

    has_branch = subprocess.run(
        [*git_base, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        check=False,
    ).returncode == 0
    if has_branch:
        is_anc = subprocess.run(
            [*git_base, "merge-base", "--is-ancestor", "origin/main", f"refs/heads/{branch}"],
            check=False,
        ).returncode == 0
        if not is_anc:
            print(f"STOP: stale local branch {branch} predates origin/main; use a fresh id or clean it up.")
            sys.exit(3)
        add_cmd = [*git_base, "worktree", "add", "-q", str(wt), branch]
    else:
        add_cmd = [*git_base, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main"]

    if subprocess.run(add_cmd, check=False).returncode != 0:
        print(f"STOP: could not add worktree {wt} on {branch}.")
        sys.exit(5)
PY

  if [[ -d "$WT/.pnpm-store" && ! -L "$WT/.pnpm-store" ]] && ! /usr/bin/git -C "$WT" ls-files --error-unmatch .pnpm-store >/dev/null 2>&1; then
    /bin/rm -rf -- "$WT/.pnpm-store"
    echo "removed untracked .pnpm-store left in worktree"
  fi
  LOCK_SHA=$(/usr/bin/git -C "$WT" -c core.fsmonitor= -c core.hooksPath=/dev/null rev-parse HEAD:pnpm-lock.yaml)
else
  [[ -f "$WT/.git" && ! -L "$WT/.git" && "$(<"$WT/.git")" == "gitdir: $ADMIN" ]] ||
    stop "$WT/.git does not point at $ADMIN; the owner must check the worktree."
  [[ -d "$ADMIN" && ! -L "$ADMIN" && -f "$ADMIN/commondir" && ! -L "$ADMIN/commondir" && "$(<"$ADMIN/commondir")" == "../.." ]] ||
    stop "the worktree's commondir is not ../..; the owner must check the worktree."
  [[ ! -e "$ADMIN/config" && ! -L "$ADMIN/config" && ! -e "$ADMIN/config.worktree" && ! -L "$ADMIN/config.worktree" ]] ||
    stop "the worktree carries its own git config; the owner must check it."

  # The checks above can race a Dev process still running in the background, so git is
  # told every location outright instead: GIT_COMMON_DIR means it never reads `commondir`,
  # and with it set (and extensions.worktreeConfig off in the main repo) no config file in
  # the admin dir is read. What git still reads from Dev-writable places (the admin dir's
  # HEAD and index, the worktree's files) is data, not configuration.
  export GIT_DIR=$ADMIN GIT_COMMON_DIR
  export GIT_WORK_TREE=$WT
  git() {
    /usr/bin/git -c core.fsmonitor= -c core.hooksPath=/dev/null -c core.sshCommand=ssh \
      -c protocol.allow=never -c protocol.https.allow=always -c protocol.ssh.allow=always \
      -c submodule.recurse=false -c fetch.recurseSubmodules=false -c diff.ignoreSubmodules=all \
      -c core.attributesFile=/dev/null -c core.pager=cat "$@"
  }

  if ! /usr/bin/cmp -s "$TEMPLATE" "$WT/.claude/settings.json"; then
    echo "STOP: Dev's installed settings differ from team/settings/dev.json; run install-settings.sh or install-orca.py."
    exit 2
  fi

  # `next dev` (16.x) rewrites its managed blocks in AGENTS.md whenever their text is not the
  # installed version's, in every worktree it runs in (2026-11-24/25: three tasks blocked on
  # a `#` -> `##` it made). A modified AGENTS.md that differs from HEAD only inside those
  # blocks is next's, not Dev's: put the committed text back. Anything else still stops.
  strip_next_blocks() {
    /usr/bin/awk '/<!-- BEGIN:nextjs-agent-/{s=1} !s{print} /<!-- END:nextjs-agent-/{s=0}'
  }
  for line in ${(f)"$(git status --porcelain)"}; do
    p=${line:3}
    [[ ${line:0:3} == " M " && ${p:t} == AGENTS.md && $p != *..* && -f "$WT/$p" && ! -L "$WT/$p" ]] || continue
    if [[ "$(git show "HEAD:$p" | strip_next_blocks)" == "$(strip_next_blocks < "$WT/$p")" ]]; then
      git checkout -q -- "$p" && echo "restored $p: only next dev's managed block had changed"
    fi
  done
  if [[ -d "$WT/.pnpm-store" && ! -L "$WT/.pnpm-store" ]] && ! git ls-files --error-unmatch .pnpm-store >/dev/null 2>&1; then
    /bin/rm -rf -- "$WT/.pnpm-store"
    echo "removed untracked .pnpm-store left in worktree"
  fi
  if [[ -n "$(git status --porcelain)" ]]; then
    echo "STOP: the worktree has uncommitted changes; report them, do not discard them."
    exit 3
  fi

  # Ensure `.audit/` decision logs stay untracked regardless of older commits.
  /bin/mkdir -p "$GIT_COMMON_DIR/info"
  /usr/bin/grep -qxF '.audit/' "$GIT_COMMON_DIR/info/exclude" 2>/dev/null || print '.audit/' >> "$GIT_COMMON_DIR/info/exclude"

  git fetch -q origin main || { echo "STOP: git fetch origin main failed."; exit 4; }
  git switch -q --detach origin/main || { echo "STOP: could not switch to origin/main."; exit 5; }
  LOCK_SHA=$(git rev-parse HEAD:pnpm-lock.yaml)
fi

# Dependencies: install ONLY from trusted origin/main's lockfile using the shared team store
# so Dev and Review stay aligned and never write `.pnpm-store/` inside the worktree.
STAMP="$WT/node_modules/.dev-lock-$LOCK_SHA"
if [[ ! -e "$STAMP" ]] || ! /usr/bin/grep -qF "$STORE_DIR/v11" "$WT/node_modules/.modules.yaml" 2>/dev/null; then
  INSTALL_LOG="$DEV_RUN/install.log"
  [[ -n "$ID8" ]] && INSTALL_LOG="$DEV_RUN/runs/install-$ID8.log"
  /bin/mkdir -p "$DEV_RUN/runs" "$REVIEW_PNPM/cache" "$REVIEW_PNPM/state" "$REVIEW_PNPM/data" "$STORE_DIR"
  if ! (
    unset GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_CONFIG_NOSYSTEM
    cd "$WT" && PATH=/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin \
      CI=1 pnpm_config_store_dir="$STORE_DIR" \
      XDG_CACHE_HOME="$REVIEW_PNPM/cache" \
      XDG_STATE_HOME="$REVIEW_PNPM/state" \
      XDG_DATA_HOME="$REVIEW_PNPM/data" \
      pnpm install --frozen-lockfile --prefer-offline --store-dir "$STORE_DIR" > "$INSTALL_LOG" 2>&1
  ); then
    echo "STOP: pnpm install --frozen-lockfile failed; see $INSTALL_LOG."
    exit 7
  fi
  typeset -a old_stamps=($WT/node_modules/.dev-lock-*(N))
  (( $#old_stamps )) && /bin/rm -f -- "${old_stamps[@]}"
  : > "$STAMP"
fi

if [[ -n "$ID8" ]]; then
  SHORT_HEAD=$(/usr/bin/git -C "$WT" -c core.fsmonitor= -c core.hooksPath=/dev/null rev-parse --short HEAD)
  echo "ready: worktree $WT on branch agent/$ID8 at $SHORT_HEAD (origin/main)."
else
  echo "ready: detached at $(git rev-parse --short HEAD) (origin/main). Now: git switch -c agent/<first 8 chars of the task id>"
fi
