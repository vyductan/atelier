---
name: install-deps
description: Install the vyductan.dev workspace dependencies (node_modules) in Dev's worktree before running a typecheck, lint or tests. Use at the start of every review, before any pnpm/vitest/tsc command.
---

# Install dependencies in Dev's worktree

Your sandbox lets this work, and only this way: the npm registry (plus `cdn.sheetjs.com`, one tarball in the lockfile) is reachable, the worktree's `node_modules` folders are writable, and pnpm keeps its store, cache and state in `~/.vyductan-team/review/pnpm`. The owner's own pnpm store under `~/Library` is off limits on purpose: an install script from a bot-written lockfile must not be able to touch it.

1. Check `pnpm_dir` and `has_cargo` for the target repo in `/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json` (`vyductan.dev` -> `pnpm_dir="."`; `design-canvas` -> `pnpm_dir="web"`, `has_cargo=true`).
2. Install exactly what the branch's lockfile says, inside `<worktree>/<pnpm_dir>` (`W=~/Developer/vyductan-wt/wt-<id8>`, or `$W` directly when `pnpm_dir="."`), with output kept in a per-task file under your runs folder:

   ```bash
   W=~/Developer/vyductan-wt/wt-<id8>; P=~/.vyductan-team/review/pnpm; RUN=~/.vyductan-team/review/runs/<id8>
   mkdir -p "$RUN"
   cd "$W" && CI=1 pnpm_config_store_dir=$P/store \
     XDG_CACHE_HOME=$P/cache XDG_STATE_HOME=$P/state XDG_DATA_HOME=$P/data \
     pnpm install --frozen-lockfile --prefer-offline --store-dir $P/store > "$RUN/install.txt" 2>&1; echo "exit $?"
   tail -20 "$RUN/install.txt"
   ```
   (For `pnpm_dir="web"`, `cd "$W/web"` instead of `$W`.)

   The first install fills the store and takes a while; later ones reuse it and take seconds when nothing changed. Never point `--store-dir` or `pnpm_config_store_dir` inside `$W` (e.g. `$W/.pnpm-store`), because writing `.pnpm-store/` inside the worktree dirties git and blocks `fresh-worktree.sh` on the next task.
3. Never drop `--frozen-lockfile`, never run `pnpm add`, `pnpm update` or `pnpm install` without it, and never edit `package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `Cargo.toml`, or `Cargo.lock`: you check Dev's dependencies, you do not change them.
4. For Rust repos (`has_cargo: true`, e.g. `design-canvas`): never write to `~/.cargo` (blocked in sandbox). Create `$RUN/cargo-home` with a read-only symlink to `~/.cargo/registry` (`mkdir -p "$RUN/cargo-home" "$RUN/cargo-target" && ln -sfn ~/.cargo/registry "$RUN/cargo-home/registry"`) and run Cargo commands with `CARGO_HOME="$RUN/cargo-home" CARGO_TARGET_DIR="$RUN/cargo-target" CARGO_NET_OFFLINE=true`.
5. If the install fails, quote the error's last lines, say "could not install", and judge from the code. A failed install is not by itself a fail: a lockfile out of date with `package.json` is (Dev broke the install), a network or sandbox error is not.
6. Then run the narrowest checks as usual. If one still fails on a blocked write (a cache or build info file outside `node_modules`), say which path it was blocked on: that is "could not run", not a fail.
