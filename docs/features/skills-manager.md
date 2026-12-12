# Skills Manager Reference

## 4-Layer Architecture

1. **Rust backend** (`apps/atelier-desktop/src-tauri/src/features/skills/`):
   - `workspaces.rs`: `SkillScope` (`Global(PathBuf)` vs `Workspace(PathBuf)`), workspace registry (`~/.atelier/skill-workspaces.json`) with first-run discovery under `~/Developer`, and `move_skill_scope` (tracked reinstall + cleanup or untracked copy/symlink move).
   - `commands.rs`: scope-aware `skills` CLI listing/search/install/uninstall (`--global` for Global, `current_dir(ws)` for Workspace; also removes disabled skills in `.agents/skills-disabled` and parked symlinks directly) plus linked marketplace source inference (`<plugin>@<marketplace> (linked)`).
   - `disable.rs`: scope-aware `All Agents` toggle (`disable_skill`, `enable_skill`, `list_disabled_skills`).
   - `agent_toggle.rs`: scope-aware per-agent enable/disable + `unpark_all_agents` (`get_skill_agent_states`, `set_skill_for_agent`); keeps `claude-code` column visible in workspace mode for plugin overrides.
   - `symlinks.rs`: scope-aware symlink discovery across hidden directories in `~` or `<ws>`, plus `validate_symlink_path_in_scope` (`get_skill_symlinks`, `reveal_skill_symlink`).
   - `plugins.rs`: Global scans Claude Code plugins, Antigravity user plugins, and Antigravity built-in skills; Workspace scans Claude Code plugins merging `~/.claude/settings.json` with `<ws>/.claude/settings.json` (`enabledPlugins`) and toggles/clears overrides atomically (`get_plugin_skills`, `set_plugin_enabled`, `clear_plugin_workspace_override`).
   - `content.rs`, `meta.rs`, `usage.rs`, `updates.rs`, `changes.rs`: drawer files (`AGENT_DIRS` security allowlist across `~` and registered workspaces + `<ws>/docs/agents`), front-matter, session history counts, scope-aware upstream update checks (`skills check --global` / `--project`, skipping scopes without tracked `skills-lock.json` entries), and per-scope file diffs (`~/.atelier/skills` vs `~/.atelier/skills/workspaces/<slug>`).
2. **Tauri IPC wrappers**: `apps/atelier-desktop/src/lib/tauri.ts`.
3. **Client aggregation**: `apps/atelier-desktop/src/lib/skills-client.ts` merges `skills ls`, `skills-disabled`, per-agent parked entries, and plugin items into `InstalledSkill[]` for the active scope.
4. **UI (`apps/atelier-desktop/src/features/skills-manager/`)**:
   - `skills-manager-panel.tsx`: Scope Switcher bar (`Global (~)` + registered workspaces + folder picker) persisted via `localStorage`, cross-scope `Update all scopes` action, My Skills / Discover tabs, manual disk reload (no automatic reload on window focus), move, batch uninstall & plugin override handlers.
   - `installed-skills-table.tsx` + `plugin-groups.ts` + `workspace-scope.ts`: collapsible Inherited from Global strip + overlap badges (`shadows global`), row/group Move & Uninstall controls (disabled store skills remain uninstallable), workspace plugin `override` + `Reset`, sortable matrix, nested 2-level Marketplace → Plugin → Skill sections, mixed `All Agents` switch state.
   - `skill-content-drawer.tsx`, `skill-symlinks-view.tsx`, `skill-changes-view.tsx`: file viewer, symlink inspector, scope-aware update diffs.

## External Filesystem & CLI Contracts

- **Global skills.sh store**: `~/.agents/skills/<name>` and `~/.agents/.skill-lock.json` (`skillFolderHash`).
- **Workspace skills.sh store**: `<ws>/.agents/skills/<name>` and `<ws>/skills-lock.json` (`computedHash`).
- **Workspace registry**: `~/.atelier/skill-workspaces.json` (auto-seeded on first `list_skill_workspaces` call by scanning `~/Developer` depth 1–2 for dirs with non-empty `.agents/skills` or `skills-lock.json`; stops descending at matching Home Repos).
- **Globally / workspace disabled store**: `<scope>/.agents/skills-disabled/<name>` + `<scope>/.agents/skills-disabled/.skill-lock.json` (holds moved lock entry under `skills` and removed symlink specs under `links.<name>`).
- **Per-agent parking**: `<skills_dir>-disabled/<name>` beside each canonical agent dir (`~/.claude/skills-disabled`, `~/.gemini/config/skills-disabled`, `~/.gemini/antigravity-ide/skills-disabled`, `<ws>/.claude/skills-disabled`).
  - Note: `~/.gemini/antigravity/skills` is itself a directory symlink to `~/.gemini/config/skills` — canonicalize before computing the sibling `-disabled` path and deduplicate discovered dirs by canonical path.
- **All Agents toggle semantics**:
  - Turning off moves `<scope>/.agents/skills/<name>` → `skills-disabled`, removes pointing symlinks, and saves them in `.skill-lock.json` `links`.
  - Turning on restores from `skills-disabled` + saved symlinks **and** calls `unpark_all_agents` so per-agent parked entries (e.g. `~/.claude/skills-disabled/<name>`) are also restored. If a skill already lives in `.agents/skills` but one or more agents are parked, the UI shows `mixed` and clicking `All Agents` unparks those agents.
- **Claude Code plugins**: `~/.claude/plugins/installed_plugins.json` + `~/.claude/settings.json`; toggled globally via `claude plugin enable|disable`, or per-workspace by updating `enabledPlugins` in `<ws>/.claude/settings.json` while preserving all existing keys.
- **Antigravity user plugins**: `~/.gemini/config/plugins/<plugin>/` + `~/.gemini/config/config.json` (`plugins.<name>.enabled`, `installedFrom.marketplace`, `installProvenance.installedAt`) + `import_manifest.json`.
  - Wrapper folders (e.g. `vyductan-cmd-mop` vs `mop`) deduplicate by preferring the folder matching front-matter `name`.
  - Hooks support both Claude format and named-group format (`dak/hooks.json`); MCP configs check `mcp.json`, `mcp_config.json`, `.mcp.json`.
  - Toggled globally via `agy plugin enable|disable <plugin>` (`~/.local/bin/agy` fallback `agy`).
- **Antigravity built-in skills**: `~/.gemini/antigravity/builtin/skills/*/SKILL.md` — exposed read-only (`plugin: "builtin"`, `marketplace: "antigravity"`, `readOnly: true`) in Global scope.

## Gotchas

- **macOS `/var` vs `/private/var`**: `std::env::temp_dir()` starts with `/var/folders` while `fs::canonicalize` returns `/private/var/folders`. Strip both `$HOME` and `canonicalize($HOME)` in path-display helpers (`symlinks.rs`, `workspaces.rs`) so unit tests pass.
- **Home directory scans**: Only inspect `~/.*` (or `<ws>/.*`) at depth 1–2 for `skills` / `skills-disabled` rather than recursing into `~`; `workspaces.rs` only runs depth 1–2 discovery under `~/Developer` on first run when `~/.atelier/skill-workspaces.json` is absent.
- **`skills` CLI scope quirks**: `skills check` / `skills update` without `--project` silently fall back to Global when a workspace lacks `skills-lock.json` (e.g. `g-bots`), so workspace calls always pass `--project` and short-circuit on missing/empty lockfiles; `skills rm` only sees active skills and ignores `.agents/skills-disabled/`.
