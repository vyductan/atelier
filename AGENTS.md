# Atelier

Standalone pnpm + Turborepo repository for **Atelier Desktop** (`apps/atelier-desktop`, Tauri + React) and `@acme/*` packages. Active development branch is `dev` (separate git repository from the parent workspace).

## Build & Install (macOS)

- Install release app: `pnpm app:install` (or `pnpm --dir apps/atelier app:install` from the parent workspace) — runs checks/tests, builds `Atelier.app`, replaces `/Applications/Atelier.app`, signs with `dev.vyductan.atelier` to preserve Full Disk Access, verifies, and launches (flags: `--skip-tests` when checks already passed, `--no-open`).

## Tests & Checks

- Vitest: `pnpm test:space-lens`, `pnpm test:skills-manager`, `pnpm test:services` (`vitest.config.ts` scopes to `apps/atelier-desktop/src/` and excludes `.worktrees/**`).
- Dispatcher: `pnpm test:dispatcher` (`apps/dispatcher/test/*.test.ts`).
- ESLint & Prettier: `pnpm --dir apps/atelier-desktop lint`, `pnpm --dir apps/atelier-desktop typecheck`, `pnpm format`. `.githooks/pre-commit` (`core.hooksPath=.githooks`) checks staged TS/TSX with Prettier + ESLint and staged Rust with `pnpm lint:rust`.
- Rust: `pnpm test:rust` (`--lib`) and `pnpm lint:rust` (`--lib --bin atelier-desktop`). When running a filtered Rust test, pass `--lib` (`cargo test --lib --manifest-path apps/atelier-desktop/src-tauri/Cargo.toml <filter>`) so Cargo does not compile and run duplicate tests on `src/main.rs`.

## Conventions & Pointers

- `pnpm-workspace.yaml`: check package overrides (e.g., `@radix-ui/react-focus-scope`) when upgrading `@acme/ui` dependencies triggers missing-export errors.
- Feature docs (read before touching these areas):
  - Skills Manager architecture, `~/.agents` / `~/.claude` / `~/.gemini` contracts, and macOS path gotchas: [docs/features/skills-manager.md](docs/features/skills-manager.md)
  - Space Lens Auto-Clean LaunchAgent & live leftover inspection: [docs/features/space-lens.md](docs/features/space-lens.md)
  - App layout & commands: [apps/atelier-desktop/README.md](apps/atelier-desktop/README.md), [GLOSSARY.md](GLOSSARY.md), [docs/adr/](docs/adr/)
