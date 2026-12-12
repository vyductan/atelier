import type { PluginAgent, PluginSkill } from "./tauri";
import {
  clearPluginWorkspaceOverride as clearPluginWorkspaceOverrideTauri,
  disableSkillForAgent as disableSkillForAgentTauri,
  disableSkill as disableSkillTauri,
  enableSkillForAgent as enableSkillForAgentTauri,
  enableSkill as enableSkillTauri,
  getDetectedAgents as getDetectedAgentsTauri,
  getInstalledSkills as getInstalledSkillsTauri,
  getPluginSkills,
  getSkillAgentStates,
  getSkillMeta,
  getSkillUsage as getSkillUsageTauri,
  listDisabledSkills as listDisabledSkillsTauri,
  moveSkillScope as moveSkillScopeTauri,
  searchSkills,
  setPluginEnabled as setPluginEnabledTauri,
  setSkillForAgent as setSkillForAgentTauri,
  uninstallSkill as uninstallSkillTauri,
} from "./tauri";

export interface Skill {
  id: string;
  skillId: string;
  name: string;
  installs: number;
  source: string;
}

export interface SearchSkillsResponse {
  query: string;
  searchType: string;
  skills: Skill[];
  count: number;
  duration_ms: number;
}

/** Mirrors src-tauri/src/features/skills/usage.rs. */
export interface SkillUsage {
  name: string;
  claudeAuto: number;
  claudeSlash: number;
  antigravityLoad: number;
  antigravityRequest: number;
  total: number;
  last30Days: number;
  lastUsed: string | null;
}

export interface SkillUsageReport {
  skills: SkillUsage[];
  since: string | null;
  scannedFiles: number;
}

export interface InstalledSkill {
  name: string;
  path: string;
  scope: string;
  agents: string[];
  source?: string;
  installedAt?: string;
  updatedAt?: string;
  /** Moved to ~/.agents/skills-disabled: hidden from every agent. */
  disabled?: boolean;
  /** Lives in skills.sh's store, so the all-agents switch applies to it. */
  inStore: boolean;
  /** agent id → "on" | "off"; a missing agent has no entry for this skill. */
  agentStates: Record<string, "on" | "off">;
  /** Set when a Claude Code or Antigravity plugin ships it: read-only, owned by the plugin manager. */
  plugin?: Pick<
    PluginSkill,
    | "agent"
    | "plugin"
    | "marketplace"
    | "kind"
    | "invokeName"
    | "enabled"
    | "readOnly"
    | "detail"
    | "globalEnabled"
    | "workspaceOverride"
  >;
}

function fromPlugin(
  skill: PluginSkill,
  scope: "global" | "project" = "global",
): InstalledSkill {
  return {
    name: skill.name,
    path: skill.path,
    scope,
    agents: [skill.agent],
    source: `${skill.plugin}@${skill.marketplace}`,
    installedAt: skill.installedAt ?? undefined,
    updatedAt: skill.updatedAt ?? undefined,
    inStore: false,
    agentStates: {},
    plugin: {
      agent: skill.agent,
      plugin: skill.plugin,
      marketplace: skill.marketplace,
      kind: skill.kind,
      invokeName: skill.invokeName,
      enabled: skill.enabled,
      readOnly: skill.readOnly,
      detail: skill.detail,
      globalEnabled: skill.globalEnabled,
      workspaceOverride: skill.workspaceOverride,
    },
  };
}

export interface InstalledSkillsResult {
  skills: InstalledSkill[];
  /** Agents installed on this machine, one table column each. */
  agents: { id: string; name: string }[];
}

export const skillsClient = {
  async searchSkills(query = "", limit = 20): Promise<SearchSkillsResponse> {
    if (query.trim().length < 2) {
      return {
        query,
        searchType: "empty",
        skills: [],
        count: 0,
        duration_ms: 0,
      };
    }

    try {
      const resultString = await searchSkills(query, limit);
      const data = JSON.parse(resultString) as
        SearchSkillsResponse | { error: string };
      if ("error" in data) {
        throw new Error(data.error, { cause: "API returned an error" });
      }
      return data;
    } catch (error) {
      throw new Error(
        `Failed to fetch skills: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  /** Description and other front matter, keyed by skill path. */
  async getSkillMeta(paths: string[]) {
    return await getSkillMeta(paths);
  },

  async getSkillUsage(): Promise<SkillUsageReport> {
    return await getSkillUsageTauri();
  },

  async getInstalledSkills(
    workspacePath?: string | null,
  ): Promise<InstalledSkillsResult> {
    const scopeLabel: "global" | "project" = workspacePath
      ? "project"
      : "global";
    try {
      const [resultString, disabled, states, pluginSkills] = await Promise.all([
        getInstalledSkillsTauri(workspacePath),
        listDisabledSkillsTauri(workspacePath),
        getSkillAgentStates(workspacePath),
        // Extra rows: an unreadable plugin manifest must not hide the rest.
        getPluginSkills(workspacePath).catch((error: unknown) => {
          console.error("Failed to list plugin skills:", error);
          return [];
        }),
      ]);
      const installed = resultString
        ? (JSON.parse(resultString) as Omit<
            InstalledSkill,
            "inStore" | "agentStates"
          >[])
        : [];
      const withStates = (
        skill: Omit<InstalledSkill, "inStore" | "agentStates">,
      ): InstalledSkill => ({
        ...skill,
        inStore:
          skill.path.includes("/.agents/skills/") || skill.disabled === true,
        agentStates: states.skills[skill.name] ?? {},
      });
      // `skills ls` no longer sees disabled or parked skills, so they come from disk.
      const listed = new Set([
        ...installed.map((s) => s.name),
        ...disabled.map((s) => s.name),
      ]);
      const skills = [
        ...installed,
        ...disabled.map((skill) => ({
          name: skill.name,
          path: skill.path,
          scope: scopeLabel,
          agents: [],
          source: skill.source ?? undefined,
          installedAt: skill.installedAt ?? undefined,
          updatedAt: skill.updatedAt ?? undefined,
          disabled: true,
        })),
        ...states.parked
          .filter((skill) => !listed.has(skill.name))
          .map((skill) => ({
            name: skill.name,
            path: skill.path,
            scope: scopeLabel,
            agents: [],
          })),
      ].map(withStates);
      return {
        skills: [
          ...skills,
          // Disabled plugins come too; the table hides them behind a filter.
          ...pluginSkills.map((skill) => fromPlugin(skill, scopeLabel)),
        ],
        agents: states.agents,
      };
    } catch (error) {
      throw new Error(
        `Failed to get installed skills: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async setPluginEnabled(
    pluginId: string,
    enabled: boolean,
    agent: PluginAgent = "claude-code",
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await setPluginEnabledTauri(pluginId, enabled, agent, workspacePath);
    } catch (error) {
      throw new Error(
        `Failed to ${enabled ? "enable" : "disable"} ${pluginId}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async clearPluginWorkspaceOverride(
    pluginId: string,
    workspacePath: string,
  ): Promise<void> {
    try {
      await clearPluginWorkspaceOverrideTauri(pluginId, workspacePath);
    } catch (error) {
      throw new Error(
        `Failed to clear workspace override for ${pluginId}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async uninstallSkill(
    skillName: string,
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await uninstallSkillTauri(skillName, workspacePath);
    } catch (error) {
      throw new Error(
        `Failed to uninstall skill: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async enableSkillForAgent(
    skillSource: string,
    skillName: string,
    agentName: string,
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await enableSkillForAgentTauri(
        skillSource,
        skillName,
        agentName,
        workspacePath,
      );
    } catch (error) {
      throw new Error(
        `Failed to enable skill for agent: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async disableSkillForAgent(
    skillName: string,
    agentName: string,
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await disableSkillForAgentTauri(skillName, agentName, workspacePath);
    } catch (error) {
      throw new Error(
        `Failed to disable skill for agent: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async setSkillEnabled(
    skillName: string,
    enabled: boolean,
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await (enabled
        ? enableSkillTauri(skillName, workspacePath)
        : disableSkillTauri(skillName, workspacePath));
    } catch (error) {
      throw new Error(
        `Failed to ${enabled ? "enable" : "disable"} ${skillName}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async setSkillForAgent(
    skillName: string,
    agentId: string,
    enabled: boolean,
    workspacePath?: string | null,
  ): Promise<void> {
    try {
      await setSkillForAgentTauri(skillName, agentId, enabled, workspacePath);
    } catch (error) {
      throw new Error(
        `Failed to ${enabled ? "enable" : "disable"} ${skillName} for ${agentId}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async moveSkillScope(
    skillName: string,
    fromWorkspace: string | null,
    toWorkspace: string | null,
  ): Promise<void> {
    try {
      await moveSkillScopeTauri(skillName, fromWorkspace, toWorkspace);
    } catch (error) {
      throw new Error(
        `Failed to move ${skillName}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
  },

  async getDetectedAgents(): Promise<string[]> {
    try {
      return await getDetectedAgentsTauri();
    } catch (error) {
      console.error("Failed to detect agents", error);
      return [];
    }
  },
};
