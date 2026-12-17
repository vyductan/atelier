# Atelier Dispatcher

Manages the autonomous delivery bot team (`team/`).

## Orca Bot Team (`vyductan` — Active)

The active `vyductan-tasks` loop runs inside Orca (**Bộ A:** `CoS`, `Dev`, `Review`, `QA` [folder `tester`], `Retro`, `Intake`, `Ops`), scheduled daily at `20:00` (`Asia/Ho_Chi_Minh`) with precheck (`triage -> dev/ship -> testing`) plus on-demand `/hand-to-team` handoffs:

- **Multi-repo registry (`team/repos.json`, `team/bin/vdt_repos.py`):** registers every bot-eligible repo (default `vyductan.dev`, plus `design-canvas`, `vn-portfolio`, `vyductan-react`, `antigravity-in-chrome`, `test-lab`, `vscode-excalidraw`, `vscode-md`; `atelier/`, `database/`, and `scripts/` remain permanently excluded) with `base_ref`, `allow_prefix`, `ship_mode` (`github-pr-vercel` | `github-pr` | `local-merge`), `qa_mode` (`vyductan-e2e` | `check-only`), `pnpm_dir`, `has_cargo`, `sibling_links`, `check_steps`, and `post_merge_note`. Tasks target another repo via `Repo: <slug>` and worktree setup via `fresh-worktree.sh [<repo>] <id8>`.
- **Multi-engine roles:** live agent/model assignments come from `team/orca/bin/vdt-status.py` (`~/.orca/bots/*/bot.json`). `CoS` (`grilling` + orchestrator + progress-based rework policy + autonomous Retro approver), `Dev` (TDD implementer in isolated per-task `~/Developer/vyductan-wt/wt-<id8>` worktrees guarded by `pre-push` hook + `vdt_gate.py`), `Review` (2-axis `code-review` + `blast-radius` with per-task `redcheck/<id8>` & `runs/<id8>` + `review-verdict.sh`), `QA` (serialized Kiri Docker E2E via `qa.lock.d` driving interactively via `vdt-qa-browser.sh` over sandboxed CDP `:3112` with Playwright `:3111` fallback + `tester-verdict.sh`, non-blocking on proved pre-existing `origin/main` `Follow-up:` bugs while `CoS` dedupes/files them in Mode 1 & Mode 2; or Mode 1b `check-only` snapshots for non-`vyductan.dev` repos), `Retro` (read-only analyst running workspace `retro` + `writing-for-agents` skills and `team/orca/bin/vdt-retro-sessions.py`), with `CoS` auto-dispatching approved `[auto -> Dev]` proposals directly without creating backlog tasks and filing deduped `[human/session]` tasks as `Triage: ready-for-human`.
- **Install & verify bots:** `PYTHONDONTWRITEBYTECODE=1 python3 team/orca/install-orca.py` (`--check` locally, `--check-souls` in CI) installs derived settings (reading repo paths and sibling links from `team/repos.json`), hooks, skills (`.claude/skills` + multi-engine `skills/` & `.agents/skills`), and `SOUL.md` into `~/.orca/bots/<bot>/`.
- **Team checks:** `pnpm test:dispatcher:team` (`team/bin/check-team.sh`) runs `ruff` (`--target-version py39`), all Python/security tests under `team/bin/` & `team/orca/`, `install-orca.py --check`, and shell syntax checks (`zsh -n`/`bash -n`); `.github/workflows/dispatcher-team.yml` runs `check-team.sh --ci` on CI.
- **Precheck & status:** `team/orca/bin/vdt-precheck.py <triage|dev|testing|all>` gates scheduled runs; `team/orca/bin/vdt-status.py [id8 | --last-report]` prints a read-only summary (schedule, latest `CoS` chat/report, night flags, verdict/countersign queues, `gate.log` tail, open `agent/*` PRs across GitHub repos in `repos.json`, worktree status).
- **Delivery gate (`team/bin/vdt_gate.py`, `vdt-gate.sh`, `vdt-countersign.sh`):** enforces `Review` pass (auto-tagged with `"repo"` from worktree's `--git-common-dir`) + `QA` verdict (`pass`/`cannot`) + `CoS` countersign for modified existing tests, validates `repos.json` allowlist & regular files, then executes `github-pr-vercel` (`vyductan.dev`: PR + 5 CI jobs + squash-merge + Vercel READY watch), `github-pr` (PR + CI + squash-merge), or `local-merge` (detached clean checks + `ff-only` merge into clean local `main` + `post_merge_note`).
- **E2E stack (`team/bin/e2e-stack.sh [doctor|branch|down]`) & interactive browser (`team/bin/vdt-qa-browser.sh`, `vdt_qa_browser.py`):** manages the sandboxed Chromium/Next `:3100/:3111/:3112` stack (pre-authenticated `:3112` CDP for `vdt-qa-browser.sh` + `:3111` Playwright ws fallback) backed by **Kiri** Docker (`~/.kiri/bin/docker`, replacing OrbStack) and serialized across parallel tasks by `~/.vyductan-team/e2e-stack/qa.lock.d`. State/verdict queues live under `~/.vyductan-team/`.
- **Night cutoff & dual-flag sleep (`team/bin/vdt-night.sh`, `team/bin/vdt_night.py`):** scheduled 20:00 `CoS` runs check the `02:00` cutoff before each new task (finishing any in-flight task cleanly) and mark `~/.local/state/vyductan-night/vyductan.json` (`night` rolls over at `12:00` local time) at completion or empty precheck; `~/Developer/g-bots/bl3q/tools/ngu_may.sh` sleeps macOS only once both `vyductan.json` and `bl3q.json` are `true` for the current night.
- **Needs-you Orca items (`team/orca/bin/vdt-bot-item.sh`, `vdt_bot_item.py`):** strict JSON-stdin wrapper allowed by `cos-bash-gate.py` so `CoS` surfaces `Needs you` quick-reply decision items in Orca UI while blocking raw `orca bot item`, remote pairing/environment flags, cross-bot `--for`/`reassign`, and local `--file` attachments (`vyductan.dev` Tasks remains the single backlog).

## OpenMausBot Bridge (legacy / `bl3q`)

**OpenMausBot** runs legacy/`bl3q` bots (`team/`), and this **bridge** hands tasks to them and writes the results back. Spec: the "Atelier Dispatcher" feature task on vyductan.dev (project `vyductan`).

## How work flows

1. You write a task in `todo` whose description has a line `Bot: Dev` (or `Bot: CoS`).
2. Every minute the bridge settles the run in flight, then — only when nothing is in
   flight — sends the oldest such task to that bot (`openmausbot send`, idempotent
   `--send-id`), moves the task to `in-progress` and comments the thread id.
3. When the run ends, the bot's report is quoted on the task:
   - completed → `todo` + `Triage: ready-for-human` (you review, merge, push);
   - failed → `blocked` with the reason; a rate limit also pauses the bridge.
4. A run waiting on an approval card is noted on the task once (after 30 min).
   **The bridge never approves anything.**

Rules: one run at a time (any bot), at most `maxRunsPerDay` runs, only configured
projects and bots, tasks carrying a `Triage:` line are left alone.

**Only list projects that you alone can write to.** Whoever can write a task in a
configured project can put `Bot: Dev` on it and have the bot act on its text. Today
`vyductan` has no member but the owner (checked 2026-11-18); re-check before adding
a member to it or a project to `projects`.

### Split plans (CoS)

For bigger work CoS writes a plan into the parent task (`Plan: proposed`,
`Triage: ready-for-human`, and a ```json block under `## Plan`; format in
`team/souls/cos.md`, rules in `src/plan.ts`). Nothing runs until the line says
`Plan: approved`: you edit it yourself, or CoS sets it after you say yes, which
goes through an approval card (CoS cannot create tasks, and every update is a card;
so is every *read*, see below). An approval counts only for a plan the bridge already saw,
unchanged, as `Plan: proposed` on an earlier tick (hash in state), so a plan can
never be proposed and approved in one write. Then the bridge validates it
(`validatePlan`) and:

- invalid → `Plan: invalid` and a comment listing every problem, nothing created;
- `close` → task archived; `needs-info` → `blocked` + `Triage: needs-info`;
- `split` → one child task per piece, in dependency order: `Bot: <bot>` (or
  `Triage: ready-for-human` for `human` pieces) plus `Depends: <child ids>`; the
  parent becomes `Plan: created`, `in-progress`, with the key → task id list.

Plan text is data: `scope` / `acceptance` are copied into children as a
blockquote, titles and file paths must be one line, and a task carrying the
bridge's "Part of plan in task" marker is never read as a plan. A child with a `Depends:` line waits until every task on it is `completed`. A task
carrying any `Plan:` line is never handed to a bot itself. Kind ↔ bot is checked:
`code` needs a bot with a worktree (Dev), `investigate` one without.

**Allow rules for MCP tools are inert under OpenMausBot.** It runs claude with its
own `--permission-prompt-tool` broker, so the `allow` list in `team/settings/*.json`
does not skip cards (deny rules still bind). Its own "Always allow" only remembers
read tools of MCP servers registered in OpenMausBot's config, not a workspace
`.mcp.json`; CoS's `vyductan-tasks` lives in `.mcp.json`, so each read asks.
Kept that way on purpose (2026-11-18): moving the server into OpenMausBot's
config would need a `toolScope` on every other bot to keep it CoS-only.

Phone notifications (optional `ntfy` in config): a ping when a run starts waiting
on an approval card, when it finishes, and when it is blocked. Only the bot and the
task title are sent. The topic is read from `topicFile` (it is a secret: anyone who
knows it can read the stream).

## Run

No dependencies and no build: Node 26 runs the TypeScript directly.

```sh
node src/main.ts status        # paused?, run in flight, runs today
node src/main.ts pause [why]   # stop handing out work
node src/main.ts resume
node src/main.ts tick          # one tick by hand
node --test test/              # unit tests (fakes, no network)
```

As a service: `atelier-dispatcher` in `~/.atelier/services.yaml`, log
`~/.atelier/logs/atelier-dispatcher.log` (one JSON line per event).

## Files

- `~/.atelier/dispatcher/config.json`: copy of `config.example.json`.
- `~/.atelier/dispatcher/state.json`: runs (finished ones kept 31 days).
- `~/.atelier/openmausbot/secrets/dispatcher-mcp-token`: the bridge's own bot session
  token (`vdt-bot:dispatcher-bridge`), from `pnpm -F web bot-session create` in
  vyductan.dev. Revoke with `bot-session revoke <id>`.
- `team/`: the OpenMausBot team (`openmausbot team apply team/team.yaml --port 28799`).
- `team/settings/<bot>.json`: each bot's hard limits, installed into the bot's cwd as
  `.claude/settings.json` by `team/install-settings.sh` (OpenMausBot runs claude with
  `--setting-sources project`, so these deny rules hold whatever the approval level).
  Edit and review them here, never in place. Path anchors: `~/x` home, `//x` filesystem
  root, and `/x` is relative to the settings file, so a single-slash absolute path
  silently matches nothing. Every bot denies Web, `vm_exec` and credential paths
  (`~/.ssh`, `~/.config`, `~/.claude`, `~/.atelier`, `~/Library`, `.env*`, keys).

Typecheck (borrowing the monorepo's tsc):

```sh
../../node_modules/.bin/tsc --noEmit --strict --target es2024 --module nodenext \
  --moduleResolution nodenext --allowImportingTsExtensions --erasableSyntaxOnly \
  --types node --typeRoots ../../node_modules/@types src/*.ts test/*.ts
```
