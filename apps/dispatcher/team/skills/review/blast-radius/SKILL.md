---
name: blast-radius
description: Verification and CI-parity checks for every Review pass across repos registered in team/repos.json: prove new/changed tests fail on base_ref, audit existing test edits for weakening, check callers and repo invariants, and run CI-parity checks in Review's sandbox.
---

# Blast radius and CI parity

Adapted from `pstack` (poteto, MIT): `blast-radius`, `prove-it-works`, and `test-behavior-not-implementation`.

Dev's report is a claim, not proof. Look up the task's repo in `/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json` (`vyductan.dev` default) for `base_ref`, `allow_prefix`, `forbidden_regex`, `test_file_regex`, `pnpm_dir`, `has_cargo`, `sibling_links`, and `check_steps`. Run every check yourself on the pinned `HEAD` SHA inside the task's assigned worktree `W` (typically `~/Developer/vyductan-wt/wt-<id8>`, fallback `~/Developer/vyductan-agent` if legacy), keeping per-task temp state isolated by `<id8>`.

## 1. New tests must be red on `<base_ref>`

List added/modified test files (`<base_ref>` is `origin/main` or `main` from `repos.json`):
`git -C "$W" diff --name-only --diff-filter=AM <base_ref>...HEAD` (filter against the repo's `test_file_regex`).

If any test file was added or modified:
1. Prepare an isolated copy of `<base_ref>` in your per-task writable temp folder:
   ```bash
   W=~/Developer/vyductan-wt/wt-<id8>
   R=~/.vyductan-team/review/redcheck/<id8>
   RUN=~/.vyductan-team/review/runs/<id8>
   rm -rf "$R" && mkdir -p "$R/wt" "$RUN"
   git -C "$W" archive <base_ref> | tar -x -C "$R/wt"
   ```
   - For **`vyductan.dev`**: link `$W/node_modules`, `$W/@acme/ui/node_modules`, and `$W/apps/web/node_modules/@acme/*` into `$R/wt/...` (same monorepo workspace links as before).
   - For **other repos**: link `$W/node_modules` (or `$W/web/node_modules` when `pnpm_dir="web"`) into `$R/wt/...`, link each `<sib>` in `sibling_links` from `~/Developer/vyductan/apps/<sib>` to `$R/<sib>`, and if `has_cargo: true`, prepare `$RUN/cargo-home` (`ln -sfn ~/.cargo/registry "$RUN/cargo-home/registry"`) + `CARGO_TARGET_DIR="$RUN/cargo-target"` + `CARGO_NET_OFFLINE=true`.
2. Overlay each added/modified test file from `HEAD` (`git -C "$W" show HEAD:<file> > "$R/wt/<file>"`).
3. Run the repo's targeted test command inside `$R/wt` (e.g. Vitest for `vyductan.dev`/`vscode-excalidraw`/`vyductan-react`, `node --test` for `vn-portfolio`/`test-lab`/`antigravity-in-chrome`/`vscode-md`, or `cargo test --offline` after `web/` build for `design-canvas`), saving output to `$RUN/red-on-base.txt`.
4. Confirm it **fails** on `<base_ref>` for the stated bug/requirement. If it passes on `<base_ref>` without a valid explanation, `VERDICT: fail`.
5. Remove `$R` cleanly (`rm -rf "$R"`).

## 2. Audit modified/deleted existing tests (anti-weakening)

Run `git -C "$W" diff --name-status <base_ref>...HEAD`.
For every test file matching `test_file_regex` (`apps/web/tests/**`, `*.test.*`, `*.spec.*`, `^test/`, `tests/*.rs`, `*_test.rs`) with status `M` or `D`:
- Read its full diff.
- Write out: file path, old assert, new assert, and whether the old assert genuinely expected buggy behavior.
- Reject (`VERDICT: fail`) if an assertion was dropped, relaxed, or shifted to fit broken output!
- Note: `vdt_gate.py` skips CoS countersigning when a modified test has 0 deleted lines and no test-loosening constructs (`vi.mock`, `vi.doMock`, `vi.stubEnv`, `vi.stubGlobal`, `beforeEach`, `beforeAll`, `afterEach`, `afterAll`, `.skip`, `.only`, `.todo`). If any line was removed or any loosening construct was added legitimately, include a `Test edits (CoS countersign needed):` summary in your reply so CoS can countersign with `vdt-countersign.sh`.

## 3. Callers & repo invariants

For each changed export, component, or state helper:
- Search callers across the repo's source directories in `$W` (and read-only `sibling_links` if applicable).
- Verify hard rules:
  - Allowlist only: strictly inside the repo's `allow_prefix` from `repos.json`; zero symlinks (`120000`), zero `.claude/`, `.git/`, `.github/`, `.env*`, migrations, configs (`*.config.*`, `tsconfig*.json`), manifests/lockfiles (`package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `Cargo.toml`, `Cargo.lock`), and zero repo `forbidden_regex` matches (`@acme/ui/src/shadcn/`, `web/dist/`, `middleware`/`proxy`/`instrumentation`).
  - For `vyductan.dev`: no `history.state` spread/reuse (`acme-nextjs/no-nextjs-history-state-reuse`), `@acme/ui` controls handle `null` under `<Field>`, Container guards use `isContainerType()`, `src/services/` cores stay pure (no direct DB/Next imports).
  - For other repos: verify every invariant listed in that repo's `AGENTS.md`.

## 4. Full CI-parity checks (keep logs/caches inside Review's per-task writable dir)

Your sandbox forbids writes to worktree `.cache`, `dist/`, `web/dist/`, or `~/.cargo` dirs, so keep caches off or under `~/.vyductan-team/review/runs/<id8>`:
- **`vyductan.dev`**:
  ```bash
  W=~/Developer/vyductan-wt/wt-<id8>
  RUN=~/.vyductan-team/review/runs/<id8>
  mkdir -p "$RUN"
  cd "$W" && node scripts/check-services-boundary.mjs > "$RUN/boundaries.txt" 2>&1
  cd "$W" && ./node_modules/.bin/prettier --check <space-separated changed files> > "$RUN/prettier.txt" 2>&1
  ```
  - Touched `apps/web/`: `eslint --no-cache --flag unstable_native_nodejs_ts_config <changed files>`, `tsc --noEmit --incremental false`, `CI=1 vitest run`.
  - Touched `@acme/ui/`: `eslint --no-cache --flag unstable_native_nodejs_ts_config <changed files>`, `tsc -p tsconfig.typecheck.json --noEmit --emitDeclarationOnly false --incremental false`, `CI=1 vitest run --project unit`.
- **Other repos in `repos.json`**:
  Export a clean writable snapshot of `HEAD` to `$RUN/snap/wt` (`rm -rf "$RUN/snap" && mkdir -p "$RUN/snap/wt" && git -C "$W" archive HEAD | tar -x -C "$RUN/snap/wt"`), link read-only `node_modules` (e.g. `ln -s "$W/node_modules" "$RUN/snap/wt/node_modules"` or `$W/web/node_modules` -> `$RUN/snap/wt/web/node_modules`) and any `sibling_links` (`ln -s ~/Developer/vyductan/apps/<sib> "$RUN/snap/<sib>"`), set `CARGO_HOME="$RUN/cargo-home"` (`registry` -> `~/.cargo/registry`) + `CARGO_TARGET_DIR="$RUN/cargo-target"` + `CARGO_NET_OFFLINE=true` if `has_cargo: true`, run every `check_steps` command from `repos.json` inside `$RUN/snap/wt` (logging to `$RUN/checks.txt`), then clean up `$RUN/snap` (`rm -rf "$RUN/snap"`).

`<base_ref>` CI is expected green; any check failure in your repo/touched package is `VERDICT: fail` (unless it strictly failed due to a sandbox write block outside `node_modules` — state exact blocked path if so).
