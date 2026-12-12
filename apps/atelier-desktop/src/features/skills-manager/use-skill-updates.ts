import { useCallback, useEffect, useRef, useState } from "react";

import type {
  AllScopesUpdateProgress,
  AllScopesUpdateResult,
  ScopeTarget,
} from "./workspace-scope";
import {
  checkSkillUpdates,
  listUnviewedSkillChanges,
  markSkillChangesViewed,
  updateSkill,
} from "../../lib/tauri";

export interface UpdateResult {
  failed: string[];
  /** Updated skills whose files really changed. */
  changed: string[];
}

export interface SkillUpdates {
  /** Skills with a newer version upstream; null until the first check ends. */
  outdated: Set<string> | null;
  checking: boolean;
  /** Why the last check failed (offline, GitHub rate limit…), else null. */
  error: string | null;
  /** The skill being updated right now in the active scope, else null. */
  updating: string | null;
  /** Progress of a cross-scope update run, else null. */
  updatingAll: AllScopesUpdateProgress | null;
  check: () => void;
  /** Updates in sequence (each rewrites the shared lock file). */
  update: (skillNames: string[]) => Promise<UpdateResult>;
  /** Checks and updates every given scope sequentially. */
  updateAllScopes: (scopes: ScopeTarget[]) => Promise<AllScopesUpdateResult>;
  /** Skills with a recent content change not yet looked at in the drawer. */
  changed: Set<string>;
  /** Re-reads `changed`; also notices updates run outside Atelier. */
  refreshChanged: () => void;
  /** The owner opened this skill's Changes tab. */
  markViewed: (skillName: string) => void;
}

function scopeKey(workspacePath: string | null): string {
  return workspacePath ?? "__global__";
}

/**
 * Asks skills.sh which skills are behind upstream for the active scope.
 * Checks once per scope when `active` first turns true in that scope, then
 * caches per scope so switching workspaces does not re-hit GitHub's API.
 */
export function useSkillUpdates(
  active: boolean,
  workspacePath: string | null = null,
): SkillUpdates {
  const key = scopeKey(workspacePath);
  const currentKeyRef = useRef(key);
  const currentWorkspaceRef = useRef(workspacePath);

  const [outdated, setOutdated] = useState<Set<string> | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updatingTarget, setUpdatingTarget] = useState<{
    key: string;
    name: string;
  } | null>(null);
  const [updatingAll, setUpdatingAll] =
    useState<AllScopesUpdateProgress | null>(null);
  const [changed, setChanged] = useState<Set<string>>(() => new Set());
  const updating = updatingTarget?.key === key ? updatingTarget.name : null;

  const runningAllRef = useRef(false);
  const checkedScopesRef = useRef<Set<string>>(new Set());
  const outdatedByScopeRef = useRef<Map<string, Set<string> | null>>(new Map());
  const errorByScopeRef = useRef<Map<string, string | null>>(new Map());
  const changedByScopeRef = useRef<Map<string, Set<string>>>(new Map());

  useEffect(() => {
    currentKeyRef.current = key;
    currentWorkspaceRef.current = workspacePath;
    setOutdated(outdatedByScopeRef.current.get(key) ?? null);
    setError(errorByScopeRef.current.get(key) ?? null);
    setChanged(changedByScopeRef.current.get(key) ?? new Set());
  }, [key, workspacePath]);

  const refreshChanged = useCallback(() => {
    const targetKey = currentKeyRef.current;
    const targetWorkspace = currentWorkspaceRef.current;
    listUnviewedSkillChanges(targetWorkspace)
      .then((names) => {
        const next = new Set(names);
        changedByScopeRef.current.set(targetKey, next);
        if (currentKeyRef.current === targetKey) {
          setChanged(next);
        }
      })
      .catch((error_: unknown) => {
        console.error("Failed to list skill content changes:", error_);
      });
  }, []);

  const markViewed = useCallback((skillName: string) => {
    const targetKey = currentKeyRef.current;
    const targetWorkspace = currentWorkspaceRef.current;
    setChanged((current) => {
      if (!current.has(skillName)) return current;
      const next = new Set(current);
      next.delete(skillName);
      changedByScopeRef.current.set(targetKey, next);
      return next;
    });
    markSkillChangesViewed(skillName, targetWorkspace).catch(
      (error_: unknown) => {
        console.error(`Failed to mark ${skillName} as viewed:`, error_);
      },
    );
  }, []);

  const check = useCallback(() => {
    const targetKey = currentKeyRef.current;
    const targetWorkspace = currentWorkspaceRef.current;
    setChecking(true);
    setError(null);
    errorByScopeRef.current.set(targetKey, null);
    checkSkillUpdates(targetWorkspace)
      .then((names) => {
        const next = new Set(names);
        outdatedByScopeRef.current.set(targetKey, next);
        if (currentKeyRef.current === targetKey) {
          setOutdated(next);
        }
      })
      .catch((error_: unknown) => {
        console.error("Failed to check skill updates:", error_);
        const msg = error_ instanceof Error ? error_.message : String(error_);
        errorByScopeRef.current.set(targetKey, msg);
        if (currentKeyRef.current === targetKey) {
          setError(msg);
        }
      })
      .finally(() => {
        if (currentKeyRef.current === targetKey) {
          setChecking(false);
        }
      });
  }, []);

  useEffect(() => {
    if (!active || checkedScopesRef.current.has(key)) return;
    checkedScopesRef.current.add(key);
    check();
    refreshChanged();
  }, [active, key, check, refreshChanged]);

  const update = useCallback(
    async (skillNames: string[]) => {
      const targetKey = currentKeyRef.current;
      const targetWorkspace = currentWorkspaceRef.current;
      const failed: string[] = [];
      const changedNow: string[] = [];
      try {
        for (const name of skillNames) {
          setUpdatingTarget({ key: targetKey, name });
          try {
            if (await updateSkill(name, targetWorkspace)) changedNow.push(name);
            const prev = outdatedByScopeRef.current.get(targetKey);
            if (prev) {
              const next = new Set(prev);
              next.delete(name);
              outdatedByScopeRef.current.set(targetKey, next);
              if (currentKeyRef.current === targetKey) {
                setOutdated(next);
              }
            }
          } catch (error_: unknown) {
            console.error(`Failed to update ${name}:`, error_);
            failed.push(name);
          }
        }
      } finally {
        setUpdatingTarget(null);
      }
      refreshChanged();
      return { failed, changed: changedNow };
    },
    [refreshChanged],
  );

  const updateAllScopes = useCallback(
    async (scopes: ScopeTarget[]): Promise<AllScopesUpdateResult> => {
      if (runningAllRef.current || scopes.length === 0) {
        return {
          checkedScopes: 0,
          updatedCount: 0,
          updatedScopes: [],
          changed: [],
          failed: [],
        };
      }
      runningAllRef.current = true;
      let checkedScopes = 0;
      let updatedCount = 0;
      const updatedScopesSet = new Set<string>();
      const changedAll: string[] = [];
      const failed: string[] = [];

      try {
        for (let i = 0; i < scopes.length; i += 1) {
          const scope = scopes[i];
          if (!scope) continue;
          const targetKey = scopeKey(scope.workspacePath);
          setUpdatingAll({
            phase: "checking",
            scopeLabel: scope.label,
            completedScopes: i,
            totalScopes: scopes.length,
          });

          let names: string[];
          try {
            names = await checkSkillUpdates(scope.workspacePath);
            checkedScopes += 1;
            checkedScopesRef.current.add(targetKey);
            const nextOutdated = new Set(names);
            outdatedByScopeRef.current.set(targetKey, nextOutdated);
            errorByScopeRef.current.set(targetKey, null);
            if (currentKeyRef.current === targetKey) {
              setOutdated(nextOutdated);
              setError(null);
            }
          } catch (error_: unknown) {
            console.error(
              `Failed to check updates for ${scope.label}:`,
              error_,
            );
            const msg =
              error_ instanceof Error ? error_.message : String(error_);
            errorByScopeRef.current.set(targetKey, msg);
            if (currentKeyRef.current === targetKey) {
              setError(msg);
            }
            failed.push(`${scope.label}: check failed`);
            continue;
          }

          if (names.length === 0) continue;
          let scopeUpdatedAny = false;
          for (const name of names) {
            setUpdatingTarget({ key: targetKey, name });
            setUpdatingAll({
              phase: "updating",
              scopeLabel: scope.label,
              skillName: name,
              completedScopes: i,
              totalScopes: scopes.length,
            });
            try {
              const didChange = await updateSkill(name, scope.workspacePath);
              updatedCount += 1;
              scopeUpdatedAny = true;
              updatedScopesSet.add(scope.label);
              if (didChange) {
                changedAll.push(`${name} (${scope.label})`);
              }
              const prev = outdatedByScopeRef.current.get(targetKey);
              if (prev) {
                const next = new Set(prev);
                next.delete(name);
                outdatedByScopeRef.current.set(targetKey, next);
                if (currentKeyRef.current === targetKey) {
                  setOutdated(next);
                }
              }
            } catch (error_: unknown) {
              console.error(
                `Failed to update ${name} in ${scope.label}:`,
                error_,
              );
              failed.push(`${name} (${scope.label})`);
            }
          }
          setUpdatingTarget(null);
          if (scopeUpdatedAny) {
            try {
              const changedNames = await listUnviewedSkillChanges(
                scope.workspacePath,
              );
              const nextChanged = new Set(changedNames);
              changedByScopeRef.current.set(targetKey, nextChanged);
              if (currentKeyRef.current === targetKey) {
                setChanged(nextChanged);
              }
            } catch (error_: unknown) {
              console.error(
                `Failed to list skill content changes for ${scope.label}:`,
                error_,
              );
            }
          }
        }
      } finally {
        setUpdatingTarget(null);
        setUpdatingAll(null);
        runningAllRef.current = false;
      }

      return {
        checkedScopes,
        updatedCount,
        updatedScopes: [...updatedScopesSet],
        changed: changedAll,
        failed,
      };
    },
    [],
  );

  return {
    outdated,
    checking,
    error,
    updating,
    updatingAll,
    check,
    update,
    updateAllScopes,
    changed,
    refreshChanged,
    markViewed,
  };
}
