# Atelier

Standalone pnpm + Turborepo repository for **Atelier Desktop** (`apps/atelier-desktop`, Tauri + React) and its shared `@acme/*` workspace packages.

## Build & Install (macOS)

- Install release app: `pnpm --dir apps/atelier-desktop app:install` (runs `test:space-lens` + `test:rust`, builds `Atelier.app`, quits running instance, copies to `/Applications/Atelier.app`, signs with fixed `Apple Development` identity `dev.vyductan.atelier` to preserve macOS Full Disk Access, verifies, and launches; flags: `--skip-tests`, `--no-open`).
- Auto-clean scheduler: `~/Library/LaunchAgents/com.vyductan.spacelens.autoclean.plist` invokes `/Applications/Atelier.app/Contents/MacOS/atelier-desktop --auto-clean` — keep the `/Applications/Atelier.app` bundle path stable.

## Tests & Checks

- Space Lens Vitest: `pnpm test:space-lens` (`vitest.config.ts` scopes to `apps/atelier-desktop/src/` and excludes `.worktrees/**`).
- Rust suite: `pnpm test:rust` (`cargo test --lib --quiet`) and `pnpm lint:rust` (`cargo clippy --lib -- -D warnings`) on `apps/atelier-desktop/src-tauri/Cargo.toml`.
- Live macOS leftover / vendor inspection: `STANDALONE_ONLY=1 LEFTOVER_FILTER=a,b APP_FILES_PATH=/Applications/<App>.app cargo test --lib --manifest-path apps/atelier-desktop/src-tauri/Cargo.toml inspect_live_leftovers -- --ignored --nocapture` (`DUMP_VENDORS=1` dumps installed apps grouped by vendor).

## Gotchas & Pointers

- `@acme/ui` dialogs: use `@acme/ui/components/modal`; direct `@acme/ui/shadcn/*` imports fail ESLint (`no-restricted-imports`).
- `pnpm-workspace.yaml`: check package overrides (e.g., `@radix-ui/react-focus-scope`) when upgrading `@acme/ui` dependencies triggers missing-export errors.
- References: [apps/atelier-desktop/README.md](apps/atelier-desktop/README.md) (layout & dev commands), [GLOSSARY.md](GLOSSARY.md) (domain terms), [docs/adr/](docs/adr/) (ADRs).
