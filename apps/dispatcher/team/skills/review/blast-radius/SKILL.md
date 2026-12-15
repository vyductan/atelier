---
name: blast-radius
description: Verification and CI-parity checks for every Review pass on vyductan.dev: prove new/changed tests fail on origin/main, audit existing test edits for weakening, check callers and repo invariants, and run CI-parity checks in Review's sandbox.
---

# Blast radius and CI parity

Adapted from `pstack` (poteto, MIT): `blast-radius`, `prove-it-works`, and `test-behavior-not-implementation`.

Dev's report is a claim, not proof. Run every check yourself on the pinned `HEAD` SHA inside the task's assigned worktree `W` (typically `~/Developer/vyductan-wt/wt-<id8>`, fallback `~/Developer/vyductan-agent` if legacy), keeping per-task temp state isolated by `<id8>`.

## 1. New tests must be red on `origin/main`

List added/modified test files:
`git -C "$W" diff --name-only --diff-filter=AM origin/main...HEAD -- 'apps/web/tests/**' '@acme/ui/src/**'`

If any `.test.` / `.spec.` file was added or modified:
1. Prepare an isolated copy of `origin/main` in your per-task writable temp folder:
   ```bash
   W=~/Developer/vyductan-wt/wt-<id8>
   R=~/.vyductan-team/review/redcheck/<id8>
   RUN=~/.vyductan-team/review/runs/<id8>
   rm -rf "$R" && mkdir -p "$R" "$RUN"
   git -C "$W" archive origin/main | tar -x -C "$R"
   ln -s "$W/node_modules" "$R/node_modules"
   ln -s "$W/@acme/ui/node_modules" "$R/@acme/ui/node_modules"
   mkdir -p "$R/apps/web/node_modules/@acme"
   for p in "$W/apps/web/node_modules/"*; do
     [ "$(basename "$p")" = "@acme" ] || ln -s "$p" "$R/apps/web/node_modules/"
   done
   for p in "$W/apps/web/node_modules/@acme/"*; do
     b=$(basename "$p")
     if [ -d "$R/@acme/$b" ]; then ln -s "$R/@acme/$b" "$R/apps/web/node_modules/@acme/$b"; else ln -s "$p" "$R/apps/web/node_modules/@acme/$b"; fi
   done
   ```
2. Overlay each added/modified test file from `HEAD` (`git -C "$W" show HEAD:<file> > "$R/<file>"`).
3. Run Vitest inside `$R` (e.g. `cd "$R/apps/web" && CI=1 ./node_modules/.bin/vitest run tests/<file>` or `$R/@acme/ui` with `--project unit`), saving output to `$RUN/red-on-main.txt`.
4. Confirm it **fails** on `origin/main` for the stated bug/requirement. If it passes on `origin/main` without a valid explanation, `VERDICT: fail`.
5. Remove `$R` cleanly (`rm -rf "$R"`).

## 2. Audit modified/deleted existing tests (anti-weakening)

Run `git -C "$W" diff --name-status origin/main...HEAD`.
For every test file (`apps/web/tests/**` or `*.test.*` / `*.spec.*`) with status `M` or `D`:
- Read its full diff.
- Write out: file path, old assert, new assert, and whether the old assert genuinely expected buggy behavior.
- Reject (`VERDICT: fail`) if an assertion was dropped, relaxed, or shifted to fit broken output!
- Note: `vdt_gate.py` skips CoS countersigning when a modified test has 0 deleted lines and no test-loosening constructs (`vi.mock`, `vi.doMock`, `vi.stubEnv`, `vi.stubGlobal`, `beforeEach`, `beforeAll`, `afterEach`, `afterAll`, `.skip`, `.only`, `.todo`). If any line was removed or any loosening construct was added legitimately, include a `Test edits (CoS countersign needed):` summary in your reply so CoS can countersign with `vdt-countersign.sh`.

## 3. Callers & repo invariants

For each changed export, component, or state helper:
- Search callers across `$W/apps/web/src` and `@acme/ui/src`.
- Verify hard rules:
  - Allowlist only: `apps/web/src/`, `apps/web/tests/`, `@acme/ui/src/`, `docs/`; zero symlinks (`120000`), zero `@acme/ui/src/shadcn/`, `.claude/`, `.env*`, migrations, configs (`*.config.*`, `tsconfig*.json`).
  - No `history.state` spread/reuse (`acme-nextjs/no-nextjs-history-state-reuse`), `@acme/ui` controls handle `null` under `<Field>`, Container guards use `isContainerType()`, `src/services/` cores stay pure (no direct DB/Next imports).

## 4. Full CI-parity checks (keep logs/caches inside Review's per-task writable dir)

Your sandbox forbids writes to worktree `.cache` dirs, so keep caches off or in `~/.vyductan-team/review/runs/<id8>`:
```bash
W=~/Developer/vyductan-wt/wt-<id8>
RUN=~/.vyductan-team/review/runs/<id8>
mkdir -p "$RUN"
cd "$W" && node scripts/check-services-boundary.mjs > "$RUN/boundaries.txt" 2>&1
cd "$W" && ./node_modules/.bin/prettier --check <space-separated changed files> > "$RUN/prettier.txt" 2>&1
```
Then for each touched package:
- If `apps/web/` was touched:
  - `cd "$W/apps/web" && ../../node_modules/.bin/eslint --no-cache --flag unstable_native_nodejs_ts_config <changed files in apps/web> > "$RUN/web-eslint.txt" 2>&1` (and full `eslint --no-cache` if shared types changed)
  - `cd "$W/apps/web" && ../../node_modules/.bin/tsc --noEmit --incremental false > "$RUN/web-tsc.txt" 2>&1`
  - `cd "$W/apps/web" && CI=1 ../../node_modules/.bin/vitest run > "$RUN/web-vitest.txt" 2>&1`
- If `@acme/ui/` was touched:
  - `cd "$W/@acme/ui" && ../../node_modules/.bin/eslint --no-cache --flag unstable_native_nodejs_ts_config <changed files in @acme/ui> > "$RUN/ui-eslint.txt" 2>&1`
  - `cd "$W/@acme/ui" && ../../node_modules/.bin/tsc -p tsconfig.typecheck.json --noEmit --emitDeclarationOnly false --incremental false > "$RUN/ui-tsc.txt" 2>&1`
  - `cd "$W/@acme/ui" && CI=1 ../../node_modules/.bin/vitest run --project unit > "$RUN/ui-vitest.txt" 2>&1`

`origin/main` CI is expected green; any check failure in your touched package is `VERDICT: fail` (unless it strictly failed due to a sandbox write block outside `node_modules` — state exact blocked path if so).
