#!/bin/zsh -f
# Brings up the e2e stack the Tester bot tests against, OUTSIDE its sandbox:
#
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/e2e-stack.sh                            # up on origin/main
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/e2e-stack.sh branch agent/<8> <sha40> # up on pre-merge branch (must pass Review + gate allowlist)
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/e2e-stack.sh doctor                     # read-only preflight check
#     /bin/zsh -f /Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/e2e-stack.sh down                       # stop
#
# Tester's `excludedCommands` lists exactly these forms. Inside Claude Code's macOS sandbox
# `next dev` cannot start (Turbopack's FSEvents) and Chrome cannot start (Mach bootstrap denied),
# so both run here. Only TRUSTED or Review-passed allowlisted code runs here:
#   - origin/main mode: pinned to origin/main (post-deploy testing).
#   - branch mode: validates Review `pass` verdict + `vdt_gate.py` allowlist/regular-file checks
#     + identical `pnpm-lock.yaml` BEFORE checking out the commit or running `pnpm install`.
# The Tester's own scenarios and `vdt-qa-browser.sh` run outside its sandbox and reach :3100 app,
# :3111 Playwright ws, and :3112 signed-in Chromium CDP.
emulate -L zsh
setopt pipe_fail
umask 077  # logs, pid files, the browser's config and the generated Playwright config: owner only
export PATH=/Users/vyductan/.kiri/bin:/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
REPO=/Users/vyductan/Developer/vyductan/apps/vyductan.dev
SRV=/Users/vyductan/Developer/vyductan-e2e
TST=/Users/vyductan/Developer/vyductan-tester
RUN=/Users/vyductan/.vyductan-team/e2e-stack
GATE_PY=${0:A:h}/vdt_gate.py
AGENT_BROWSER=/Applications/Orca.app/Contents/Resources/agent-browser-darwin-arm64
LOCK_DIR=$RUN/qa.lock.d
LOCK_WAIT_S=900
LOCK_STALE_S=1200
LOCK_GRACE_S=180
LOCK_HELD=0
mkdir -p $RUN
[[ -d $RUN && ! -L $RUN && -O $RUN ]] || { print -u2 "$RUN không phải thư mục thật của chủ"; exit 1 }
chmod -R go-rwx $RUN

TRAPEXIT() {
  (( LOCK_HELD )) && rm -rf -- "$LOCK_DIR"
}

lock_holder_if_stale() {
  local now age owner="unknown" epoch=0 mtime=0 app_pid=""
  now=$(date +%s)
  if [[ -f $LOCK_DIR/meta && ! -L $LOCK_DIR/meta ]]; then
    owner=$(sed -n 's/^owner=//p' $LOCK_DIR/meta | head -n 1)
    epoch=$(sed -n 's/^epoch=//p' $LOCK_DIR/meta | head -n 1)
  fi
  if [[ ! $epoch =~ '^[0-9]+$' ]] || (( epoch == 0 )); then
    mtime=$(/usr/bin/stat -f %m "$LOCK_DIR" 2>/dev/null || stat -c %Y "$LOCK_DIR" 2>/dev/null || echo "$now")
    # Give a concurrent creator a short window to write meta before treating an empty lock as broken.
    (( now - mtime < 5 )) && return 1
    epoch=$mtime
  fi
  age=$(( now - epoch ))
  if (( age > LOCK_STALE_S )); then
    print -r -- "$owner"
    return 0
  fi
  if (( age > LOCK_GRACE_S )) && ! lsof -ti tcp:3100 -sTCP:LISTEN >/dev/null 2>&1; then
    [[ -f $RUN/app.pid && ! -L $RUN/app.pid ]] && app_pid=$(<$RUN/app.pid)
    if [[ -z $app_pid ]] || ! kill -0 "$app_pid" 2>/dev/null; then
      print -r -- "$owner"
      return 0
    fi
  fi
  return 1
}

acquire_lock() {
  local label=$1 waited=0 notified=0 stale_owner="" cur_owner=""
  while ! mkdir "$LOCK_DIR" 2>/dev/null; do
    if stale_owner=$(lock_holder_if_stale); then
      rm -rf -- "$LOCK_DIR"
      print "reclaimed stale e2e lock (${stale_owner:-unknown})"
      continue
    fi
    if (( waited >= LOCK_WAIT_S )); then
      cur_owner="unknown"
      [[ -f $LOCK_DIR/meta ]] && cur_owner=$(sed -n 's/^owner=//p' $LOCK_DIR/meta | head -n 1)
      print -u2 "e2e stack busy ($cur_owner) — timeout sau ${LOCK_WAIT_S}s"
      return 1
    fi
    if (( ! notified )); then
      cur_owner="unknown"
      [[ -f $LOCK_DIR/meta ]] && cur_owner=$(sed -n 's/^owner=//p' $LOCK_DIR/meta | head -n 1)
      print "e2e stack busy ($cur_owner) — waiting..."
      notified=1
    fi
    sleep 1
    (( waited += 1 ))
  done
  printf 'owner=%s\nepoch=%s\n' "$label" "$(date +%s)" > "$LOCK_DIR/meta"
  LOCK_HELD=1
}

stop() {
  local f p
  if [[ -x $AGENT_BROWSER && -d $RUN/ab-home ]]; then
    HOME=$RUN/ab-home TMPDIR=$RUN/ab-home/tmp AGENT_BROWSER_NO_VERSION_CHECK=1 \
      "$AGENT_BROWSER" --namespace vdt-qa --session qa close >/dev/null 2>&1 || true
  fi
  for f in $RUN/app.pid $RUN/browser.pid; do
    [[ -f $f && ! -L $f ]] || continue
    p=$(<$f)
    [[ $p =~ '^[0-9]+$' ]] && { pkill -P "$p" 2>/dev/null; kill "$p" 2>/dev/null }
    rm -f -- $f
  done
  for p in 3100 3111 3112; do
    lsof -ti tcp:$p -sTCP:LISTEN | xargs kill 2>/dev/null
  done
  for p in {1..20}; do
    lsof -ti tcp:3100,3111,3112 -sTCP:LISTEN >/dev/null || return 0
    sleep 0.5
  done
  return 0
}

stop_e2e_db() {
  if [[ -d $SRV/apps/e2e ]] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    (cd $SRV/apps/e2e && pnpm -s db:stop >> $RUN/db.log 2>&1) || true
  fi
}

doctor() {
  local fail=0 mgr="none"
  command -v kiri >/dev/null 2>&1 && mgr="kiri"
  [[ $mgr == none ]] && command -v orbctl >/dev/null 2>&1 && mgr="orbctl"
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    print "OK: docker reachable (manager=$mgr)"
  else
    print -u2 "FAIL: docker unreachable (manager=$mgr, PATH=$PATH)"
    fail=1
  fi
  for bin in node pnpm; do
    if command -v "$bin" >/dev/null 2>&1; then
      print "OK: $bin at $(command -v "$bin")"
    else
      print -u2 "FAIL: $bin missing on PATH"
      fail=1
    fi
  done
  if [[ -d /Users/vyductan/Library/Caches/ms-playwright ]]; then
    print "OK: playwright cache present"
  else
    print -u2 "FAIL: missing /Users/vyductan/Library/Caches/ms-playwright"
    fail=1
  fi
  if [[ -x $AGENT_BROWSER ]]; then
    print "OK: agent-browser present ($AGENT_BROWSER)"
  else
    print -u2 "FAIL: missing $AGENT_BROWSER"
    fail=1
  fi
  if [[ -d $REPO ]]; then
    print "OK: repo present ($REPO)"
  else
    print -u2 "FAIL: missing repo ($REPO)"
    fail=1
  fi
  for wt in $SRV $TST; do
    if [[ -d $wt ]]; then
      print "INFO: worktree exists ($wt)"
    else
      print "INFO: worktree not created yet ($wt)"
    fi
  done
  if [[ -d $LOCK_DIR ]]; then
    local lock_owner="unknown"
    [[ -f $LOCK_DIR/meta ]] && lock_owner=$(sed -n 's/^owner=//p' $LOCK_DIR/meta | head -n 1)
    print "INFO: e2e lock held ($lock_owner)"
  else
    print "INFO: e2e lock free"
  fi
  return $fail
}

TARGET_BRANCH=""
TARGET_SHA=""
case "$#:${1:-}" in
  0:) ;;
  1:doctor) doctor; exit $? ;;
  1:down) stop; stop_e2e_db; rm -rf -- "$LOCK_DIR"; print "e2e stack: stopped"; exit 0 ;;
  3:branch)
    TARGET_BRANCH=${2:-}
    TARGET_SHA=${3:-}
    [[ $TARGET_BRANCH =~ '^agent/[0-9a-f]{8}$' && $TARGET_SHA =~ '^[0-9a-f]{40}$' ]] || {
      print -u2 "dùng: e2e-stack.sh [doctor | down | branch agent/<8 hex> <40-char sha>]"; exit 2
    }
    ;;
  *) print -u2 "dùng: e2e-stack.sh [doctor | down | branch agent/<8 hex> <40-char sha>]"; exit 2 ;;
esac

acquire_lock "${TARGET_BRANCH:-origin/main}" || exit 1

git -C $REPO fetch -q origin main || { print -u2 "git fetch hỏng"; exit 1 }
MAIN=$(git -C $REPO rev-parse origin/main)
TARGET=$MAIN
LABEL="origin/main ${MAIN:0:9}"

if [[ -n $TARGET_SHA ]]; then
  /usr/bin/python3 "$GATE_PY" --validate-e2e "$TARGET_BRANCH" "$TARGET_SHA" || exit 2
  [[ "$(git -C $REPO rev-parse "${TARGET_SHA}:pnpm-lock.yaml")" == "$(git -C $REPO rev-parse "${MAIN}:pnpm-lock.yaml")" ]] || {
    print -u2 "lockfile trên nhánh khác origin/main — dừng"; exit 2
  }
  TARGET=$TARGET_SHA
  LABEL="branch $TARGET_BRANCH ${TARGET_SHA:0:9}"
fi

for W in $SRV $TST; do
  [[ -d $W ]] || git -C $REPO worktree add -q --detach $W $TARGET || exit 1
  # Tracked files back to target commit; untracked files (Tester's scenarios under _bot/) stay.
  git -C $W checkout -q --detach -f $TARGET && git -C $W reset -q --hard $TARGET || exit 1
done
git -C $SRV clean -fdq -e node_modules -e .next-e2e -e .turbo

# Tester's Playwright config and fixtures go in scenarios/_botfix, which its sandbox cannot write.
BOT=$TST/apps/e2e/scenarios/_bot
FIX=$TST/apps/e2e/scenarios/_botfix
WSPATH=$(uuidgen | tr A-Z a-z)
[[ -L $BOT || -L $FIX ]] && { print -u2 "_bot/_botfix là symlink — dừng"; exit 1 }
[[ -d $BOT ]] || mkdir $BOT
[[ -L $BOT/.results || -L $BOT/.results/screenshots ]] && { print -u2 "_bot/.results là symlink — dừng"; exit 1 }
mkdir -p $BOT/.results/screenshots || exit 1
rm -rf -- $FIX && mkdir $FIX || exit 1
cp -R $TST/apps/e2e/fixtures $FIX/fixtures && cp $TST/apps/e2e/env.ts $FIX/env.ts || exit 1
cat > $FIX/fixtures/db.ts <<'TS'
// Written by atelier team/bin/e2e-stack.sh for the Tester bot (rewritten on every "up").
// No direct database from the bot's sandbox (raw TCP to :55422): e2e-stack.sh resets the DB to the
// seed before each run, so a run holds ONE task's scenario; check results through the UI, not SQL.
export async function resetData(): Promise<void> {}

export async function query<T extends object>(_text: string, _params: unknown[] = []): Promise<T[]> {
  throw new Error("query(): no direct DB access for the Tester bot — assert through the UI");
}
TS
cat > $FIX/playwright.config.ts <<TS
// Written by atelier team/bin/e2e-stack.sh for the Tester bot (rewritten on every "up").
// The repo's config, but tests come from ../_bot, the app (:3100) and the browser (ws :3111)
// run outside the bot's sandbox, the DB was reset by the script, and results go to ../_bot/.results.
import base from "../../playwright.config";

export default {
  ...base,
  testDir: "../_bot",
  testIgnore: [".results/**"],
  globalSetup: undefined,
  webServer: undefined,
  outputDir: "../_bot/.results/test-results",
  reporter: [
    ["list"],
    ["json", { outputFile: "../_bot/.results/results.json" }],
    ["html", { open: "never", outputFolder: "../_bot/.results/report" }],
  ],
  use: { ...base.use, connectOptions: { wsEndpoint: "ws://127.0.0.1:3111/$WSPATH" } },
};
TS

# Dependencies: lockfile matches origin/main's (verified above in branch mode too).
for W in $SRV $TST; do
  stamp=$W/node_modules/.e2e-lock-$(git -C $W rev-parse HEAD:pnpm-lock.yaml)
  if [[ ! -e $stamp ]]; then
    (cd $W && CI=1 pnpm install --frozen-lockfile --prefer-offline >> $RUN/install.log 2>&1) || { print -u2 "pnpm install hỏng ở $W (xem $RUN/install.log)"; exit 1 }
    rm -f $W/node_modules/.e2e-lock-*(N) && : > $stamp
  fi
done

stop
if ! docker info >/dev/null 2>&1; then
  if command -v kiri >/dev/null 2>&1; then
    kiri start >> $RUN/db.log 2>&1
  elif command -v orbctl >/dev/null 2>&1; then
    orbctl start >> $RUN/db.log 2>&1
  fi
  for i in {1..45}; do docker info >/dev/null 2>&1 && break; sleep 2; done
  docker info >/dev/null 2>&1 || { print -u2 "Docker (Kiri/OrbStack) không lên sau 90s (xem $RUN/db.log)"; exit 1 }
fi
(cd $SRV/apps/e2e && { pnpm -s db:start >> $RUN/db.log 2>&1; pnpm -s db:reset >> $RUN/db.log 2>&1 }) || { print -u2 "reset DB e2e hỏng (xem $RUN/db.log)"; exit 1 }

KEYS=$(cd $SRV/apps/e2e && pnpm -s exec supabase status -o env --workdir . 2>/dev/null)
key() { print -r -- "$KEYS" | sed -n "s/^$1=\"\(.*\)\"\$/\1/p" }
PUB=$(key PUBLISHABLE_KEY) SVC=$(key SECRET_KEY) JWT=$(key JWT_SECRET)
[[ -n $PUB && -n $SVC && -n $JWT ]] || { print -u2 "không đọc được key từ supabase status"; exit 1 }
DB=postgresql://postgres:postgres@127.0.0.1:55422/postgres
SECRET=e2e-auth-secret-not-used-anywhere-else-0000
(cd $SRV/apps/web && CI=1 RAYON_NUM_THREADS=4 TOKIO_WORKER_THREADS=4 PORT=3100 NEXT_DIST_DIR=.next-e2e SUPABASE_DATABASE_URL=$DB SUPABASE_DATABASE_URL_NON_POOLING=$DB \
  NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:55421 NEXT_PUBLIC_SUPABASE_ANON_KEY=$PUB \
  SUPABASE_SERVICE_ROLE_KEY=$SVC \
  SUPABASE_JWT_SECRET=$JWT \
  AUTH_SECRET=$SECRET BETTER_AUTH_SECRET=$SECRET AUTH_COOKIE_PREFIX=better-auth \
  ADMIN_EMAIL_ADDRESS=e2e@vyductan.test \
  RESEND_API_KEY=re_e2e_not_a_real_key \
  nohup pnpm dev > $RUN/app.log 2>&1 & print $! > $RUN/app.pid)

PWCORE=($SRV/node_modules/.pnpm/playwright-core@*/node_modules/playwright-core/index.mjs(N))
[[ ${#PWCORE} -eq 1 ]] || { print -u2 "không tìm được đúng một playwright-core trong $SRV"; exit 1 }
cat > $RUN/browser.sb <<SB
(version 1)
(allow default)
(deny file-read* file-write* (subpath "/Users/vyductan"))
(allow file-read* (literal "/Users/vyductan") (literal "/Users/vyductan/Library") (literal "/Users/vyductan/Library/Caches")
  (literal "/Users/vyductan/Developer") (literal "$SRV") (literal "/Users/vyductan/.vyductan-team"))
(allow file-read* (subpath "/Users/vyductan/Library/Caches/ms-playwright") (subpath "$SRV/node_modules") (subpath "$RUN"))
(deny file-write*)
(allow file-write* (subpath "$RUN/browser-home") (literal "/dev/null") (subpath "/dev/fd") (literal "/dev/dtracehelper"))
(deny network-outbound (remote ip "*:*"))
(allow network-outbound (remote ip "localhost:3100"))
SB
cat > $RUN/browser-server.mjs <<'JS'
import { createHmac } from "node:crypto";

const { chromium } = await import(process.env.PW_CORE);
const hostRules = "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1";
const server = await chromium.launchServer({
  host: "127.0.0.1", port: 3111, wsPath: process.env.WSPATH, headless: true,
  args: [hostRules],
});
const cdpContext = await chromium.launchPersistentContext(process.env.CDP_PROFILE, {
  headless: true,
  viewport: { width: 1280, height: 720 },
  args: ["--remote-debugging-port=3112", "--remote-debugging-address=127.0.0.1", hostRules],
});
const token = "e2e-session-token-tan";
const signature = createHmac("sha256", process.env.E2E_AUTH_SECRET)
  .update(token)
  .digest("base64");
const cookieValue = encodeURIComponent(`${token}.${signature}`);
await cdpContext.addCookies([
  { name: "better-auth.session_token", value: cookieValue, url: "http://localhost:3100", httpOnly: true, sameSite: "Lax" },
  { name: "better-auth.session_token", value: cookieValue, url: "http://127.0.0.1:3100", httpOnly: true, sameSite: "Lax" },
]);
if (cdpContext.pages().length === 0) await cdpContext.newPage();
console.log("Listening");
JS
rm -rf -- $RUN/browser-home $RUN/ab-home && mkdir -p $RUN/browser-home/tmp $RUN/browser-home/cdp-profile $RUN/ab-home/tmp
(HOME=$RUN/browser-home TMPDIR=$RUN/browser-home/tmp CDP_PROFILE=$RUN/browser-home/cdp-profile E2E_AUTH_SECRET=$SECRET WSPATH=$WSPATH PLAYWRIGHT_BROWSERS_PATH=/Users/vyductan/Library/Caches/ms-playwright PW_CORE=${PWCORE[1]} nohup sandbox-exec -f $RUN/browser.sb ${$(command -v node):A} $RUN/browser-server.mjs > $RUN/browser.log 2>&1 & print $! > $RUN/browser.pid)

for i in {1..90}; do
  code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3100/sign-in)
  [[ $code == 200 ]] && grep -q Listening $RUN/browser.log && curl -sf http://127.0.0.1:3112/json/version >/dev/null && { LOCK_HELD=0; print "e2e stack: ready (app :3100, browser ws :3111, cdp :3112 signed-in, DB reset, $LABEL); interactive: vdt-qa-browser.sh; playwright: scenarios/_botfix/playwright.config.ts"; exit 0 }
  sleep 2
done
print -u2 "e2e stack: chưa lên sau 180s (xem $RUN/app.log, $RUN/browser.log)"
exit 1
