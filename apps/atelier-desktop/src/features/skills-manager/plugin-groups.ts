import type { InstalledSkill, SkillUsage } from "../../lib/skills-client";
import type { PluginAgent } from "../../lib/tauri";
import type { SkillSort } from "./skill-usage";
import { sortSkills, usageKey, usesOf } from "./skill-usage";

export type TableSection =
  | { kind: "flat"; skills: InstalledSkill[] }
  | { kind: "group"; group: string; skills: InstalledSkill[] }
  | {
      kind: "marketplace";
      key: string;
      marketplace: string;
      agent: PluginAgent;
      plugins: { group: string; skills: InstalledSkill[] }[];
    };

export function pluginId(skill: InstalledSkill): string | null {
  return skill.plugin
    ? `${skill.plugin.plugin}@${skill.plugin.marketplace}`
    : null;
}

/**
 * The plugin a group stands for, when every skill in it comes from that one
 * plugin and agent; its header then carries the plugin's on/off switch.
 */
export function groupPlugin(skills: InstalledSkill[]): {
  id: string;
  agent: PluginAgent;
  enabled: boolean;
  readOnly: boolean;
  globalEnabled?: boolean | null;
  workspaceOverride?: boolean | null;
} | null {
  const first = skills[0];
  const id = first ? pluginId(first) : null;
  if (!first?.plugin || !id) return null;
  const agent = first.plugin.agent;
  const readOnly = first.plugin.readOnly;
  if (
    !skills.every(
      (skill) =>
        pluginId(skill) === id &&
        skill.plugin?.agent === agent &&
        skill.plugin.readOnly === readOnly,
    )
  ) {
    return null;
  }
  return {
    id,
    agent,
    enabled: first.plugin.enabled,
    readOnly,
    ...(first.plugin.globalEnabled !== undefined
      ? { globalEnabled: first.plugin.globalEnabled }
      : {}),
    ...(first.plugin.workspaceOverride !== undefined
      ? { workspaceOverride: first.plugin.workspaceOverride }
      : {}),
  };
}

export function isFromDisabledPlugin(skill: InstalledSkill): boolean {
  return skill.plugin?.enabled === false;
}

/** Drops disabled plugins' skills (and groups left empty) unless asked to show them. */
export function withDisabledPlugins(
  groups: [string, InstalledSkill[]][],
  show: boolean,
): [string, InstalledSkill[]][] {
  if (show) return groups;
  return groups
    .map(
      ([group, skills]) =>
        [group, skills.filter((skill) => !isFromDisabledPlugin(skill))] as [
          string,
          InstalledSkill[],
        ],
    )
    .filter(([, skills]) => skills.length > 0);
}

/** How many distinct plugins are switched off. */
export function countDisabledPlugins(
  groups: [string, InstalledSkill[]][],
): number {
  const ids = new Set<string>();
  for (const [, skills] of groups)
    for (const skill of skills)
      if (isFromDisabledPlugin(skill) && skill.plugin)
        ids.add(`${skill.plugin.agent}:${pluginId(skill) ?? ""}`);
  return ids.size;
}

/** The list with one plugin switched on or off; other skills keep their identity. */
export function setPluginFlag(
  skills: InstalledSkill[],
  id: string,
  enabled: boolean,
  agent?: PluginAgent,
  isWorkspace = false,
): InstalledSkill[] {
  return skills.map((skill) =>
    skill.plugin &&
    pluginId(skill) === id &&
    (!agent || skill.plugin.agent === agent)
      ? {
          ...skill,
          plugin: {
            ...skill.plugin,
            enabled,
            ...(isWorkspace ? { workspaceOverride: enabled } : {}),
          },
        }
      : skill,
  );
}

/** Clears a workspace-level override so the plugin falls back to `globalEnabled`. */
export function clearPluginOverrideFlag(
  skills: InstalledSkill[],
  id: string,
  agent?: PluginAgent,
): InstalledSkill[] {
  return skills.map((skill) =>
    skill.plugin &&
    pluginId(skill) === id &&
    (!agent || skill.plugin.agent === agent)
      ? {
          ...skill,
          plugin: {
            ...skill.plugin,
            enabled: skill.plugin.globalEnabled ?? false,
            workspaceOverride: null,
          },
        }
      : skill,
  );
}

function bucketUses(
  skills: InstalledSkill[],
  usage: Map<string, SkillUsage>,
): number {
  return skills.reduce((sum, skill) => sum + usesOf(usage, skill), 0);
}

function bucketLastUsed(
  skills: InstalledSkill[],
  usage: Map<string, SkillUsage>,
): number {
  return Math.max(
    0,
    ...skills.map((skill) => {
      const iso = usage.get(usageKey(skill))?.lastUsed;
      return iso ? Date.parse(iso) : 0;
    }),
  );
}

function compareBuckets(
  nameA: string,
  skillsA: InstalledSkill[],
  nameB: string,
  skillsB: InstalledSkill[],
  sort: SkillSort,
  usage: Map<string, SkillUsage>,
): number {
  const byName = nameA.localeCompare(nameB);
  if (sort === "uses") {
    return (
      bucketUses(skillsB, usage) - bucketUses(skillsA, usage) ||
      bucketLastUsed(skillsB, usage) - bucketLastUsed(skillsA, usage) ||
      byName
    );
  }
  if (sort === "last-used") {
    return (
      bucketLastUsed(skillsB, usage) - bucketLastUsed(skillsA, usage) ||
      bucketUses(skillsB, usage) - bucketUses(skillsA, usage) ||
      byName
    );
  }
  return byName;
}

/**
 * Collapses toggleable plugins sharing the same `(agent, marketplace)` into a
 * parent marketplace section when 2+ plugins belong to it; single-plugin
 * marketplaces, read-only built-ins, and standalone groups remain top-level.
 */
export function buildGroupedSections(
  groups: [string, InstalledSkill[]][],
  sort: SkillSort,
  usage: Map<string, SkillUsage>,
): TableSection[] {
  const sections: Exclude<TableSection, { kind: "flat" }>[] = [];
  const marketplaces = new Map<
    string,
    {
      agent: PluginAgent;
      marketplace: string;
      plugins: { group: string; skills: InstalledSkill[] }[];
    }
  >();

  for (const [group, rawSkills] of groups) {
    const skills = sortSkills(rawSkills, sort, usage);
    const plugin = groupPlugin(skills);
    const marketplace = skills[0]?.plugin?.marketplace;
    if (plugin && !plugin.readOnly && marketplace) {
      const bucketKey = `${plugin.agent}:${marketplace}`;
      let bucket = marketplaces.get(bucketKey);
      if (!bucket) {
        bucket = { agent: plugin.agent, marketplace, plugins: [] };
        marketplaces.set(bucketKey, bucket);
      }
      bucket.plugins.push({ group, skills });
    } else {
      sections.push({ kind: "group", group, skills });
    }
  }

  for (const bucket of marketplaces.values()) {
    if (bucket.plugins.length >= 2) {
      const plugins = bucket.plugins.toSorted((a, b) =>
        compareBuckets(a.group, a.skills, b.group, b.skills, sort, usage),
      );
      sections.push({
        kind: "marketplace",
        key: `marketplace:${bucket.agent}:${bucket.marketplace}`,
        marketplace: bucket.marketplace,
        agent: bucket.agent,
        plugins,
      });
    } else if (bucket.plugins[0]) {
      sections.push({
        kind: "group",
        group: bucket.plugins[0].group,
        skills: bucket.plugins[0].skills,
      });
    }
  }

  const sectionName = (s: Exclude<TableSection, { kind: "flat" }>) =>
    s.kind === "group" ? s.group : s.marketplace;
  const sectionSkills = (s: Exclude<TableSection, { kind: "flat" }>) =>
    s.kind === "group" ? s.skills : s.plugins.flatMap((p) => p.skills);

  return sections.toSorted((a, b) =>
    compareBuckets(
      sectionName(a),
      sectionSkills(a),
      sectionName(b),
      sectionSkills(b),
      sort,
      usage,
    ),
  );
}
