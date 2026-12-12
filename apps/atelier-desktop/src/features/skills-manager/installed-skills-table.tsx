import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRightLeft,
  ArrowUpCircle,
  Bot,
  ChevronRight,
  FileDiff,
  RefreshCw,
  Search,
  Server,
  Trash2,
  Webhook,
} from "lucide-react";

import { Input } from "@acme/ui/components/input";

import type { InstalledSkill, SkillUsageReport } from "../../lib/skills-client";
import type { PluginAgent, SkillMeta } from "../../lib/tauri";
import type { TableSection } from "./plugin-groups";
import type { SkillDrawerTab } from "./skill-content-drawer";
import type { SkillSort } from "./skill-usage";
import type { SkillUpdates } from "./use-skill-updates";
import type { InheritedGlobalSummary, MoveTarget } from "./workspace-scope";
import {
  buildGroupedSections,
  countDisabledPlugins,
  groupPlugin,
  withDisabledPlugins,
} from "./plugin-groups";
import { SkillContentDrawer } from "./skill-content-drawer";
import {
  describeUsage,
  formatLastUsed,
  indexUsage,
  isCounted,
  sortSkills,
  usageKey,
  usesOf,
} from "./skill-usage";
import { canUninstallSkill } from "./workspace-scope";

const getLocalSkillToolName = (path: string) => {
  const p = path.toLowerCase();
  if (p.includes(".gemini") || p.includes("antigravity"))
    return "Antigravity Skill";
  if (p.includes(".claude")) return "Claude Skill";
  if (p.includes(".cursor")) return "Cursor Skill";
  if (p.includes(".agents")) return "Global CLI Skill";
  return "Workspace Local Skill";
};

function sourceLabel(skill: InstalledSkill): string {
  return skill.source ?? getLocalSkillToolName(skill.path);
}

// Not updatedAt: skills.sh moves it on every update run, changed or not.
// Real content changes are in the drawer's Changes tab.
function formatDates(skill: InstalledSkill): string | undefined {
  if (!skill.installedAt) return undefined;
  return `Installed ${new Date(skill.installedAt).toLocaleDateString()}`;
}

function Spinner() {
  return (
    <span className="block size-3.5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
  );
}

/** Track + knob; `mixed` parks the knob mid-track for a partly enabled group. */
function SwitchTrack({ on, mixed = false }: { on: boolean; mixed?: boolean }) {
  return (
    <span
      className={`relative inline-flex h-3.5 w-6 items-center rounded-full transition-colors ${on ? "bg-primary" : mixed ? "bg-primary/45" : "bg-muted-foreground/30"}`}
    >
      <span
        className={`inline-block size-2.5 rounded-full bg-background shadow-sm transition ${on ? "translate-x-3" : mixed ? "translate-x-[7px]" : "translate-x-[2px]"}`}
      />
    </span>
  );
}

/** The switch column that turns a skill off for every agent at once. */
const ALL = "all";

/**
 * A skill's switch in one column, or null when that column does not apply:
 * "all" only moves skills that live in skills.sh's store, and an agent
 * column only parks an entry the agent actually has (and not while the
 * skill is off for everyone).
 */
function cellState(
  skill: InstalledSkill,
  column: string,
): "on" | "mixed" | "off" | null {
  if (skill.plugin) return null;
  if (column === ALL) {
    if (!skill.inStore) return null;
    if (skill.disabled) return "off";
    const states = Object.values(skill.agentStates);
    if (states.length === 0 || states.every((state) => state === "on")) {
      return "on";
    }
    if (states.every((state) => state === "off")) return "off";
    return "mixed";
  }
  if (skill.disabled) return null;
  const state = skill.agentStates[column];
  return state === undefined ? null : state;
}

function pluginAgentName(agent: PluginAgent): string {
  return agent === "antigravity" ? "Antigravity" : "Claude Code";
}

function cellUnavailableReason(skill: InstalledSkill, column: string): string {
  if (skill.plugin) {
    if (skill.plugin.readOnly) {
      return `Built into ${pluginAgentName(skill.plugin.agent)} (read-only).`;
    }
    return `${pluginAgentName(skill.plugin.agent)} plugin: ${skill.plugin.plugin} is switched on its group header.`;
  }
  if (column === ALL)
    return "Not managed by skills.sh: turn it off in its agent's column.";
  if (skill.disabled) return "Off for every agent.";
  return "This agent has no entry for this skill.";
}

const KIND_ICONS = { agent: Bot, mcp: Server, hook: Webhook } as const;
const KIND_LABELS = {
  skill: "Skill",
  command: "Slash command",
  agent: "Subagent",
  mcp: "MCP server",
  hook: "Hook event",
} as const;

function PluginKindIcon({
  kind,
}: {
  kind: "skill" | "command" | "agent" | "mcp" | "hook";
}) {
  const Icon =
    kind in KIND_ICONS ? KIND_ICONS[kind as keyof typeof KIND_ICONS] : null;
  return Icon ? (
    <Icon
      className="mr-1.5 inline size-3.5 -translate-y-px text-muted-foreground"
      aria-label={KIND_LABELS[kind]}
    />
  ) : null;
}

function describePluginItem(
  plugin: NonNullable<InstalledSkill["plugin"]>,
): string {
  if (plugin.kind === "command") return `Slash command · /${plugin.invokeName}`;
  if (plugin.kind === "skill") return `Skill · ${plugin.invokeName}`;
  if (plugin.kind === "agent")
    return `Subagent · subagent_type ${plugin.invokeName}`;
  if (plugin.kind === "mcp") {
    const serverName = plugin.invokeName.split(":")[1] ?? plugin.invokeName;
    return plugin.agent === "antigravity"
      ? `MCP server · ${serverName}`
      : `MCP server · tools mcp__plugin_${plugin.plugin}_${serverName}__*`;
  }
  return `Hook on ${plugin.invokeName.split(":")[1]} · runs while the plugin is on`;
}

/** Hover text: the whole description, then the other front-matter fields. */
function describeMeta(meta: SkillMeta): string {
  const fields = meta.fields.map(([key, value]) => `${key}: ${value}`);
  return [meta.description, fields.join("\n")].filter(Boolean).join("\n\n");
}

interface InstalledSkillsTableProps {
  workspacePath: string | null;
  workspaceName: string;
  groups: [string, InstalledSkill[]][];
  agents: { id: string; name: string }[];
  /** `${skill}:${column}` while that cell's toggle runs. */
  togglingSkillName: string | null;
  /** `${group}:${column}` while a whole-group toggle runs. */
  togglingGroupKey: string | null;
  onSetEnabled: (
    skillNames: string[],
    column: string,
    enabled: boolean,
    groupKey: string | null,
  ) => void;
  uninstallingSkillName: string | null;
  uninstallingGroupKey: string | null;
  onUninstall: (skillNames: string[], groupKey: string | null) => void;
  /** Turns a whole plugin on or off; `groupKey` spins that header. */
  onSetPluginEnabled: (
    pluginId: string,
    agent: PluginAgent,
    enabled: boolean,
    groupKey: string,
  ) => void;
  onClearPluginOverride?: (pluginId: string, groupKey: string) => void;
  moveTargets: MoveTarget[];
  movingKey: string | null;
  onMoveSkills: (
    skillNames: string[],
    targetWorkspace: string | null,
    key: string,
  ) => void;
  onMoveFromGlobal?: (skillName: string) => void;
  inheritedGlobal?: InheritedGlobalSummary | null;
  onJumpToGlobal?: () => void;
  /** Null while the history scan runs (or if it failed). */
  usage: SkillUsageReport | null;
  /** Front matter by skill path; empty until read. */
  meta: Record<string, SkillMeta>;
  updates: SkillUpdates;
  onUpdate: (skillNames: string[]) => void;
  /** Reloads the list from disk, for changes made outside Atelier. */
  onRefresh: () => void;
  refreshing: boolean;
}

const SORT_LABELS: Record<SkillSort, string> = {
  name: "Skill",
  uses: "Uses",
  "last-used": "Last used",
};

/**
 * One row per skill, one toggle column per agent, so a few dozen skills fit
 * on screen and the enabled-for matrix reads at a glance.
 */
export function InstalledSkillsTable({
  workspacePath,
  workspaceName,
  groups,
  agents,
  togglingSkillName,
  togglingGroupKey,
  onSetEnabled,
  uninstallingSkillName,
  uninstallingGroupKey,
  onUninstall,
  onSetPluginEnabled,
  onClearPluginOverride,
  moveTargets,
  movingKey,
  onMoveSkills,
  onMoveFromGlobal,
  inheritedGlobal,
  onJumpToGlobal,
  usage,
  meta,
  updates,
  onUpdate,
  onRefresh,
  refreshing,
}: InstalledSkillsTableProps) {
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SkillSort>("uses");
  const [unusedOnly, setUnusedOnly] = useState(false);
  const [grouped, setGrouped] = useState(true);
  const [showDisabledPlugins, setShowDisabledPlugins] = useState(false);
  const [moveMenuKey, setMoveMenuKey] = useState<string | null>(null);
  const [uninstallConfirmKey, setUninstallConfirmKey] = useState<string | null>(
    null,
  );
  const [inheritedExpanded, setInheritedExpanded] = useState(false);
  /** The skill whose files the drawer shows. */
  const [viewing, setViewing] = useState<InstalledSkill | null>(null);
  const [drawerTab, setDrawerTab] = useState<SkillDrawerTab>("files");

  useEffect(() => {
    if (!moveMenuKey && !uninstallConfirmKey) return;
    const onMouseDown = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target?.closest("[data-move-menu]")) {
        setMoveMenuKey(null);
      }
      if (!target?.closest("[data-uninstall-menu]")) {
        setUninstallConfirmKey(null);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMoveMenuKey(null);
        setUninstallConfirmKey(null);
      }
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [moveMenuKey, uninstallConfirmKey]);
  const { markViewed } = updates;
  const viewingName = viewing?.name;
  const markViewingViewed = useCallback(() => {
    if (viewingName) markViewed(viewingName);
  }, [markViewed, viewingName]);
  // Group → expanded? Unset means the default: plugin groups start folded,
  // since one plugin can bring 40 skills; a search unfolds everything.
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>(
    {},
  );
  const disabledPlugins = useMemo(() => countDisabledPlugins(groups), [groups]);
  // Disabled plugins reach no agent; ~100 of their skills would bury the rest.
  const visibleGroups = useMemo(
    () => withDisabledPlugins(groups, showDisabledPlugins),
    [groups, showDisabledPlugins],
  );
  const usageIndex = useMemo(() => indexUsage(usage), [usage]);
  const [now] = useState(() => Date.now());

  const filteredGroups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const cleanNeedle = needle.replace(/^\/+/, "");
    if (!needle && !unusedOnly) return visibleGroups;
    return visibleGroups
      .map(
        ([group, skills]) =>
          [
            group,
            skills.filter(
              (skill) =>
                (!unusedOnly ||
                  (isCounted(skill) && !usageIndex.has(usageKey(skill)))) &&
                (skill.name.toLowerCase().includes(cleanNeedle) ||
                  sourceLabel(skill).toLowerCase().includes(needle) ||
                  (meta[skill.path]?.description ?? "")
                    .toLowerCase()
                    .includes(needle) ||
                  group.toLowerCase().includes(needle)),
            ),
          ] as [string, InstalledSkill[]],
      )
      .filter(([, skills]) => skills.length > 0);
  }, [visibleGroups, query, unusedOnly, usageIndex, meta]);

  // Grouped by source by default, with groups (and multi-plugin marketplaces)
  // ranked by the same sort as their skills; ungrouped is one ranked list.
  const sections = useMemo<TableSection[]>(
    () =>
      grouped
        ? buildGroupedSections(filteredGroups, sort, usageIndex)
        : [
            {
              kind: "flat",
              skills: sortSkills(
                filteredGroups.flatMap(([, skills]) => skills),
                sort,
                usageIndex,
              ),
            },
          ],
    [filteredGroups, grouped, sort, usageIndex],
  );
  const neverUsed = usage
    ? visibleGroups.reduce(
        (sum, [, skills]) =>
          sum +
          skills.filter(
            (skill) => isCounted(skill) && !usageIndex.has(usageKey(skill)),
          ).length,
        0,
      )
    : null;

  const total = visibleGroups.reduce(
    (sum, [, skills]) => sum + skills.length,
    0,
  );
  const shown = filteredGroups.reduce(
    (sum, [, skills]) => sum + skills.length,
    0,
  );
  const columns = [
    ...agents.map((agent) => ({ id: agent.id, name: agent.name })),
    { id: ALL, name: "All agents" },
  ];
  const gridTemplateColumns = `minmax(0, 1fr) 3.5rem 5rem repeat(${columns.length}, 6rem) 3.75rem`;

  const renderMoveMenu = (
    key: string,
    skillNames: string[],
    label: string,
    visibleOnIdle = false,
  ) => {
    if (moveTargets.length === 0 || skillNames.length === 0) return null;
    const open = moveMenuKey === key;
    const isMoving = movingKey === key;
    return (
      <div className="relative" data-move-menu>
        <button
          type="button"
          onClick={() => {
            setUninstallConfirmKey(null);
            setMoveMenuKey((cur) => (cur === key ? null : key));
          }}
          disabled={movingKey !== null}
          aria-label={label}
          aria-expanded={open}
          title={label}
          className={`flex size-6 items-center justify-center rounded-md text-muted-foreground transition hover:bg-muted hover:text-foreground focus-visible:opacity-100 disabled:opacity-100 ${visibleOnIdle || open || isMoving ? "opacity-100" : "opacity-0 group-hover:opacity-100"}`}
        >
          {isMoving ? <Spinner /> : <ArrowRightLeft className="size-3.5" />}
        </button>
        {open ? (
          <div className="absolute top-full right-0 z-30 mt-1 min-w-40 rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
            <div className="px-2 py-1 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
              Move to
            </div>
            {moveTargets.map((target) => (
              <button
                key={target.id}
                type="button"
                onClick={() => {
                  setMoveMenuKey(null);
                  onMoveSkills(skillNames, target.workspacePath, key);
                }}
                className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-muted"
              >
                <span className="truncate">{target.label}</span>
              </button>
            ))}
          </div>
        ) : null}
      </div>
    );
  };

  const renderGroupUninstallMenu = (
    key: string,
    skillNames: string[],
    groupLabel: string,
  ) => {
    if (skillNames.length === 0) return null;
    const open = uninstallConfirmKey === key;
    const isUninstallingHere = uninstallingGroupKey === key;
    const busy =
      uninstallingSkillName !== null || uninstallingGroupKey !== null;
    const label = `Uninstall ${skillNames.length} skills in ${groupLabel}`;
    return (
      <div className="relative" data-uninstall-menu>
        <button
          type="button"
          onClick={() => {
            setMoveMenuKey(null);
            setUninstallConfirmKey((cur) => (cur === key ? null : key));
          }}
          disabled={busy}
          aria-label={label}
          aria-expanded={open}
          title={label}
          className="flex size-6 items-center justify-center rounded-md text-muted-foreground transition hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 disabled:opacity-50"
        >
          {isUninstallingHere ? (
            <span className="block size-3.5 animate-spin rounded-full border-2 border-destructive border-t-transparent" />
          ) : (
            <Trash2 className="size-3.5" />
          )}
        </button>
        {open ? (
          <div className="absolute top-full right-0 z-30 mt-1 min-w-52 rounded-md border bg-popover p-2.5 text-left font-normal text-popover-foreground shadow-md">
            <p className="text-xs leading-snug">
              Uninstall{" "}
              {skillNames.length === 1
                ? skillNames[0]
                : `${skillNames.length} skills`}{" "}
              from {workspaceName}?
            </p>
            <div className="mt-2 flex justify-end gap-1.5">
              <button
                type="button"
                onClick={() => setUninstallConfirmKey(null)}
                className="rounded border px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setUninstallConfirmKey(null);
                  onUninstall(skillNames, key);
                }}
                className="text-destructive-foreground rounded bg-destructive px-2 py-1 text-xs font-medium hover:bg-destructive/90"
              >
                Uninstall
              </button>
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  const renderSwitch = ({
    on,
    mixed = false,
    spinning,
    label,
    title,
    onToggle,
  }: {
    on: boolean;
    mixed?: boolean;
    spinning: boolean;
    label: string;
    title: string;
    onToggle: () => void;
  }) => (
    <div className="flex justify-center">
      <button
        type="button"
        role="switch"
        aria-checked={on ? true : mixed ? "mixed" : false}
        aria-label={label}
        onClick={onToggle}
        disabled={togglingSkillName !== null}
        title={title}
        className="rounded-full p-0.5 disabled:cursor-default disabled:opacity-50"
      >
        {spinning ? <Spinner /> : <SwitchTrack on={on} mixed={mixed} />}
      </button>
    </div>
  );

  const renderUnavailable = (key: string, title: string) => (
    <span
      key={key}
      className="text-center text-xs text-muted-foreground/50"
      title={title}
    >
      –
    </span>
  );

  const renderRow = (
    skill: InstalledSkill,
    group: string | null,
    depth: 0 | 1 | 2 = group === null ? 0 : 1,
  ) => {
    const isUninstalling = uninstallingSkillName === skill.name;
    const skillUsage = usageIndex.get(usageKey(skill));
    const skillMeta = meta[skill.path];
    // Dim only once usage has loaded, so a slow scan does not flash everything gray.
    const counted = isCounted(skill);
    const isUnused = usage !== null && counted && !skillUsage;
    const isEnabled = !skill.disabled;
    const reachesNoAgent =
      !isEnabled ||
      skill.plugin?.enabled === false ||
      (Object.keys(skill.agentStates).length > 0 &&
        Object.values(skill.agentStates).every((state) => state === "off"));
    const showMove = !reachesNoAgent && !skill.plugin;
    const showUninstall = canUninstallSkill(skill);
    return (
      <div
        key={skill.path}
        className="group grid items-center border-b px-3 py-0.5 last:border-b-0 hover:bg-muted/40"
        style={{ gridTemplateColumns }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setDrawerTab("files");
              setViewing(skill);
            }}
            // Under a header, line the name up with the parent title (each level indents 20px).
            className={`block min-w-0 flex-1 cursor-pointer py-0.5 text-left ${depth === 2 ? "pl-10" : depth === 1 ? "pl-5" : ""} ${isUnused || reachesNoAgent ? "opacity-50" : ""}`}
          >
            <span
              className={`flex min-w-0 items-baseline gap-2 ${isEnabled ? "" : "line-through decoration-muted-foreground/50"}`}
              title={formatDates(skill)}
            >
              <span
                className="truncate text-sm font-medium group-hover:underline group-hover:decoration-muted-foreground/40 group-hover:underline-offset-2"
                title={
                  skill.plugin ? describePluginItem(skill.plugin) : undefined
                }
              >
                {skill.plugin && KIND_ICONS[skill.plugin.kind] ? (
                  <PluginKindIcon kind={skill.plugin.kind} />
                ) : null}
                {/* A slash marks a command; the group header already says "plugin". */}
                {skill.plugin?.kind === "command" ? (
                  <span className="text-muted-foreground">/</span>
                ) : null}
                {skill.name}
              </span>
              {/* Under a group header that already names the source, repeating it is noise. */}
              {group === sourceLabel(skill) ? null : (
                <span
                  className={`truncate text-xs ${skill.source ? "font-mono text-muted-foreground" : "text-amber-600/90 dark:text-amber-500/90"}`}
                  title={skill.source ?? skill.path}
                >
                  {sourceLabel(skill)}
                </span>
              )}
              {workspacePath !== null &&
              !skill.plugin &&
              isEnabled &&
              inheritedGlobal?.overlappingNames.has(skill.name) ? (
                <span
                  className="shrink-0 rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-px text-[10px] font-medium text-amber-700 dark:text-amber-400"
                  title="A skill with the same name is also active in Global (~)"
                >
                  shadows global
                </span>
              ) : null}
            </span>
            {skillMeta?.description ? (
              <span
                className="block truncate text-xs text-muted-foreground"
                title={describeMeta(skillMeta)}
              >
                {skillMeta.description}
              </span>
            ) : skill.plugin?.detail ? (
              <span
                className="block truncate font-mono text-[11px] text-muted-foreground"
                title={skill.plugin.detail.split(" · ").join("\n")}
              >
                {skill.plugin.detail}
              </span>
            ) : null}
          </button>
          {!skill.disabled && updates.outdated?.has(skill.name) ? (
            <button
              type="button"
              onClick={() => {
                setDrawerTab("changes");
                setViewing(skill);
              }}
              title="A newer version is on GitHub: see what changes, then update"
              className="flex shrink-0 items-center gap-1 rounded-full border border-primary/40 bg-primary/10 px-1.5 py-px text-[11px] font-medium text-primary hover:bg-primary/20 disabled:cursor-default disabled:opacity-60"
            >
              {updates.updating === skill.name ? (
                <span className="block size-3 animate-spin rounded-full border-2 border-primary border-t-transparent" />
              ) : (
                <ArrowUpCircle className="size-3" />
              )}
              Update
            </button>
          ) : updates.changed.has(skill.name) ? (
            <button
              type="button"
              onClick={() => {
                setDrawerTab("changes");
                setViewing(skill);
              }}
              title="Its files changed in a recent update: see what changed"
              className="flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-px text-[11px] font-medium text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-400"
            >
              <FileDiff className="size-3" />
              Changed
            </button>
          ) : null}
        </div>

        <span
          className="text-right text-xs tabular-nums"
          title={describeUsage(skillUsage)}
        >
          {usage && counted ? (skillUsage?.total ?? 0) : "–"}
        </span>
        <span
          className="pl-3 text-xs text-muted-foreground tabular-nums"
          title={
            skillUsage?.lastUsed
              ? new Date(skillUsage.lastUsed).toLocaleString()
              : undefined
          }
        >
          {usage && counted ? formatLastUsed(skillUsage?.lastUsed, now) : "–"}
        </span>

        {columns.map((column) => {
          if (skill.plugin && column.id === skill.plugin.agent)
            return (
              <span
                key={column.id}
                className="flex justify-center opacity-50"
                title={
                  skill.plugin.readOnly
                    ? `Built into ${pluginAgentName(skill.plugin.agent)} (always on)`
                    : `Follows the ${skill.plugin.plugin} plugin (${skill.plugin.enabled ? "on" : "off"}); switch it on the group header`
                }
              >
                <SwitchTrack on={skill.plugin.enabled} />
              </span>
            );
          const state = cellState(skill, column.id);
          if (state === null)
            return renderUnavailable(
              column.id,
              cellUnavailableReason(skill, column.id),
            );
          const on = state === "on";
          const mixed = state === "mixed";
          return (
            <div key={column.id}>
              {renderSwitch({
                on,
                mixed,
                spinning: togglingSkillName === `${skill.name}:${column.id}`,
                label: `${skill.name} for ${column.name}`,
                title:
                  column.id === ALL
                    ? on
                      ? workspacePath !== null
                        ? "Turn off for every agent in this workspace (moves to .agents/skills-disabled)"
                        : "Turn off for every agent (moves it to ~/.agents/skills-disabled)"
                      : mixed
                        ? "Partly on: click to turn on for every agent"
                        : "Turn on for every agent"
                    : `${on ? "Turn off" : "Turn on"} for ${column.name} only`,
                onToggle: () =>
                  onSetEnabled([skill.name], column.id, !on, null),
              })}
            </div>
          );
        })}

        {/* Disabled or all-parked store skills can still be uninstalled directly.
            Plugin skills go with their plugin, so there is nothing to remove here. */}
        {!showMove && !showUninstall ? (
          <span />
        ) : (
          <div className="flex items-center justify-end gap-0.5">
            {showMove
              ? renderMoveMenu(
                  `row:${skill.name}`,
                  [skill.name],
                  `Move ${skill.name} to another scope`,
                )
              : null}
            {showUninstall ? (
              <button
                type="button"
                onClick={() => onUninstall([skill.name], null)}
                disabled={
                  uninstallingSkillName !== null ||
                  uninstallingGroupKey !== null
                }
                aria-label={`Uninstall ${skill.name}`}
                title="Uninstall"
                className={`flex size-6 items-center justify-center rounded-md text-muted-foreground transition hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 disabled:opacity-100 ${isUninstalling ? "opacity-100" : "opacity-0 group-hover:opacity-100"}`}
              >
                {isUninstalling ? (
                  <span className="block size-3.5 animate-spin rounded-full border-2 border-destructive border-t-transparent" />
                ) : (
                  <Trash2 className="size-3.5" />
                )}
              </button>
            ) : null}
          </div>
        )}
      </div>
    );
  };

  // Acts on the skills the section shows, so a filter narrows what it flips.
  // Fully on → turn all off; off or mixed → turn the rest on.
  const isCollapsed = (group: string, skills: InstalledSkill[]) =>
    query.trim() === "" &&
    !(expandedGroups[group] ?? groupPlugin(skills) === null);

  const isMarketplaceCollapsed = (key: string) =>
    query.trim() === "" && !(expandedGroups[key] ?? false);

  const renderGroupHeader = (
    group: string,
    skills: InstalledSkill[],
    nested = false,
  ) => {
    const plugin = groupPlugin(skills);
    const collapsed = isCollapsed(group, skills);
    const groupUses = skills.reduce(
      (sum, skill) => sum + usesOf(usageIndex, skill),
      0,
    );
    const [pluginName, marketplace] = plugin
      ? plugin.id.split("@")
      : [group, undefined];
    const Heading = nested ? "h4" : "h3";
    const movableInGroup = !plugin
      ? skills
          .filter((skill) => !skill.plugin && !skill.disabled)
          .map((skill) => skill.name)
      : [];
    const uninstallableInGroup = !plugin
      ? skills.filter(canUninstallSkill).map((skill) => skill.name)
      : [];
    const hasWorkspaceOverride =
      workspacePath !== null &&
      plugin !== null &&
      plugin.workspaceOverride !== null &&
      plugin.workspaceOverride !== undefined;
    return (
      <Heading
        className={`grid items-center border-b px-3 text-xs text-muted-foreground ${nested ? "bg-muted/15 py-1" : "bg-muted/30 py-1.5"} ${plugin && !plugin.enabled ? "opacity-60" : ""}`}
        style={{ gridTemplateColumns }}
      >
        <div className="flex min-w-0 items-center gap-1.5">
          <button
            type="button"
            aria-expanded={!collapsed}
            onClick={() =>
              setExpandedGroups((state) => ({ ...state, [group]: collapsed }))
            }
            className={`flex min-w-0 flex-1 items-center gap-1.5 text-left hover:text-foreground ${nested ? "pl-5" : ""}`}
          >
            <ChevronRight
              className={`size-3.5 shrink-0 transition-transform ${collapsed ? "" : "rotate-90"}`}
            />
            <span
              className={`truncate text-[13px] text-foreground ${nested ? "font-medium" : "font-semibold"}`}
            >
              {pluginName}
            </span>
            {!nested && marketplace ? (
              <span className="truncate text-muted-foreground/70">
                {marketplace}
              </span>
            ) : null}
            {plugin ? (
              <span className="shrink-0 rounded-full bg-muted px-1.5 text-[10px] font-medium tracking-wide uppercase">
                {plugin.readOnly
                  ? "built-in"
                  : `plugin${plugin.enabled ? "" : " · off"}`}
              </span>
            ) : null}
            <span className="shrink-0 text-muted-foreground/70 tabular-nums">
              {skills.length}
            </span>
          </button>
          {hasWorkspaceOverride ? (
            <>
              <span
                className="shrink-0 rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 text-[10px] font-medium text-amber-700 dark:text-amber-400"
                title={`Overrides Global (${plugin.globalEnabled ? "on" : "off"} globally)`}
              >
                override
              </span>
              {onClearPluginOverride ? (
                <button
                  type="button"
                  onClick={() =>
                    onClearPluginOverride(plugin.id, `${group}:${plugin.agent}`)
                  }
                  disabled={togglingSkillName !== null}
                  title="Remove workspace override and inherit global setting"
                  className="shrink-0 rounded border px-1.5 py-px text-[10px] font-medium text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50"
                >
                  Reset
                </button>
              ) : null}
            </>
          ) : null}
        </div>
        <span
          className="text-right tabular-nums"
          title="Uses of every skill in this group"
        >
          {usage ? groupUses : "–"}
        </span>
        {(() => {
          const outdated = skills
            .filter(
              (skill) => !skill.disabled && updates.outdated?.has(skill.name),
            )
            .map((skill) => skill.name);
          if (outdated.length === 0) return <span />;
          const updatingHere =
            updates.updating !== null && outdated.includes(updates.updating);
          return (
            <button
              type="button"
              onClick={() => onUpdate(outdated)}
              disabled={
                updates.updating !== null || updates.updatingAll !== null
              }
              title={`Update ${outdated.join(", ")}`}
              className="ml-3 flex w-fit items-center gap-1 rounded-full border border-primary/40 bg-primary/10 px-1.5 py-px text-[11px] font-medium text-primary hover:bg-primary/20 disabled:cursor-default disabled:opacity-60"
            >
              {updatingHere ? (
                <span className="block size-3 animate-spin rounded-full border-2 border-primary border-t-transparent" />
              ) : (
                <ArrowUpCircle className="size-3" />
              )}
              {outdated.length === 1 ? "Update" : `Update ${outdated.length}`}
            </button>
          );
        })()}
        {columns.map((column) => {
          const groupP = groupPlugin(skills);
          const plugin = groupP && column.id === groupP.agent ? groupP : null;
          if (plugin) {
            if (plugin.readOnly) {
              return (
                <span
                  key={column.id}
                  className="flex justify-center opacity-50"
                  title={`Built into ${pluginAgentName(plugin.agent)} (read-only)`}
                >
                  <SwitchTrack on />
                </span>
              );
            }
            const groupKey = `${group}:${column.id}`;
            return (
              <div key={column.id}>
                {renderSwitch({
                  on: plugin.enabled,
                  spinning: togglingGroupKey === groupKey,
                  label: `${plugin.id} plugin for ${column.name}`,
                  title: `${plugin.enabled ? "Disable" : "Enable"} the ${plugin.id} plugin (skills, commands, hooks and MCP servers); sessions already open keep it until they reload`,
                  onToggle: () =>
                    onSetPluginEnabled(
                      plugin.id,
                      plugin.agent,
                      !plugin.enabled,
                      groupKey,
                    ),
                })}
              </div>
            );
          }
          const applicable = skills.filter(
            (skill) => cellState(skill, column.id) !== null,
          );
          if (applicable.length === 0) return <span key={column.id} />;
          const onCount = applicable.filter(
            (skill) => cellState(skill, column.id) === "on",
          ).length;
          const anyActive = applicable.some((skill) => {
            const s = cellState(skill, column.id);
            return s === "on" || s === "mixed";
          });
          const allOn = onCount === applicable.length;
          const targets = applicable
            .filter((skill) => allOn || cellState(skill, column.id) !== "on")
            .map((skill) => skill.name);
          const groupKey = `${group}:${column.id}`;
          return (
            <div key={column.id}>
              {renderSwitch({
                on: allOn,
                mixed: anyActive && !allOn,
                spinning: togglingGroupKey === groupKey,
                label: `All ${group} skills for ${column.name}`,
                title: `${allOn ? "Turn off" : "Turn on"} ${targets.length} for ${column.name} (${onCount}/${applicable.length} on)`,
                onToggle: () =>
                  onSetEnabled(targets, column.id, !allOn, groupKey),
              })}
            </div>
          );
        })}
        <div className="flex items-center justify-end gap-0.5">
          {renderMoveMenu(
            `group:${group}`,
            movableInGroup,
            `Move ${movableInGroup.length} skills in ${group}`,
            true,
          )}
          {renderGroupUninstallMenu(
            `group:${group}`,
            uninstallableInGroup,
            group,
          )}
        </div>
      </Heading>
    );
  };

  const renderMarketplaceHeader = (
    section: Extract<TableSection, { kind: "marketplace" }>,
  ) => {
    const allSkills = section.plugins.flatMap((p) => p.skills);
    const collapsed = isMarketplaceCollapsed(section.key);
    const totalUses = allSkills.reduce(
      (sum, skill) => sum + usesOf(usageIndex, skill),
      0,
    );
    const allDisabled = section.plugins.every(
      (p) => groupPlugin(p.skills)?.enabled === false,
    );
    return (
      <h3
        className={`grid items-center border-b bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground ${allDisabled ? "opacity-60" : ""}`}
        style={{ gridTemplateColumns }}
      >
        <button
          type="button"
          aria-expanded={!collapsed}
          onClick={() =>
            setExpandedGroups((state) => ({
              ...state,
              [section.key]: collapsed,
            }))
          }
          className="flex min-w-0 items-center gap-1.5 text-left hover:text-foreground"
        >
          <ChevronRight
            className={`size-3.5 shrink-0 transition-transform ${collapsed ? "" : "rotate-90"}`}
          />
          <span className="truncate text-[13px] font-semibold text-foreground">
            {section.marketplace}
          </span>
          <span className="shrink-0 rounded-full bg-muted px-1.5 text-[10px] font-medium tracking-wide uppercase">
            marketplace
          </span>
          <span className="shrink-0 text-muted-foreground/70 tabular-nums">
            {section.plugins.length} plugins · {allSkills.length}
          </span>
        </button>
        <span
          className="text-right tabular-nums"
          title="Uses of every skill in this marketplace"
        >
          {usage ? totalUses : "–"}
        </span>
        <span />
        {columns.map((column) => (
          <span key={column.id} />
        ))}
        <span />
      </h3>
    );
  };

  const sortHeader = (key: SkillSort, className = "") => (
    <button
      type="button"
      onClick={() => setSort(key)}
      aria-pressed={sort === key}
      className={`uppercase hover:text-foreground ${sort === key ? "text-foreground" : ""} ${className}`}
    >
      {SORT_LABELS[key]}
      {sort === key ? (key === "name" ? " ↑" : " ↓") : ""}
    </button>
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="mb-3 flex items-center gap-3">
        <div className="relative w-72">
          <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Filter skills…"
            value={query}
            onChange={(event: React.ChangeEvent<HTMLInputElement>) =>
              setQuery(event.target.value)
            }
            className="h-8 pl-8 text-sm"
          />
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          aria-label="Reload skills"
          title="Reload the list from disk"
          className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-default"
        >
          <RefreshCw
            className={`size-3.5 ${refreshing ? "animate-spin" : ""}`}
          />
        </button>
        <span className="text-xs text-muted-foreground">
          {shown === total ? `${total} skills` : `${shown} of ${total} skills`}
          {neverUsed === null ? null : ` · ${neverUsed} never used`}
          {usage?.since
            ? ` · since ${new Date(usage.since).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`
            : null}
        </span>
        {neverUsed ? (
          <button
            type="button"
            aria-pressed={unusedOnly}
            onClick={() => setUnusedOnly((value) => !value)}
            className={`rounded-md border px-2 py-0.5 text-xs ${unusedOnly ? "border-primary/40 bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground"}`}
          >
            Unused only
          </button>
        ) : null}
        <button
          type="button"
          aria-pressed={grouped}
          onClick={() => setGrouped((value) => !value)}
          className={`rounded-md border px-2 py-0.5 text-xs ${grouped ? "border-primary/40 bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground"}`}
        >
          Group by source
        </button>
        <button
          type="button"
          onClick={updates.check}
          disabled={
            updates.checking ||
            updates.updating !== null ||
            updates.updatingAll !== null
          }
          title={
            updates.error ??
            "Ask skills.sh which skills have a newer version on GitHub"
          }
          className={`flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs disabled:cursor-default ${updates.error ? "border-destructive/40 text-destructive" : "text-muted-foreground hover:text-foreground"}`}
        >
          <RefreshCw
            className={`size-3 ${updates.checking ? "animate-spin" : ""}`}
          />
          {updates.checking
            ? "Checking updates…"
            : updates.error
              ? "Update check failed"
              : updates.outdated === null
                ? "Check updates"
                : updates.outdated.size === 0
                  ? "Up to date"
                  : `${updates.outdated.size} update${updates.outdated.size === 1 ? "" : "s"}`}
        </button>
        {disabledPlugins ? (
          <button
            type="button"
            aria-pressed={showDisabledPlugins}
            onClick={() => setShowDisabledPlugins((value) => !value)}
            title="Show the skills of plugins that are switched off, to turn them back on"
            className={`rounded-md border px-2 py-0.5 text-xs ${showDisabledPlugins ? "border-primary/40 bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground"}`}
          >
            Disabled plugins ({disabledPlugins})
          </button>
        ) : null}
      </div>

      {workspacePath !== null &&
      inheritedGlobal &&
      inheritedGlobal.inherited.length > 0 ? (
        <div className="mb-3 rounded-lg border bg-muted/20 px-3 py-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <button
              type="button"
              aria-expanded={inheritedExpanded}
              onClick={() => setInheritedExpanded((open) => !open)}
              className="flex items-center gap-1.5 text-left text-xs text-muted-foreground hover:text-foreground"
            >
              <ChevronRight
                className={`size-3.5 transition-transform ${inheritedExpanded ? "rotate-90" : ""}`}
              />
              <span className="font-medium text-foreground">
                Inherited from Global
              </span>
              <span className="tabular-nums">
                · {inheritedGlobal.inherited.length} skills
              </span>
            </button>
            <div className="flex items-center gap-2">
              {inheritedGlobal.overlappingNames.size > 0 ? (
                <span
                  className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-px text-[11px] font-medium text-amber-700 dark:text-amber-400"
                  title={`Also active in Global: ${[...inheritedGlobal.overlappingNames].join(", ")}`}
                >
                  Overlap:{" "}
                  {[...inheritedGlobal.overlappingNames].slice(0, 3).join(", ")}
                  {inheritedGlobal.overlappingNames.size > 3
                    ? ` +${inheritedGlobal.overlappingNames.size - 3}`
                    : ""}
                </span>
              ) : null}
              {onJumpToGlobal ? (
                <button
                  type="button"
                  onClick={onJumpToGlobal}
                  className="rounded-md border px-2 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  Open Global
                </button>
              ) : null}
            </div>
          </div>
          {inheritedExpanded ? (
            <div className="mt-2 flex flex-wrap gap-1.5 border-t pt-2">
              {inheritedGlobal.inherited.map((skill) => {
                const overlaps = inheritedGlobal.overlappingNames.has(
                  skill.name,
                );
                const inheritKey = `inherit:${skill.name}`;
                const movingHere = movingKey === inheritKey;
                return (
                  <div
                    key={skill.name}
                    className={`flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs ${overlaps ? "border-amber-500/40 bg-amber-500/10" : "bg-background"}`}
                    title={skill.source ?? skill.path}
                  >
                    <span className="font-mono font-medium">{skill.name}</span>
                    {skill.source ? (
                      <span className="text-[11px] text-muted-foreground">
                        {skill.source}
                      </span>
                    ) : null}
                    {onMoveFromGlobal && !overlaps ? (
                      <button
                        type="button"
                        onClick={() => onMoveFromGlobal(skill.name)}
                        disabled={movingKey !== null}
                        className="ml-1 rounded border px-1.5 py-px text-[10px] font-medium text-primary hover:bg-primary/10 disabled:opacity-50"
                      >
                        {movingHere ? "Moving…" : "Move here"}
                      </button>
                    ) : null}
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border">
        <div
          className="sticky top-0 z-10 grid items-center border-b bg-muted/60 px-3 py-1.5 text-[11px] font-medium tracking-wide text-muted-foreground uppercase backdrop-blur"
          style={{ gridTemplateColumns }}
        >
          {sortHeader("name", "text-left")}
          {sortHeader("uses", "text-right")}
          {sortHeader("last-used", "pl-3 text-left")}
          {columns.map((column) => (
            <span key={column.id} className="text-center">
              {column.name}
            </span>
          ))}
          <span />
        </div>

        {shown === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-muted-foreground">
            {query
              ? `No skills match “${query}”.`
              : workspacePath
                ? `No skills installed in ${workspaceName} yet. Install from Discover or move skills from Global.`
                : "No skills to show."}
          </p>
        ) : null}

        {sections.map((section) => {
          if (section.kind === "flat") {
            return (
              <section key="all">
                {section.skills.map((skill) => renderRow(skill, null, 0))}
              </section>
            );
          }
          if (section.kind === "group") {
            return (
              <section key={section.group}>
                {renderGroupHeader(section.group, section.skills)}
                {isCollapsed(section.group, section.skills)
                  ? null
                  : section.skills.map((skill) =>
                      renderRow(skill, section.group, 1),
                    )}
              </section>
            );
          }
          return (
            <section key={section.key}>
              {renderMarketplaceHeader(section)}
              {isMarketplaceCollapsed(section.key)
                ? null
                : section.plugins.map(({ group, skills }) => (
                    <div key={group}>
                      {renderGroupHeader(group, skills, true)}
                      {isCollapsed(group, skills)
                        ? null
                        : skills.map((skill) => renderRow(skill, group, 2))}
                    </div>
                  ))}
            </section>
          );
        })}
      </div>

      <SkillContentDrawer
        skill={viewing}
        workspacePath={workspacePath}
        tab={drawerTab}
        onTabChange={setDrawerTab}
        outdated={
          viewing !== null && (updates.outdated?.has(viewing.name) ?? false)
        }
        updating={viewing !== null && updates.updating === viewing.name}
        onUpdate={() => {
          if (viewing) onUpdate([viewing.name]);
        }}
        onChangesViewed={markViewingViewed}
        onClose={() => setViewing(null)}
      />
    </div>
  );
}
