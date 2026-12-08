# atelier-desktop

Tauri + React desktop app for managing Claude Code sessions, `@acme` workspace sync, local services/skills, and Space Lens disk cleanup.

## UI Components

- Shared primitives live in `../../@acme/ui/src/components/`. Import from `@acme/ui/components/*` (`@acme/ui/shadcn/*` direct imports are blocked by ESLint).
- See `../AGENTS.md` for macOS `app:install` signing, test commands, and LaunchAgent paths, and `README.md` for directory structure.
