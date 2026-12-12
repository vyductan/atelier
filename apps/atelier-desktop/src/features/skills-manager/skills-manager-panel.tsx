import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import {
  AlertCircle,
  ArrowUpCircle,
  Bot,
  Compass,
  Folder,
  FolderPlus,
  Globe,
  RefreshCw,
  Search,
  X,
} from "lucide-react";

import { Input } from "@acme/ui/components/input";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@acme/ui/components/tabs";

import type {
  InstalledSkill,
  Skill,
  SkillUsageReport,
} from "../../lib/skills-client";
import type { PluginAgent, SkillMeta, SkillWorkspace } from "../../lib/tauri";
import { skillsClient } from "../../lib/skills-client";
import {
  addSkillWorkspace,
  installSkill,
  listSkillWorkspaces,
  removeSkillWorkspace,
} from "../../lib/tauri";
import { useToastStore } from "../../store/toast-store";
import { InstalledSkillsTable } from "./installed-skills-table";
import { clearPluginOverrideFlag, setPluginFlag } from "./plugin-groups";
import { SkillListItem } from "./skill-list-item";
import { useSkillUpdates } from "./use-skill-updates";
import {
  buildAllScopeTargets,
  buildMoveTargets,
  computeInheritedGlobal,
  formatAllScopesProgress,
  formatAllScopesUpdateToast,
} from "./workspace-scope";

const ACTIVE_SCOPE_STORAGE_KEY = "atelier.skills.activeScope";

export function SkillsManagerPanel() {
  const [activeTab, setActiveTab] = useState("installed");

  // Multi-workspace scope state (null = Global (~))
  const [workspaces, setWorkspaces] = useState<SkillWorkspace[]>([]);
  const [activeScope, setActiveScope] = useState<string | null>(() => {
    try {
      return localStorage.getItem(ACTIVE_SCOPE_STORAGE_KEY) || null;
    } catch {
      return null;
    }
  });
  const activeScopeRef = useRef<string | null>(activeScope);
  const [globalSkillsSnapshot, setGlobalSkillsSnapshot] = useState<
    InstalledSkill[] | null
  >(null);
  const hasGlobalSnapshotRef = useRef(false);

  const selectScope = useCallback((next: string | null) => {
    activeScopeRef.current = next;
    setActiveScope(next);
    try {
      if (next === null) {
        localStorage.removeItem(ACTIVE_SCOPE_STORAGE_KEY);
      } else {
        localStorage.setItem(ACTIVE_SCOPE_STORAGE_KEY, next);
      }
    } catch {
      // Ignore storage errors in restricted contexts.
    }
  }, []);

  // Discover state
  const [searchQuery, setSearchQuery] = useState("");
  const [skills, setSkills] = useState<Skill[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [installingSkillId, setInstallingSkillId] = useState<string | null>(
    null,
  );

  // Installed state
  const [installedSkills, setInstalledSkills] = useState<InstalledSkill[]>([]);
  const [skillAgents, setSkillAgents] = useState<
    { id: string; name: string }[]
  >([]);
  const [skillUsage, setSkillUsage] = useState<SkillUsageReport | null>(null);
  const [skillMeta, setSkillMeta] = useState<Record<string, SkillMeta>>({});
  const [isLoadingInstalled, setIsLoadingInstalled] = useState(false);
  const [installedError, setInstalledError] = useState<string | null>(null);
  const [uninstallingSkillName, setUninstallingSkillName] = useState<
    string | null
  >(null);
  const [uninstallingGroupKey, setUninstallingGroupKey] = useState<
    string | null
  >(null);
  const [togglingSkillName, setTogglingSkillName] = useState<string | null>(
    null,
  );
  const [togglingGroupKey, setTogglingGroupKey] = useState<string | null>(null);
  const [movingKey, setMovingKey] = useState<string | null>(null);

  const { addToast } = useToastStore();
  const skillUpdates = useSkillUpdates(activeTab === "installed", activeScope);

  useEffect(() => {
    activeScopeRef.current = activeScope;
  }, [activeScope]);

  // Load registered workspaces on mount and reconcile persisted activeScope.
  useEffect(() => {
    let live = true;
    listSkillWorkspaces()
      .then((loaded) => {
        if (!live) return;
        setWorkspaces(loaded);
        if (
          activeScopeRef.current !== null &&
          !loaded.some((w) => w.path === activeScopeRef.current)
        ) {
          selectScope(null);
        }
      })
      .catch((error_: unknown) => {
        console.error("Failed to list skill workspaces:", error_);
      });
    return () => {
      live = false;
    };
  }, [selectScope]);

  const activeWorkspace = useMemo(
    () =>
      activeScope
        ? (workspaces.find((w) => w.path === activeScope) ?? null)
        : null,
    [activeScope, workspaces],
  );
  const activeScopeLabel = activeWorkspace?.name ?? "Global (~)";
  const allScopeTargets = useMemo(
    () => buildAllScopeTargets(workspaces),
    [workspaces],
  );

  const handleUpdate = async (skillNames: string[]) => {
    if (
      skillUpdates.updating ||
      skillUpdates.updatingAll ||
      skillNames.length === 0
    ) {
      return;
    }
    const { failed, changed } = await skillUpdates.update(skillNames);
    const done = skillNames.length - failed.length;
    // Name what really changed: an update run can leave a skill's files as they were.
    const changes =
      changed.length === 0
        ? "no content changed"
        : `${changed.length} changed: ${changed.join(", ")}`;
    if (failed.length === 0)
      addToast(
        skillNames.length === 1
          ? `Updated ${skillNames[0]}${changed.length === 0 ? " (no content changed)" : ""}`
          : `Updated ${done} skills · ${changes}`,
        "success",
      );
    else
      addToast(
        `Updated ${done} of ${skillNames.length} · ${changes}; failed: ${failed.join(", ")}`,
        "error",
      );
    void fetchInstalledSkills({ quiet: true });
  };

  const handleUpdateAllScopes = async () => {
    if (
      skillUpdates.checking ||
      skillUpdates.updating ||
      skillUpdates.updatingAll ||
      allScopeTargets.length === 0
    ) {
      return;
    }
    const result = await skillUpdates.updateAllScopes(allScopeTargets);
    const toast = formatAllScopesUpdateToast(result);
    addToast(toast.message, toast.variant);
    if (result.updatedCount > 0) {
      void fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true });
    }
  };

  useEffect(() => {
    let cancelled = false;
    const loadSkills = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const response = await skillsClient.searchSkills(searchQuery, 20);
        if (!cancelled) {
          setSkills(response.skills);
        }
      } catch (error_) {
        if (!cancelled) {
          setError("Failed to fetch skills. Please try again.");
          console.error(error_);
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };

    const handler = setTimeout(loadSkills, 300);
    return () => {
      cancelled = true;
      clearTimeout(handler);
    };
  }, [searchQuery]);

  /**
   * `quiet` refreshes after a change without the skeleton: the table stays
   * mounted (folds, search, scroll survive) and history is not rescanned,
   * since a toggle does not change usage.
   */
  const fetchInstalledSkills = useCallback(
    async ({
      quiet = false,
      refreshGlobalSnapshot = false,
    }: { quiet?: boolean; refreshGlobalSnapshot?: boolean } = {}) => {
      const targetScope = activeScopeRef.current;
      if (!quiet) {
        setIsLoadingInstalled(true);
        setInstalledError(null);
        // Usage is extra information: it loads alongside, and a failed history
        // scan leaves the columns at "–" instead of blocking the list.
        skillsClient
          .getSkillUsage()
          .then(setSkillUsage)
          .catch((error_: unknown) => {
            console.error("Failed to count skill usage:", error_);
          });
      }
      try {
        const fetched = await skillsClient.getInstalledSkills(targetScope);
        if (activeScopeRef.current !== targetScope) return;
        setInstalledSkills(fetched.skills);
        if (targetScope === null) {
          hasGlobalSnapshotRef.current = true;
          setGlobalSkillsSnapshot(fetched.skills);
        } else if (refreshGlobalSnapshot || !hasGlobalSnapshotRef.current) {
          skillsClient
            .getInstalledSkills(null)
            .then((globalFetched) => {
              hasGlobalSnapshotRef.current = true;
              setGlobalSkillsSnapshot(globalFetched.skills);
            })
            .catch((error_: unknown) => {
              console.error("Failed to load global skills snapshot:", error_);
            });
        }
        // Descriptions are extra too: rows show without them until they arrive.
        skillsClient
          .getSkillMeta(fetched.skills.map((skill) => skill.path))
          .then((metaMap) => {
            if (activeScopeRef.current === targetScope) {
              setSkillMeta(metaMap);
            }
          })
          .catch((error_: unknown) => {
            console.error("Failed to read skill descriptions:", error_);
          });
        setSkillAgents(fetched.agents);
      } catch (error_) {
        if (activeScopeRef.current !== targetScope) return;
        // A failed quiet refresh keeps the list it has rather than blanking it.
        if (!quiet) setInstalledError("Failed to load installed skills.");
        console.error(error_);
      } finally {
        if (!quiet && activeScopeRef.current === targetScope) {
          setIsLoadingInstalled(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    if (activeTab === "installed") {
      void fetchInstalledSkills();
    }
  }, [activeTab, activeScope, fetchInstalledSkills]);

  // Manual reload button handler: keeps folds, filter and scroll intact while
  // rescanning disk state and usage transcripts.
  const [isRefreshing, setIsRefreshing] = useState(false);
  const refreshInstalled = async () => {
    if (isRefreshing) return;
    setIsRefreshing(true);
    skillUpdates.refreshChanged();
    try {
      await Promise.all([
        fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true }),
        skillsClient
          .getSkillUsage()
          .then(setSkillUsage)
          .catch((error_: unknown) => {
            console.error("Failed to count skill usage:", error_);
          }),
      ]);
    } finally {
      setIsRefreshing(false);
    }
  };

  const handleAddWorkspace = async () => {
    try {
      const selected = await open({
        directory: true,
        multiple: false,
        title: "Add Home Repo / Workspace",
      });
      if (typeof selected !== "string") return;
      const added = await addSkillWorkspace(selected);
      setWorkspaces((prev) =>
        prev.some((w) => w.path === added.path) ? prev : [...prev, added],
      );
      selectScope(added.path);
      addToast(`Added workspace ${added.name}`, "success");
    } catch (error_: unknown) {
      addToast(
        error_ instanceof Error ? error_.message : "Failed to add workspace.",
        "error",
      );
    }
  };

  const handleRemoveWorkspace = async (ws: SkillWorkspace) => {
    try {
      await removeSkillWorkspace(ws.path);
      setWorkspaces((prev) => prev.filter((item) => item.path !== ws.path));
      if (activeScope === ws.path) {
        selectScope(null);
      }
      addToast(`Removed ${ws.name} from Atelier`, "success");
    } catch (error_: unknown) {
      addToast(
        error_ instanceof Error
          ? error_.message
          : `Failed to remove ${ws.name}`,
        "error",
      );
    }
  };

  const handleInstall = async (skill: Skill) => {
    if (installingSkillId) return;
    setInstallingSkillId(skill.skillId);
    try {
      await installSkill(skill.source, activeScope);
      addToast(
        `Successfully installed ${skill.name} into ${activeScopeLabel}.`,
        "success",
      );
      if (activeTab === "installed") {
        void fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true });
      }
    } catch (error_: unknown) {
      addToast(
        error_ instanceof Error
          ? error_.message
          : "Failed to install the skill.",
        "error",
      );
    } finally {
      setInstallingSkillId(null);
    }
  };

  const handleUninstall = async (
    skillNames: string[],
    groupKey: string | null = null,
  ) => {
    if (
      uninstallingSkillName ||
      uninstallingGroupKey ||
      skillNames.length === 0
    ) {
      return;
    }
    setUninstallingGroupKey(groupKey);
    const failed: string[] = [];
    try {
      for (const name of skillNames) {
        setUninstallingSkillName(name);
        try {
          await skillsClient.uninstallSkill(name, activeScope);
        } catch (error_: unknown) {
          console.error(error_);
          failed.push(
            error_ instanceof Error && skillNames.length === 1
              ? error_.message
              : name,
          );
        }
      }
    } finally {
      setUninstallingSkillName(null);
      setUninstallingGroupKey(null);
    }
    const done = skillNames.length - failed.length;
    if (failed.length === 0) {
      addToast(
        skillNames.length === 1
          ? `Uninstalled ${skillNames[0]}`
          : `Uninstalled ${done} skills`,
        "success",
      );
    } else {
      addToast(
        skillNames.length === 1
          ? (failed[0] ?? `Failed to uninstall ${skillNames[0]}`)
          : `Uninstalled ${done} of ${skillNames.length}; failed: ${failed.join(", ")}`,
        "error",
      );
    }
    void fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true });
  };

  // column "all" moves the skill out of <scope>/.agents/skills (off for every
  // agent); an agent id parks only that agent's entry. Runs one skill at a
  // time: an all-agents move rewrites the shared lock file, and parallel
  // writes would drop entries. Cells spin in turn, keyed `${name}:${column}`.
  const handleSetEnabled = async (
    skillNames: string[],
    column: string,
    enabled: boolean,
    groupKey: string | null,
  ) => {
    if (togglingSkillName || skillNames.length === 0) return;
    setTogglingGroupKey(groupKey);
    const failed: string[] = [];
    for (const name of skillNames) {
      setTogglingSkillName(`${name}:${column}`);
      try {
        await (column === "all"
          ? skillsClient.setSkillEnabled(name, enabled, activeScope)
          : skillsClient.setSkillForAgent(name, column, enabled, activeScope));
      } catch (error_: unknown) {
        console.error(error_);
        failed.push(
          error_ instanceof Error && skillNames.length === 1
            ? error_.message
            : name,
        );
      }
    }
    setTogglingSkillName(null);
    setTogglingGroupKey(null);
    const agentName = skillAgents.find((agent) => agent.id === column)?.name;
    const verb = `${enabled ? "Enabled" : "Disabled"}${agentName ? ` for ${agentName}:` : ""}`;
    const done = skillNames.length - failed.length;
    if (failed.length === 0) {
      addToast(
        skillNames.length === 1
          ? `${verb} ${skillNames[0]}`
          : `${verb} ${done} skills`,
        "success",
      );
    } else {
      addToast(
        skillNames.length === 1
          ? (failed[0] ?? "Failed")
          : `${verb} ${done} of ${skillNames.length}; failed: ${failed.join(", ")}`,
        "error",
      );
    }
    void fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true });
  };

  const handleSetPluginEnabled = async (
    pluginId: string,
    agent: PluginAgent,
    enabled: boolean,
    groupKey: string,
  ) => {
    if (togglingSkillName || togglingGroupKey) return;
    setTogglingGroupKey(groupKey);
    // Blocks every other switch while the CLI or workspace settings file updates.
    setTogglingSkillName(`plugin:${pluginId}`);
    try {
      await skillsClient.setPluginEnabled(
        pluginId,
        enabled,
        agent,
        activeScope,
      );
      setInstalledSkills((current) =>
        setPluginFlag(current, pluginId, enabled, agent, activeScope !== null),
      );
      const agentLabel =
        agent === "antigravity" ? "Antigravity" : "Claude Code";
      addToast(
        `${enabled ? "Enabled" : "Disabled"} ${pluginId} for new ${agentLabel} sessions${activeWorkspace ? ` in ${activeWorkspace.name}` : ""}`,
        "success",
      );
    } catch (error_: unknown) {
      console.error(error_);
      addToast(
        error_ instanceof Error
          ? error_.message
          : `Failed to toggle ${pluginId}`,
        "error",
      );
    } finally {
      setTogglingSkillName(null);
      setTogglingGroupKey(null);
    }
  };

  const handleClearPluginOverride = async (
    pluginId: string,
    groupKey: string,
  ) => {
    if (!activeScope || togglingSkillName || togglingGroupKey) return;
    setTogglingGroupKey(groupKey);
    setTogglingSkillName(`plugin:${pluginId}`);
    try {
      await skillsClient.clearPluginWorkspaceOverride(pluginId, activeScope);
      setInstalledSkills((current) =>
        clearPluginOverrideFlag(current, pluginId, "claude-code"),
      );
      addToast(`Cleared workspace override for ${pluginId}`, "success");
    } catch (error_: unknown) {
      console.error(error_);
      addToast(
        error_ instanceof Error
          ? error_.message
          : `Failed to clear override for ${pluginId}`,
        "error",
      );
    } finally {
      setTogglingSkillName(null);
      setTogglingGroupKey(null);
    }
  };

  const moveSkillsBetween = async (
    skillNames: string[],
    fromWorkspace: string | null,
    toWorkspace: string | null,
    key: string,
  ) => {
    if (movingKey || skillNames.length === 0) return;
    setMovingKey(key);
    const failed: string[] = [];
    for (const name of skillNames) {
      try {
        await skillsClient.moveSkillScope(name, fromWorkspace, toWorkspace);
      } catch (error_: unknown) {
        console.error(error_);
        failed.push(
          error_ instanceof Error && skillNames.length === 1
            ? error_.message
            : name,
        );
      }
    }
    setMovingKey(null);
    const destLabel =
      toWorkspace === null
        ? "Global (~)"
        : (workspaces.find((w) => w.path === toWorkspace)?.name ?? toWorkspace);
    const done = skillNames.length - failed.length;
    if (failed.length === 0) {
      addToast(
        skillNames.length === 1
          ? `Moved ${skillNames[0]} to ${destLabel}`
          : `Moved ${done} skills to ${destLabel}`,
        "success",
      );
    } else {
      addToast(
        skillNames.length === 1
          ? (failed[0] ?? "Failed to move skill")
          : `Moved ${done} of ${skillNames.length} to ${destLabel}; failed: ${failed.join(", ")}`,
        "error",
      );
    }
    void fetchInstalledSkills({ quiet: true, refreshGlobalSnapshot: true });
  };

  const handleMoveSkills = (
    skillNames: string[],
    targetWorkspace: string | null,
    key: string,
  ) => {
    void moveSkillsBetween(skillNames, activeScope, targetWorkspace, key);
  };

  const handleMoveFromGlobal = (skillName: string) => {
    if (!activeScope) return;
    void moveSkillsBetween(
      [skillName],
      null,
      activeScope,
      `inherit:${skillName}`,
    );
  };

  const moveTargets = useMemo(
    () => buildMoveTargets(activeScope, workspaces),
    [activeScope, workspaces],
  );

  const inheritedGlobal = useMemo(() => {
    if (activeScope === null || globalSkillsSnapshot === null) return null;
    return computeInheritedGlobal(globalSkillsSnapshot, installedSkills);
  }, [activeScope, globalSkillsSnapshot, installedSkills]);

  const groupedInstalledSkills = useMemo(() => {
    const groups: Record<string, InstalledSkill[]> = {};
    for (const skill of installedSkills) {
      let groupName = "Workspace Skills";
      const path = skill.path.toLowerCase();

      if (skill.source === "obra/superpowers") {
        groupName = "Obra Superpowers";
      } else if (skill.source) {
        groupName = skill.source;
      } else if (path.includes("/superpowers") || path.includes("/obra/")) {
        groupName = "Obra Superpowers";
      } else if (path.includes(".gemini") || path.includes("antigravity")) {
        groupName = "Google Gemini / Antigravity";
      } else if (path.includes(".claude")) {
        groupName = "Anthropic Claude";
      } else if (path.includes(".agents")) {
        groupName = "Global Agents";
      } else {
        const parts = skill.path.replace(/\/$/, "").split("/");
        if (parts.length >= 3 && parts.at(-2) === "skills") {
          const parentDir = parts.at(-3) || "";
          if (parentDir) {
            groupName =
              parentDir.charAt(0).toUpperCase() +
              parentDir.slice(1) +
              " Skills";
          }
        }
      }

      const targetGroup = groups[groupName] || [];
      if (!groups[groupName]) {
        groups[groupName] = targetGroup;
      }
      targetGroup.push(skill);
    }

    return Object.entries(groups).toSorted(([a], [b]) => {
      if (a === "Obra Superpowers") return -1;
      if (b === "Obra Superpowers") return 1;
      return a.localeCompare(b);
    });
  }, [installedSkills]);

  const groupedDiscoverSkills = useMemo(() => {
    const groups: Record<string, Skill[]> = {};
    for (const skill of skills) {
      let groupName = "Other Skills";

      if (skill.skillId && skill.skillId.includes("@")) {
        const parts = skill.skillId.split("@");
        groupName = parts[0] || "Unknown";
      } else if (skill.source) {
        groupName = skill.source;
      }

      const targetGroup = groups[groupName] || [];
      if (!groups[groupName]) {
        groups[groupName] = targetGroup;
      }
      targetGroup.push(skill);
    }

    return Object.entries(groups).toSorted(([a], [b]) => {
      if (a === "obra/superpowers") return -1;
      if (b === "obra/superpowers") return 1;
      return a.localeCompare(b);
    });
  }, [skills]);

  return (
    <div className="flex h-full flex-col px-6 py-5">
      <header className="mb-3 flex items-baseline gap-2">
        <h2 className="text-sm font-semibold">Skills</h2>
        <span className="text-xs text-muted-foreground">
          Manage skills for AI agents
        </span>
      </header>

      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => selectScope(null)}
            aria-pressed={activeScope === null}
            className={`flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition ${
              activeScope === null
                ? "border-primary/40 bg-primary/10 text-foreground"
                : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
            }`}
          >
            <Globe className="size-3.5" />
            Global (~)
          </button>

          {workspaces.map((ws) => {
            const selected = activeScope === ws.path;
            return (
              <div
                key={ws.id}
                className={`group flex items-center rounded-md border text-xs font-medium transition ${
                  selected
                    ? "border-primary/40 bg-primary/10 text-foreground"
                    : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                }`}
              >
                <button
                  type="button"
                  onClick={() => selectScope(ws.path)}
                  aria-pressed={selected}
                  title={
                    ws.exists
                      ? ws.displayPath
                      : `${ws.displayPath} (folder not found on disk)`
                  }
                  className="flex items-center gap-1.5 py-1 pr-1.5 pl-2.5"
                >
                  <Folder className="size-3.5 shrink-0" />
                  <span>{ws.name}</span>
                  {!ws.exists ? (
                    <span
                      className="size-1.5 rounded-full bg-amber-500"
                      aria-label="Folder missing"
                    />
                  ) : null}
                </button>
                <button
                  type="button"
                  onClick={() => void handleRemoveWorkspace(ws)}
                  aria-label={`Remove ${ws.name} workspace`}
                  title={`Unregister ${ws.name} from Atelier (keeps files on disk)`}
                  className="mr-1 rounded p-0.5 text-muted-foreground/60 opacity-0 transition group-hover:opacity-100 hover:bg-muted hover:text-foreground focus-visible:opacity-100"
                >
                  <X className="size-3" />
                </button>
              </div>
            );
          })}

          <button
            type="button"
            onClick={() => void handleAddWorkspace()}
            className="flex items-center gap-1 rounded-md border border-dashed px-2.5 py-1 text-xs text-muted-foreground transition hover:bg-muted/60 hover:text-foreground"
          >
            <FolderPlus className="size-3.5" />
            Add workspace
          </button>
        </div>

        <div className="flex items-center gap-2">
          {activeWorkspace ? (
            <span
              className="truncate font-mono text-xs text-muted-foreground"
              title={activeWorkspace.path}
            >
              {activeWorkspace.displayPath}
            </span>
          ) : null}
          {activeTab === "installed" && allScopeTargets.length > 1 ? (
            <button
              type="button"
              onClick={() => void handleUpdateAllScopes()}
              disabled={
                skillUpdates.checking ||
                skillUpdates.updating !== null ||
                skillUpdates.updatingAll !== null ||
                togglingSkillName !== null ||
                uninstallingSkillName !== null ||
                uninstallingGroupKey !== null ||
                movingKey !== null
              }
              title="Check and update skills across Global (~) and all existing workspaces"
              className={`flex shrink-0 items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition disabled:cursor-default disabled:opacity-60 ${
                skillUpdates.updatingAll
                  ? "border-primary/40 bg-primary/10 text-primary"
                  : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
              }`}
            >
              {skillUpdates.updatingAll ? (
                <RefreshCw className="size-3.5 animate-spin" />
              ) : (
                <ArrowUpCircle className="size-3.5" />
              )}
              <span>
                {skillUpdates.updatingAll
                  ? formatAllScopesProgress(skillUpdates.updatingAll)
                  : "Update all scopes"}
              </span>
            </button>
          ) : null}
        </div>
      </div>

      <Tabs
        value={activeTab}
        onValueChange={setActiveTab}
        className="flex flex-1 flex-col overflow-hidden"
      >
        <TabsList className="mb-3 grid w-64 grid-cols-2 self-start">
          <TabsTrigger value="installed">My Skills</TabsTrigger>
          <TabsTrigger value="discover">Discover</TabsTrigger>
        </TabsList>

        <TabsContent
          value="discover"
          className="m-0 flex flex-1 flex-col overflow-hidden border-none p-0 outline-none data-[state=inactive]:hidden"
        >
          <div className="mb-8 flex flex-wrap items-center gap-3">
            <div className="group relative w-full max-w-2xl">
              <div className="absolute -inset-0.5 rounded-xl bg-linear-to-r from-primary/30 to-violet-500/30 opacity-0 blur transition duration-500 group-focus-within:opacity-100"></div>
              <div className="relative flex items-center">
                <Search className="absolute left-4 h-5 w-5 text-muted-foreground" />
                <Input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search skills (e.g. react, postgres, review)..."
                  className="h-14 w-full rounded-xl border-muted bg-background pr-4 pl-12 text-base shadow-sm ring-offset-background transition-all focus-visible:ring-2 focus-visible:ring-primary/20"
                />
              </div>
            </div>
            <span className="rounded-md border bg-muted/40 px-2.5 py-1 text-xs text-muted-foreground">
              Installing into:{" "}
              <span className="font-medium text-foreground">
                {activeScopeLabel}
              </span>
            </span>
          </div>

          <div className="flex-1 overflow-y-auto pr-2">
            {isLoading && skills.length === 0 ? (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {Array.from({ length: 8 }).map((_, i) => (
                  <div
                    key={i}
                    className="h-[156px] animate-pulse rounded-xl border bg-muted/40"
                  />
                ))}
              </div>
            ) : error ? (
              <div className="flex h-64 flex-col items-center justify-center gap-3 rounded-xl border border-dashed bg-destructive/5 text-center text-destructive">
                <AlertCircle className="h-10 w-10 opacity-70" />
                <p className="text-sm font-medium">{error}</p>
              </div>
            ) : skills.length === 0 ? (
              <div className="flex h-64 flex-col items-center justify-center gap-4 rounded-xl border border-dashed bg-muted/20 text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-full bg-muted/50">
                  <Compass className="h-8 w-8 text-muted-foreground/60" />
                </div>
                <div className="max-w-[250px]">
                  <p className="text-sm font-medium text-muted-foreground">
                    {searchQuery.trim().length < 2
                      ? "Type at least 2 characters to discover new agent skills..."
                      : `No skills found matching "${searchQuery}"`}
                  </p>
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-10 pb-8">
                {groupedDiscoverSkills.map(([groupName, groupSkills]) => (
                  <div key={groupName} className="flex flex-col gap-4">
                    <div className="flex items-center gap-2 px-1">
                      <Folder className="h-5 w-5 text-primary/70" />
                      <h3 className="text-xl font-semibold tracking-tight">
                        {groupName}
                      </h3>
                      <span className="ml-2 flex h-5 min-w-[20px] items-center justify-center rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground">
                        {groupSkills.length}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                      {groupSkills.map((skill) => (
                        <div key={skill.id} className="relative">
                          <SkillListItem
                            skill={skill}
                            onInstall={handleInstall}
                          />
                          {installingSkillId === skill.skillId && (
                            <div className="absolute inset-0 flex items-center justify-center rounded-xl bg-background/50 backdrop-blur-[2px]">
                              <div className="flex items-center gap-2 rounded-full border bg-background px-4 py-2 shadow-lg">
                                <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
                                <span className="text-sm font-medium">
                                  Installing...
                                </span>
                              </div>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </TabsContent>

        <TabsContent
          value="installed"
          className="m-0 flex flex-1 flex-col overflow-hidden border-none p-0 outline-none data-[state=inactive]:hidden"
        >
          <div className="flex min-h-0 flex-1 flex-col">
            {isLoadingInstalled ? (
              <div className="flex flex-col gap-1.5">
                {Array.from({ length: 8 }).map((_, i) => (
                  <div
                    key={i}
                    className="h-8 animate-pulse rounded-md bg-muted/40"
                  />
                ))}
              </div>
            ) : installedError ? (
              <div className="flex h-64 flex-col items-center justify-center gap-3 rounded-xl border border-dashed bg-destructive/5 text-center text-destructive">
                <AlertCircle className="h-10 w-10 opacity-70" />
                <p className="text-sm font-medium">{installedError}</p>
              </div>
            ) : activeScope === null && installedSkills.length === 0 ? (
              <div className="flex h-64 flex-col items-center justify-center gap-4 rounded-xl border border-dashed bg-muted/20 text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-full bg-muted/50">
                  <Bot className="h-8 w-8 text-muted-foreground/60" />
                </div>
                <div className="max-w-[250px]">
                  <p className="text-sm font-medium text-muted-foreground">
                    You haven't installed any skills yet.
                  </p>
                </div>
              </div>
            ) : (
              <InstalledSkillsTable
                key={activeScope ?? "__global__"}
                workspacePath={activeScope}
                workspaceName={activeScopeLabel}
                groups={groupedInstalledSkills}
                agents={skillAgents}
                togglingSkillName={togglingSkillName}
                togglingGroupKey={togglingGroupKey}
                onSetEnabled={(skillNames, column, enabled, groupKey) =>
                  void handleSetEnabled(skillNames, column, enabled, groupKey)
                }
                uninstallingSkillName={uninstallingSkillName}
                uninstallingGroupKey={uninstallingGroupKey}
                onUninstall={(skillNames, groupKey) =>
                  void handleUninstall(skillNames, groupKey)
                }
                onSetPluginEnabled={(pluginId, agent, enabled, groupKey) =>
                  void handleSetPluginEnabled(
                    pluginId,
                    agent,
                    enabled,
                    groupKey,
                  )
                }
                onClearPluginOverride={(pluginId, groupKey) =>
                  void handleClearPluginOverride(pluginId, groupKey)
                }
                moveTargets={moveTargets}
                movingKey={movingKey}
                onMoveSkills={handleMoveSkills}
                onMoveFromGlobal={handleMoveFromGlobal}
                inheritedGlobal={inheritedGlobal}
                onJumpToGlobal={() => selectScope(null)}
                usage={skillUsage}
                meta={skillMeta}
                updates={skillUpdates}
                onUpdate={(skillNames) => void handleUpdate(skillNames)}
                refreshing={isRefreshing}
                onRefresh={() => void refreshInstalled()}
              />
            )}
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
