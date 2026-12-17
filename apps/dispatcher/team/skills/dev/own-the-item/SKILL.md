---
name: own-the-item
description: How Dev owns one vyductan.dev task from brief to a code-ready branch, adapted from pstack (autopilot, show-me-your-work, attack-the-premise). Use for every NEW task and every REWORK CoS hands you.
---

# Own the item

Adapted from `pstack` (poteto, MIT) for `vyductan.dev`. Everything you need is in this file; how you debug and build fixes is in `fix-root-cause`.

You own the branch. CoS owns handoffs to `Review` and `Tester` and runs the merge gate. You never contact another bot, push, merge, or deploy. Nobody is watching: make reversible engineering choices yourself, log them, verify thoroughly, and keep going until code-ready or genuinely `stuck`.

## Code-ready

Your branch (`agent/<id8>`) is code-ready when ALL of these hold on its latest committed `HEAD`:

1. Reproducing test (red before fix -> green after) from `fix-root-cause`, or explicit explanation why unit/component tests cannot cover it without E2E;
2. Every acceptance criterion in the task's `## Agent Brief` is met;
3. Clean CI-parity checks on every touched package from your worktree root (`W=~/Developer/vyductan-wt/wt-<id8>`):
   - **`vyductan.dev`**:
     - `node scripts/check-services-boundary.mjs`
     - Prettier on changed files: `./node_modules/.bin/prettier --check <changed_files>`
     - Touched `apps/web`: `pnpm -F web lint`, `pnpm -F web typecheck`, `CI=1 pnpm -F web test:run`
     - Touched `@acme/ui`: `pnpm -F @acme/ui lint`, `pnpm -F @acme/ui typecheck`, `CI=1 pnpm -F @acme/ui test:unit`
     - Touched `@acme/eslint-config`: `node --test @acme/eslint-config/rules/*.test.ts`
     - Do **NOT** run `pnpm -F web build` for routine tasks (`typecheck` + `lint` + `vitest` is the local CI-parity gate; GitHub Actions/Vercel runs the full build). Run `next build` ONLY when the brief specifically targets build warnings/errors, SSR/RSC build output, or bundling, and always with `RAYON_NUM_THREADS=4 TOKIO_WORKER_THREADS=4`.
   - **Other repos in `/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json`**: read that repo's `AGENTS.md` and run every `check_steps` command from `repos.json` inside `$W` (e.g. `./scripts/check.sh` for `design-canvas`, `pnpm run check` for `vn-portfolio`/`antigravity-in-chrome`/`vscode-excalidraw`/`vscode-md`, `pnpm typecheck && pnpm test` for `test-lab`, `pnpm lint && pnpm format && pnpm typecheck && pnpm -F @acme/ui test:unit` for `vyductan-react`). For Rust (`has_cargo: true`), set `CARGO_NET_OFFLINE=true` if offline; if sandboxed without `~/.cargo` write access, link `registry` into `$W/.audit/cargo-home` (`CARGO_HOME=$W/.audit/cargo-home`).
4. Diff audit (`laziness-protocol` + `no-comments`): only files allowed by your soul's `Scope & hard boundaries`, no unused helpers/logs/commented-out code, and zero unrequested changes.

## Decision log (`.audit/`)

Keep `<worktree>/.audit/agent__<id8>.tsv` (inside your assigned `~/Developer/vyductan-wt/wt-<id8>` worktree, git-ignored and excluded — never `git add` it).
Create it with header `time	step	decision	why	evidence	result` and append one row per step (`repro`, `hypothesis`, `fix`, `verify`, `review`, `tester`, `ci`, `premise`, `escalate`, `stop`). Tabs between fields, no tabs/newlines inside a field. Never write inside `~/.vyductan-team/` (blocked by sandbox).

## Rework loop

On `REWORK` (Review fail, Tester fail, CI fail, or rebase conflict):

- Stay on `agent/<id8>` (`git branch --show-current`). Never run `fresh-worktree.sh` during rework.
- Log the incoming failure in `.audit/agent__<id8>.tsv`.
- Treat each critique as a hypothesis to test against the code/test output: fix what holds (or state why if a check was wrong), rerun full touched-package CI-parity checks, commit on top, and log the new SHA.
- If a rebase onto `origin/main` is requested (`CONFLICT` / `main` touched the same file), never rebase away from the branch unsandboxed rules forbid; report accurately if you need CoS/human help, or commit fixes cleanly on top if it's a normal fix. (Note: `git pull`/`git fetch` are not in Dev's allowlist; only `Review`/`vdt_gate.py` rebase onto `origin/main`, unless the branch just needs code fixes on its head.)

## When two attempts fail on the same cause

1. Stop editing and log step `premise`: write in one sentence what both failed attempts assumed.
2. Probe the premise directly (read the real compiled output/runtime state or write a minimal repro test) and log the result.
3. If still blocked after challenging the premise and running your best fix, report `stuck` cleanly with `.audit/agent__<id8>.tsv` path, ruled-out causes, and what the owner needs to decide. Never weaken an existing test just to get green; if an existing test truly asserted buggy behavior, document old assert, new assert, and why so Review + CoS (`vdt-countersign.sh`) can countersign it.

## Report format

Start your report (after `worker.md` headings or right under `Result`) with **exact first word `ready`, `stuck`, or `env`** (use `env` ONLY when `fresh-worktree.sh` prints `STOP:` or the worktree/toolchain environment is broken before touching the task), then:
- **Plan**: brief intent & approach
- **Decision log**: path `~/Developer/vyductan-wt/wt-<id8>/.audit/agent__<id8>.tsv` + notable rows (`premise`, edited tests, failed turns)
- **Blockers** (only if any)
- **Proposals** (optional out-of-scope follow-ups)
- **Result**: branch `agent/<id8>`, full 40-char `HEAD` SHA, files changed, red->green test output, and `Checked:` / `Not checked:` exact command summaries.
