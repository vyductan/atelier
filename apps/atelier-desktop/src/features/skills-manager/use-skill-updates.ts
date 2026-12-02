import { useCallback, useEffect, useRef, useState } from "react";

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
  /** The skill being updated right now, else null. */
  updating: string | null;
  check: () => void;
  /** Updates in sequence (each rewrites the shared lock file). */
  update: (skillNames: string[]) => Promise<UpdateResult>;
  /** Skills with a recent content change not yet looked at in the drawer. */
  changed: Set<string>;
  /** Re-reads `changed`; also notices updates run outside Atelier. */
  refreshChanged: () => void;
  /** The owner opened this skill's Changes tab. */
  markViewed: (skillName: string) => void;
}

/**
 * Asks skills.sh which skills are behind upstream. It checks once when
 * `active` first turns true, then only on request: every check is one GitHub
 * API call per source repo, and unauthenticated calls cap at 60 an hour.
 */
export function useSkillUpdates(active: boolean): SkillUpdates {
  const [outdated, setOutdated] = useState<Set<string> | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState<string | null>(null);
  const [changed, setChanged] = useState<Set<string>>(() => new Set());
  const checked = useRef(false);

  const refreshChanged = useCallback(() => {
    listUnviewedSkillChanges()
      .then((names) => setChanged(new Set(names)))
      .catch((error_: unknown) => {
        console.error("Failed to list skill content changes:", error_);
      });
  }, []);

  const markViewed = useCallback((skillName: string) => {
    setChanged((current) => {
      if (!current.has(skillName)) return current;
      const next = new Set(current);
      next.delete(skillName);
      return next;
    });
    markSkillChangesViewed(skillName).catch((error_: unknown) => {
      console.error(`Failed to mark ${skillName} as viewed:`, error_);
    });
  }, []);

  const check = useCallback(() => {
    setChecking(true);
    setError(null);
    checkSkillUpdates()
      .then((names) => setOutdated(new Set(names)))
      .catch((error_: unknown) => {
        console.error("Failed to check skill updates:", error_);
        setError(error_ instanceof Error ? error_.message : String(error_));
      })
      .finally(() => setChecking(false));
  }, []);

  useEffect(() => {
    if (!active || checked.current) return;
    checked.current = true;
    check();
    refreshChanged();
  }, [active, check, refreshChanged]);

  const update = useCallback(async (skillNames: string[]) => {
    const failed: string[] = [];
    const changedNow: string[] = [];
    for (const name of skillNames) {
      setUpdating(name);
      try {
        if (await updateSkill(name)) changedNow.push(name);
        setOutdated((current) => {
          if (!current) return current;
          const next = new Set(current);
          next.delete(name);
          return next;
        });
      } catch (error_: unknown) {
        console.error(`Failed to update ${name}:`, error_);
        failed.push(name);
      }
    }
    setUpdating(null);
    refreshChanged();
    return { failed, changed: changedNow };
  }, [refreshChanged]);

  return {
    outdated,
    checking,
    error,
    updating,
    check,
    update,
    changed,
    refreshChanged,
    markViewed,
  };
}
