import type { InstalledSkill } from "../../lib/skills-client";
import type { SkillWorkspace } from "../../lib/tauri";

export interface MoveTarget {
  id: string;
  label: string;
  workspacePath: string | null;
}

export interface InheritedGlobalSummary {
  inherited: InstalledSkill[];
  overlappingNames: Set<string>;
}

function isSkillActive(skill: InstalledSkill): boolean {
  if (skill.disabled) return false;
  const states = Object.values(skill.agentStates);
  return !(states.length > 0 && states.every((state) => state === "off"));
}

/**
 * Global non-plugin skills still active on disk (and therefore inherited by
 * every workspace) plus names shadowed by active skills in `workspaceSkills`.
 */
export function computeInheritedGlobal(
  globalSkills: readonly InstalledSkill[],
  workspaceSkills: readonly InstalledSkill[],
): InheritedGlobalSummary {
  const inherited = globalSkills
    .filter((skill) => !skill.plugin && isSkillActive(skill))
    .toSorted((a, b) => a.name.localeCompare(b.name));
  const activeWorkspaceNames = new Set(
    workspaceSkills
      .filter((skill) => !skill.plugin && isSkillActive(skill))
      .map((skill) => skill.name),
  );
  const overlappingNames = new Set(
    inherited
      .filter((skill) => activeWorkspaceNames.has(skill.name))
      .map((skill) => skill.name),
  );
  return { inherited, overlappingNames };
}

/** Destinations for moving a skill or group out of `activeScope`. */
export function buildMoveTargets(
  activeScope: string | null,
  workspaces: readonly SkillWorkspace[],
): MoveTarget[] {
  const targets: MoveTarget[] = [];
  if (activeScope !== null) {
    targets.push({ id: "global", label: "Global (~)", workspacePath: null });
  }
  for (const ws of workspaces) {
    if (!ws.exists || ws.path === activeScope) continue;
    targets.push({ id: ws.id, label: ws.name, workspacePath: ws.path });
  }
  return targets;
}

/**
 * Store skills can always be uninstalled (active, disabled in `.agents/skills-disabled`,
 * or parked per-agent). Non-store agent skills can only be uninstalled while an active
 * agent entry exists; plugin items follow their plugin toggle.
 */
export function canUninstallSkill(skill: InstalledSkill): boolean {
  if (skill.plugin) return false;
  if (skill.inStore) return true;
  return isSkillActive(skill);
}

export interface ScopeTarget {
  workspacePath: string | null;
  label: string;
}

export interface AllScopesUpdateProgress {
  phase: "checking" | "updating";
  scopeLabel: string;
  skillName?: string;
  completedScopes: number;
  totalScopes: number;
}

export interface AllScopesUpdateResult {
  checkedScopes: number;
  updatedCount: number;
  updatedScopes: string[];
  changed: string[];
  failed: string[];
}

/** Ordered update targets: Global (~) followed by each existing registered workspace. */
export function buildAllScopeTargets(
  workspaces: readonly SkillWorkspace[],
): ScopeTarget[] {
  const targets: ScopeTarget[] = [{ workspacePath: null, label: "Global (~)" }];
  for (const ws of workspaces) {
    if (!ws.exists) continue;
    targets.push({ workspacePath: ws.path, label: ws.name });
  }
  return targets;
}

export function formatAllScopesProgress(
  progress: AllScopesUpdateProgress,
): string {
  if (progress.phase === "checking") {
    return `Checking ${progress.scopeLabel} (${progress.completedScopes + 1}/${progress.totalScopes})…`;
  }
  return `Updating ${progress.skillName ?? "skills"} · ${progress.scopeLabel}…`;
}

export function formatAllScopesUpdateToast(result: AllScopesUpdateResult): {
  message: string;
  variant: "success" | "error";
} {
  if (result.failed.length === 0) {
    if (result.updatedCount === 0) {
      return {
        variant: "success",
        message: `All ${result.checkedScopes} scopes are up to date`,
      };
    }
    const scopeText =
      result.updatedScopes.length === 1
        ? result.updatedScopes[0]
        : `${result.updatedScopes.length} scopes`;
    const skillText =
      result.updatedCount === 1 ? "1 skill" : `${result.updatedCount} skills`;
    const changeText =
      result.changed.length === 0
        ? "no content changed"
        : `${result.changed.length} changed`;
    return {
      variant: "success",
      message: `Updated ${skillText} in ${scopeText} · ${changeText}`,
    };
  }

  if (result.updatedCount === 0) {
    return {
      variant: "error",
      message: `Update all scopes failed: ${result.failed.join(", ")}`,
    };
  }
  const skillText =
    result.updatedCount === 1 ? "1 skill" : `${result.updatedCount} skills`;
  return {
    variant: "error",
    message: `Updated ${skillText} (${result.changed.length} changed); failed: ${result.failed.join(", ")}`,
  };
}
