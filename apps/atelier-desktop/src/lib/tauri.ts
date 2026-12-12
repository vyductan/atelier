import { invoke } from "@tauri-apps/api/core";

import type { SkillUsageReport } from "./skills-client";
import type {
  ClaudeContextWindowValue,
  ClaudeModelOptions,
  PrimaryRemoteStatus,
  ProjectInfo,
  RepoMetadata,
  RsyncConflictExecutionRequest,
  SessionEntry,
  SessionIndex,
  SyncChangeType,
  SyncConflictDetail,
  SyncDirection,
  SyncPreviewResult,
  SyncProfile,
  SyncStatusResult,
} from "./types";

// Check if we're running in Tauri context
const isTauri = () => {
  return (
    globalThis.window !== undefined &&
    "__TAURI_INTERNALS__" in globalThis.window
  );
};

// Helper to ensure Tauri context
function ensureTauri() {
  if (!isTauri()) {
    throw new Error(
      "Not running in Tauri context. Please run 'pnpm atelier:dev' instead of 'pnpm dev'",
    );
  }
}

// Tauri command wrappers with type safety

export async function updateWorkspacePath(
  escapedPath: string,
  newPath: string,
): Promise<ProjectInfo[]> {
  ensureTauri();
  return await invoke<ProjectInfo[]>("update_workspace_path", {
    escapedPath,
    newPath,
  });
}

export async function listProjects(): Promise<ProjectInfo[]> {
  ensureTauri();
  return await invoke<ProjectInfo[]>("list_projects");
}

export interface GetProjectSessionsOptions {
  includeSidechains?: boolean;
  includeUnindexed?: boolean;
}

export async function getProjectSessions(
  escapedPath: string,
  options?: GetProjectSessionsOptions,
): Promise<SessionIndex> {
  ensureTauri();
  return await invoke<SessionIndex>("get_project_sessions", {
    escapedPath,
    includeSidechains: options?.includeSidechains,
    includeUnindexed: options?.includeUnindexed,
  });
}

export async function deleteSession(
  sessionId: string,
  escapedPath: string,
  permanent: boolean,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("delete_session", {
    sessionId,
    escapedPath,
    permanent,
  });
}

export interface UpdateSessionModelMetadataInput {
  escapedPath: string;
  sessionId: string;
  claudeModel: string | null;
  claudeModelOptions: ClaudeModelOptions | null;
  claudeContextWindow: ClaudeContextWindowValue | null;
}

export async function updateSessionModelMetadata(
  input: UpdateSessionModelMetadataInput,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("update_session_model_metadata", {
    escapedPath: input.escapedPath,
    sessionId: input.sessionId,
    claudeModel: input.claudeModel,
    claudeModelOptions: input.claudeModelOptions,
    claudeContextWindow: input.claudeContextWindow,
  });
}

export async function searchSessions(
  escapedPath: string,
  query: string,
): Promise<SessionEntry[]> {
  ensureTauri();
  return await invoke<SessionEntry[]>("search_sessions", {
    escapedPath,
    query,
  });
}

export async function moveToTrash(filePath: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("move_to_trash", { filePath });
}

export async function ensureDirectory(path: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("ensure_directory", { path });
}

export async function readSessionMessages(sessionPath: string): Promise<
  Array<{
    role: string;
    content: unknown;
    isMeta?: boolean;
    isCompactSummary?: boolean;
    isVisibleInTranscriptOnly?: boolean;
  }>
> {
  ensureTauri();
  return await invoke("read_session_messages", { sessionPath });
}

export async function previewSyncChanges(
  src: string,
  dest: string,
  direction: SyncDirection,
): Promise<SyncPreviewResult> {
  ensureTauri();
  return await invoke<SyncPreviewResult>("preview_sync_changes", {
    src,
    dest,
    direction,
  });
}

export async function previewSyncFileDiff(
  src: string,
  dest: string,
  relativePath: string,
  changeType: SyncChangeType,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("preview_sync_file_diff", {
    src,
    dest,
    relativePath,
    changeType,
  });
}

export async function getSyncConflictDetail(
  src: string,
  dest: string,
  relativePath: string,
  direction: SyncDirection,
): Promise<SyncConflictDetail> {
  ensureTauri();
  return await invoke<SyncConflictDetail>("get_sync_conflict_detail", {
    src,
    dest,
    relativePath,
    direction,
  });
}

export async function executeRsyncSync(
  src: string,
  dest: string,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("execute_rsync_sync", { src, dest });
}

export async function executeRsyncConflictResolutions(
  request: RsyncConflictExecutionRequest,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("execute_rsync_conflict_resolutions", { request });
}

export async function deleteSyncFile(
  root: string,
  relativePath: string,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("delete_sync_file", {
    root,
    relativePath,
  });
}

export async function readGlobalClaudeConfig(): Promise<string> {
  ensureTauri();
  return await invoke<string>("read_global_claude_config");
}

export async function writeGlobalClaudeConfig(contents: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("write_global_claude_config", { contents });
}

export async function openGlobalClaudeConfig(editor: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("open_global_claude_config", { editor });
}

export async function syncClaudePermissionsToCodex(
  allow: string[],
  deny: string[],
): Promise<void> {
  ensureTauri();
  return await invoke<void>("sync_claude_permissions_to_codex", {
    allow,
    deny,
  });
}

export async function openGlobalCodexConfig(editor: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("open_global_codex_config", { editor });
}

export async function readTaskSnapshot(filePath: string): Promise<string> {
  ensureTauri();
  return await invoke<string>("read_task_snapshot", { filePath });
}

export async function writeTaskSnapshot(
  filePath: string,
  contents: string,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("write_task_snapshot", { filePath, contents });
}

export async function getRsyncGitSafety(root: string): Promise<string[]> {
  ensureTauri();
  return await invoke<string[]>("get_rsync_git_safety", { root });
}

export async function getRepoMetadata(path: string): Promise<RepoMetadata> {
  ensureTauri();
  return await invoke<RepoMetadata>("get_repo_metadata", { path });
}

export async function getPrimaryRemoteStatus(
  path: string,
): Promise<PrimaryRemoteStatus> {
  ensureTauri();
  return await invoke<PrimaryRemoteStatus>("get_repo_remote_status", { path });
}

export async function getSyncStatus(
  profile: SyncProfile,
): Promise<SyncStatusResult> {
  ensureTauri();
  return await invoke<SyncStatusResult>("get_sync_status", { profile });
}

export async function executeSubtreeSync(
  profile: SyncProfile,
  direction: SyncDirection,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("execute_subtree_sync", { profile, direction });
}

export async function executeSubtreeAdd(profile: SyncProfile): Promise<void> {
  ensureTauri();
  return await invoke<void>("execute_subtree_add", { profile });
}

export async function executeSyncAction(
  profile: SyncProfile,
  direction: SyncDirection,
  rsyncConflictRequest?: Omit<
    RsyncConflictExecutionRequest,
    "src" | "dest" | "direction"
  >,
): Promise<void> {
  ensureTauri();

  if (profile.mode === "subtree") {
    return await executeSubtreeSync(profile, direction);
  }

  if (!profile.primaryPath) {
    throw new Error("Rsync sync requires a primary path");
  }

  const src =
    direction === "to-primary" ? profile.projectPath : profile.primaryPath;
  const dest =
    direction === "to-primary" ? profile.primaryPath : profile.projectPath;

  if (rsyncConflictRequest) {
    return await executeRsyncConflictResolutions({
      src,
      dest,
      direction,
      fingerprint: rsyncConflictRequest.fingerprint,
      resolutions: rsyncConflictRequest.resolutions,
      fileActions: rsyncConflictRequest.fileActions,
    });
  }

  return await executeRsyncSync(src, dest);
}

export async function previewSubtreeSync(
  profile: SyncProfile,
  direction: SyncDirection,
): Promise<SyncStatusResult> {
  ensureTauri();
  return await invoke<SyncStatusResult>("preview_subtree_sync", {
    profile,
    direction,
  });
}

export async function renameSession(
  sessionPath: string,
  title: string,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("rename_session", { sessionPath, title });
}

export async function getSessionCwd(
  sessionPath: string,
): Promise<string | null> {
  ensureTauri();
  return await invoke<string | null>("get_session_cwd", { sessionPath });
}

export async function exportSession(
  sessionPath: string,
  outputPath: string,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("export_session", {
    sessionPath,
    outputPath,
  });
}

export async function exportSessionToCodex(
  sessionPath: string,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("export_session_to_codex", { sessionPath });
}

export async function generateSessionHandoff(
  sessionPath: string,
  outputPath: string,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("generate_session_handoff", {
    sessionPath,
    outputPath,
  });
}

export interface SkillWorkspace {
  id: string;
  name: string;
  path: string;
  displayPath: string;
  exists: boolean;
}

export async function listSkillWorkspaces(): Promise<SkillWorkspace[]> {
  ensureTauri();
  return await invoke<SkillWorkspace[]>("list_skill_workspaces");
}

export async function addSkillWorkspace(
  path: string,
  name?: string,
): Promise<SkillWorkspace> {
  ensureTauri();
  return await invoke<SkillWorkspace>("add_skill_workspace", {
    path,
    name: name ?? null,
  });
}

export async function removeSkillWorkspace(path: string): Promise<void> {
  ensureTauri();
  return await invoke<void>("remove_skill_workspace", { path });
}

export async function moveSkillScope(
  skillName: string,
  fromWorkspace: string | null,
  toWorkspace: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("move_skill_scope", {
    skillName,
    fromWorkspace,
    toWorkspace,
  });
}

export async function installSkill(
  skillSource: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("install_skill", {
    skillSource,
    workspacePath: workspacePath ?? null,
  });
}

export async function searchSkills(
  query: string,
  limit?: number,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("search_skills", { query, limit });
}

export async function getInstalledSkills(
  workspacePath?: string | null,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("get_installed_skills", {
    workspacePath: workspacePath ?? null,
  });
}

export async function uninstallSkill(
  skillName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("uninstall_skill", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

export async function enableSkillForAgent(
  skillSource: string,
  skillName: string,
  agentName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("enable_skill_for_agent", {
    skillSource,
    skillName,
    agentName,
    workspacePath: workspacePath ?? null,
  });
}

export async function disableSkillForAgent(
  skillName: string,
  agentName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("disable_skill_for_agent", {
    skillName,
    agentName,
    workspacePath: workspacePath ?? null,
  });
}

export async function disableSkill(
  skillName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("disable_skill", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

export async function enableSkill(
  skillName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("enable_skill", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

/** Mirrors `DisabledSkill` in src-tauri/src/features/skills/disable.rs. */
export interface DisabledSkill {
  name: string;
  path: string;
  source: string | null;
  installedAt: string | null;
  updatedAt: string | null;
}

export async function listDisabledSkills(
  workspacePath?: string | null,
): Promise<DisabledSkill[]> {
  ensureTauri();
  return await invoke<DisabledSkill[]>("list_disabled_skills", {
    workspacePath: workspacePath ?? null,
  });
}

/** Mirrors `AgentStates` in src-tauri/src/features/skills/agent_toggle.rs. */
export interface SkillAgentStates {
  agents: { id: string; name: string }[];
  /** skill → agent id → state; a missing agent has no entry for the skill. */
  skills: Record<string, Record<string, "on" | "off">>;
  parked: { name: string; path: string }[];
}

export async function getSkillAgentStates(
  workspacePath?: string | null,
): Promise<SkillAgentStates> {
  ensureTauri();
  return await invoke<SkillAgentStates>("get_skill_agent_states", {
    workspacePath: workspacePath ?? null,
  });
}

export async function setSkillForAgent(
  skillName: string,
  agentId: string,
  enabled: boolean,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("set_skill_for_agent", {
    skillName,
    agentId,
    enabled,
    workspacePath: workspacePath ?? null,
  });
}

export async function getDetectedAgents(): Promise<string[]> {
  ensureTauri();
  return await invoke<string[]>("get_detected_agents");
}

/** Mirrors `PluginSkill` in src-tauri/src/features/skills/plugins.rs. */
export type PluginAgent = "claude-code" | "antigravity";

export interface PluginSkill {
  agent: PluginAgent;
  name: string;
  invokeName: string;
  plugin: string;
  marketplace: string;
  kind: "skill" | "command" | "agent" | "mcp" | "hook";
  path: string;
  enabled: boolean;
  /** True for built-in skills shipped by the agent itself (cannot be toggled off). */
  readOnly: boolean;
  /** MCP server URL/command or a hook's commands; null for Markdown kinds. */
  detail: string | null;
  installedAt: string | null;
  updatedAt: string | null;
  globalEnabled?: boolean | null;
  workspaceOverride?: boolean | null;
}

export async function getPluginSkills(
  workspacePath?: string | null,
): Promise<PluginSkill[]> {
  ensureTauri();
  return await invoke<PluginSkill[]>("get_plugin_skills", {
    workspacePath: workspacePath ?? null,
  });
}

/** Front matter of a skill or command file. */
export interface SkillMeta {
  description: string | null;
  /** Other fields, flattened (`metadata.version` → `version`), in file order. */
  fields: [string, string][];
}

/** Front matter keyed by the paths asked for; unreadable paths are missing. */
export async function getSkillMeta(
  paths: string[],
): Promise<Record<string, SkillMeta>> {
  ensureTauri();
  return await invoke<Record<string, SkillMeta>>("get_skill_meta", { paths });
}

/** `pluginId` is `<plugin>@<marketplace>`; toggles via `claude plugin` / `agy plugin` globally, or `<ws>/.claude/settings.json` in a workspace. */
export async function setPluginEnabled(
  pluginId: string,
  enabled: boolean,
  agent: PluginAgent = "claude-code",
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("set_plugin_enabled", {
    pluginId,
    enabled,
    agent,
    workspacePath: workspacePath ?? null,
  });
}

export async function clearPluginWorkspaceOverride(
  pluginId: string,
  workspacePath: string,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("clear_plugin_workspace_override", {
    pluginId,
    workspacePath,
  });
}

export async function getSkillUsage(): Promise<SkillUsageReport> {
  ensureTauri();
  return await invoke<SkillUsageReport>("get_skill_usage");
}

/** Mirrors `SkillFiles` in src-tauri/src/features/skills/content.rs. */
export interface SkillFiles {
  root: string;
  /** The file to show first. */
  main: string;
  /** Relative to `root`, `main` first. */
  files: string[];
  truncated: boolean;
}

/** Files of a skill folder, or just the item's own file. */
export async function getSkillFiles(path: string): Promise<SkillFiles> {
  ensureTauri();
  return await invoke<SkillFiles>("get_skill_files", { path });
}

export async function readSkillFile(
  root: string,
  rel: string,
): Promise<string> {
  ensureTauri();
  return await invoke<string>("read_skill_file", { root, rel });
}

/** `reveal`: show in Finder; otherwise open in the editor. */
export async function openSkillPath(
  path: string,
  reveal: boolean,
): Promise<void> {
  ensureTauri();
  await invoke<void>("open_skill_path", { path, reveal });
}

/** Mirrors `SkillSymlink` and `SkillSymlinks` in src-tauri/src/features/skills/symlinks.rs. */
export type SkillSymlinkStatus = "active" | "parked" | "saved";

export interface SkillSymlink {
  path: string;
  displayPath: string;
  target: string;
  status: SkillSymlinkStatus;
  aliases: string[];
}

export interface SkillSymlinks {
  canonicalPath: string;
  displayCanonicalPath: string;
  links: SkillSymlink[];
}

export async function getSkillSymlinks(
  path: string,
  workspacePath?: string | null,
): Promise<SkillSymlinks> {
  ensureTauri();
  return await invoke<SkillSymlinks>("get_skill_symlinks", {
    path,
    workspacePath: workspacePath ?? null,
  });
}

export async function revealSkillSymlink(
  path: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  await invoke<void>("reveal_skill_symlink", {
    path,
    workspacePath: workspacePath ?? null,
  });
}

/** Names of installed skills with a newer version upstream (`skills check`). */
export async function checkSkillUpdates(
  workspacePath?: string | null,
): Promise<string[]> {
  ensureTauri();
  return await invoke<string[]>("check_skill_updates", {
    workspacePath: workspacePath ?? null,
  });
}

/** Resolves true when the update changed the skill's files (a content change). */
export async function updateSkill(
  skillName: string,
  workspacePath?: string | null,
): Promise<boolean> {
  ensureTauri();
  return await invoke<boolean>("update_skill", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

/** Skills with a content change from the last week whose Changes tab is unopened. */
export async function listUnviewedSkillChanges(
  workspacePath?: string | null,
): Promise<string[]> {
  ensureTauri();
  return await invoke<string[]>("list_unviewed_skill_changes", {
    workspacePath: workspacePath ?? null,
  });
}

export async function markSkillChangesViewed(
  skillName: string,
  workspacePath?: string | null,
): Promise<void> {
  ensureTauri();
  return await invoke<void>("mark_skill_changes_viewed", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

/** One content change of a skill: its files really differed after an update. */
export interface SkillChange {
  at: string;
  oldCommit: string | null;
  newCommit: string | null;
  /** "atelier" = updated from Atelier (has a patch); "outside" = found already updated. */
  via: "atelier" | "outside";
  patch: string | null;
  patchTruncated: boolean;
}

export interface SkillChanges {
  installedAt: string | null;
  source: string | null;
  /** Newest first, at most five. */
  changes: SkillChange[];
}

export async function getSkillChanges(
  skillName: string,
  workspacePath?: string | null,
): Promise<SkillChanges> {
  ensureTauri();
  return await invoke<SkillChanges>("get_skill_changes", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}

/** What installing a pending skill update would change, from GitHub. */
export interface SkillUpdatePreview {
  source: string;
  base: string;
  head: string | null;
  compareUrl: string;
  /** Commits that touched the skill's folder, newest first. */
  commits: { sha: string; subject: string; date: string | null }[];
  /** Paths relative to the skill folder, SKILL.md first; patch null for binary or huge files. */
  files: { path: string; status: string; patch: string | null }[];
  truncated: boolean;
}

export async function previewSkillUpdate(
  skillName: string,
  workspacePath?: string | null,
): Promise<SkillUpdatePreview> {
  ensureTauri();
  return await invoke<SkillUpdatePreview>("preview_skill_update", {
    skillName,
    workspacePath: workspacePath ?? null,
  });
}
