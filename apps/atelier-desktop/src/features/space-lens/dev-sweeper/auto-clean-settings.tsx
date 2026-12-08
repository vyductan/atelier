import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirm, message } from "@tauri-apps/plugin-dialog";
import { ChevronDown, Clock } from "lucide-react";

import { formatBytes } from "../lib/format-bytes";

type CleanedItem = {
  path: string;
  kind: string;
  project: string;
  size: number;
  idle_days: number;
};

type AutoCleanReport = {
  ran_at: number;
  dry_run: boolean;
  items: CleanedItem[];
  freed: number;
  skipped_active: number;
  errors: string[];
};

type AutoCleanConfig = {
  enabled: boolean;
  roots: string[];
  stale_days: number;
  kinds: string[];
  last_run?: number | null;
  last_report?: AutoCleanReport | null;
};

type AgentStatus = {
  installed: boolean;
  program: string | null;
  program_exists: boolean;
};

/** Folder names the backend may remove; `slow` ones are costly to rebuild. */
const KIND_OPTIONS: { kind: string; label: string; slow?: boolean }[] = [
  { kind: ".next", label: ".next (Next.js)" },
  { kind: ".turbo", label: ".turbo (Turborepo)" },
  { kind: ".svelte-kit", label: ".svelte-kit" },
  { kind: ".expo", label: ".expo" },
  { kind: "target", label: "target (Rust)" },
  { kind: "DerivedData", label: "DerivedData (Xcode)" },
  { kind: "dist", label: "dist" },
  { kind: "build", label: "build" },
  { kind: "node_modules", label: "node_modules", slow: true },
  { kind: "Pods", label: "Pods (CocoaPods)", slow: true },
];

function formatDate(secs: number) {
  return new Date(secs * 1000).toLocaleString();
}

export function AutoCleanSettings() {
  const [config, setConfig] = useState<AutoCleanConfig | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"preview" | "clean" | null>(null);
  const [preview, setPreview] = useState<AutoCleanReport | null>(null);
  const [agent, setAgent] = useState<AgentStatus | null>(null);

  const reload = async () => {
    const [c, a] = await Promise.all([
      invoke<AutoCleanConfig>("get_auto_clean_config"),
      invoke<AgentStatus>("get_launch_agent_status"),
    ]);
    setConfig(c);
    setAgent(a);
    setDirty(false);
  };

  useEffect(() => {
    let cancelled = false;
    const fetchState = async () => {
      const [c, a] = await Promise.all([
        invoke<AutoCleanConfig>("get_auto_clean_config"),
        invoke<AgentStatus>("get_launch_agent_status"),
      ]);
      if (cancelled) return;
      setConfig(c);
      setAgent(a);
      setDirty(false);
    };
    void fetchState();
    // Runs happen in the launchd agent, outside this window; pick up its
    // latest report whenever the user comes back to the app.
    const onFocus = () => void fetchState();
    window.addEventListener("focus", onFocus);
    return () => {
      cancelled = true;
      window.removeEventListener("focus", onFocus);
    };
  }, []);

  if (!config) return null;

  const update = (patch: Partial<AutoCleanConfig>) => {
    setConfig({ ...config, ...patch });
    setDirty(true);
    setPreview(null);
  };

  /** Saving also installs/removes the background agent; surface its errors. */
  const save = async (next: AutoCleanConfig = config) => {
    try {
      await invoke("set_auto_clean_config", { config: next });
      setDirty(false);
    } catch (error) {
      await message(`Settings saved, but the background job could not be set up:\n${error}`, {
        title: "Auto-clean",
        kind: "error",
      });
    }
    setAgent(await invoke<AgentStatus>("get_launch_agent_status"));
  };

  const toggleEnabled = async () => {
    if (config.enabled) {
      const next = { ...config, enabled: false };
      setConfig(next);
      await save(next);
      return;
    }

    // Turning on cleans immediately (the agent runs at load and has never
    // run before), so show what that first run will delete and ask first.
    setBusy("preview");
    let first: AutoCleanReport;
    try {
      if (dirty) await save({ ...config, enabled: false });
      first = await invoke<AutoCleanReport>("run_auto_clean", { dryRun: true });
    } catch (error) {
      await message(String(error), { title: "Auto-clean", kind: "error" });
      return;
    } finally {
      setBusy(null);
    }
    setPreview(first);

    const ok = await confirm(
      first.items.length > 0
        ? `Turning this on deletes ${first.items.length} build folders (${formatBytes(first.freed)}) right away — see the list under Settings. ` +
            `After that it runs daily for projects idle ${config.stale_days}+ days. Folders are deleted permanently and rebuilt when you next run the project.`
        : `Nothing is idle yet. Auto-clean will run daily for projects idle ${config.stale_days}+ days, deleting build folders permanently.`,
      { title: "Turn on auto-clean?", kind: "warning", okLabel: "Turn on" },
    );
    if (!ok) {
      setExpanded(true); // leave the preview visible so the user can adjust
      return;
    }
    const next = { ...config, enabled: true };
    setConfig(next);
    await save(next);
  };

  const reinstallAgent = async () => {
    try {
      await invoke("reinstall_launch_agent");
    } catch (error) {
      await message(String(error), { title: "Auto-clean", kind: "error" });
    }
    setAgent(await invoke<AgentStatus>("get_launch_agent_status"));
  };

  const agentBroken = config.enabled && (!agent?.installed || !agent.program_exists);

  const toggleKind = (kind: string) =>
    update({
      kinds: config.kinds.includes(kind)
        ? config.kinds.filter((k) => k !== kind)
        : [...config.kinds, kind],
    });

  const runPreview = async () => {
    setBusy("preview");
    try {
      if (dirty) await save();
      setPreview(await invoke<AutoCleanReport>("run_auto_clean", { dryRun: true }));
    } catch (error) {
      await message(String(error), { title: "Error", kind: "error" });
    } finally {
      setBusy(null);
    }
  };

  const runNow = async () => {
    const ok = await confirm(
      `Permanently delete build folders in projects idle for ${config.stale_days}+ days? They are rebuilt the next time you run the project.`,
      { title: "Clean now", kind: "warning" },
    );
    if (!ok) return;
    setBusy("clean");
    try {
      if (dirty) await save();
      const report = await invoke<AutoCleanReport>("run_auto_clean", { dryRun: false });
      setPreview(null);
      await reload();
      await message(
        `Freed ${formatBytes(report.freed)} from ${report.items.length} folders.` +
          (report.errors.length ? `\n${report.errors.length} could not be deleted.` : ""),
        { title: "Cleanup complete", kind: "info" },
      );
    } catch (error) {
      await message(String(error), { title: "Error", kind: "error" });
    } finally {
      setBusy(null);
    }
  };

  const last = config.last_report;

  return (
    <div className="bg-card border-border/50 flex flex-col gap-4 rounded-xl border p-4 shadow-sm">
      <div className="flex items-center gap-3">
        <label className="flex cursor-pointer items-center gap-2 font-medium">
          <input
            type="checkbox"
            checked={config.enabled}
            onChange={toggleEnabled}
            className="text-primary focus:ring-primary h-4 w-4 cursor-pointer rounded border-gray-300"
          />
          <Clock className="h-4 w-4" />
          Auto-clean idle projects
        </label>
        <span className="text-muted-foreground flex-1 truncate text-sm">
          {config.enabled
            ? `Daily in the background (even when Space Lens is closed), projects untouched for ${config.stale_days}+ days`
            : "Off"}
          {last &&
            ` · Last run ${formatDate(last.ran_at)}, freed ${formatBytes(last.freed)}`}
        </span>
        <button
          onClick={() => setExpanded(!expanded)}
          className="text-primary hover:text-primary/80 flex cursor-pointer items-center gap-1 text-sm font-medium"
        >
          Settings
          <ChevronDown className={`h-4 w-4 transition-transform ${expanded ? "rotate-180" : ""}`} />
        </button>
      </div>

      {agentBroken && (
        <div className="border-destructive/40 bg-destructive/10 flex items-center gap-3 rounded-lg border px-3 py-2 text-sm">
          <span className="flex-1">
            {agent?.installed
              ? `The background job points to an app that no longer exists (${agent.program}), so it is not running.`
              : "The background job is not installed, so auto-clean only runs when you click Clean now."}
          </span>
          <button
            onClick={reinstallAgent}
            className="bg-background hover:bg-muted cursor-pointer rounded border px-3 py-1 font-medium"
          >
            Fix
          </button>
        </div>
      )}

      {expanded && (
        <div className="flex flex-col gap-4 border-t pt-4">
          <div className="grid grid-cols-[160px_1fr] items-start gap-x-4 gap-y-3 text-sm">
            <span className="text-muted-foreground pt-2">Idle for at least</span>
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={1}
                value={config.stale_days}
                onChange={(e) =>
                  update({ stale_days: Math.max(1, Number(e.currentTarget.value) || 1) })
                }
                className="border-input bg-background w-20 rounded border px-2 py-1.5 shadow-sm"
              />
              <span>days</span>
            </div>

            <span className="text-muted-foreground pt-2">Folders to watch</span>
            <textarea
              rows={Math.max(2, config.roots.length)}
              value={config.roots.join("\n")}
              onChange={(e) =>
                update({
                  roots: e.currentTarget.value
                    .split("\n")
                    .map((r) => r.trim())
                    .filter(Boolean),
                })
              }
              placeholder="One absolute path per line"
              className="border-input bg-background rounded border px-3 py-2 font-mono text-xs shadow-sm"
            />

            <span className="text-muted-foreground pt-1">Remove</span>
            <div className="flex flex-wrap gap-x-4 gap-y-2">
              {KIND_OPTIONS.map(({ kind, label, slow }) => (
                <label key={kind} className="flex cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={config.kinds.includes(kind)}
                    onChange={() => toggleKind(kind)}
                    className="h-3.5 w-3.5 cursor-pointer rounded border-gray-300"
                  />
                  <code className="bg-muted rounded px-1">{label}</code>
                  {slow && <span className="text-muted-foreground text-xs">(slow to reinstall)</span>}
                </label>
              ))}
            </div>
          </div>

          <p className="text-muted-foreground text-xs">
            A project counts as idle when none of its files, its git history, or the build folder
            itself changed in that time, so projects with a running dev server are never touched.
            Folders are deleted permanently (not moved to Trash) so the space is freed right away.
            Runs through a macOS background job (launchd) that checks hourly and cleans at most
            once a day; its log is in{" "}
            <code className="bg-muted rounded px-1">
              ~/Library/Application Support/com.vyductan.spacelens/auto-clean.log
            </code>
            .
          </p>

          <div className="flex items-center gap-2">
            <button
              onClick={() => void save()}
              disabled={!dirty}
              className="bg-secondary hover:bg-secondary/80 border-border cursor-pointer rounded border px-4 py-1.5 text-sm font-medium shadow-sm disabled:opacity-50"
            >
              Save
            </button>
            <button
              onClick={runPreview}
              disabled={busy !== null}
              className="bg-secondary hover:bg-secondary/80 border-border cursor-pointer rounded border px-4 py-1.5 text-sm font-medium shadow-sm disabled:opacity-50"
            >
              {busy === "preview" ? "Checking..." : "Preview"}
            </button>
            <button
              onClick={runNow}
              disabled={busy !== null}
              className="bg-destructive hover:bg-destructive/90 text-destructive-foreground cursor-pointer rounded px-4 py-1.5 text-sm font-medium shadow-sm disabled:opacity-50"
            >
              {busy === "clean" ? "Cleaning..." : "Clean now"}
            </button>
          </div>

          {preview && (
            <div className="bg-muted/40 rounded-lg border p-3 text-sm">
              <p className="mb-2 font-medium">
                Would free {formatBytes(preview.freed)} from {preview.items.length} folders
                <span className="text-muted-foreground font-normal">
                  {" "}
                  · {preview.skipped_active} kept (recently active)
                </span>
              </p>
              <ul className="max-h-48 space-y-1 overflow-y-auto">
                {preview.items.map((item) => (
                  <li key={item.path} className="flex gap-3 text-xs">
                    <span className="w-16 shrink-0 text-right font-mono">
                      {formatBytes(item.size, 1)}
                    </span>
                    <span className="text-muted-foreground w-20 shrink-0">
                      idle {item.idle_days}d
                    </span>
                    <span className="truncate" title={item.path}>
                      {item.path}
                    </span>
                  </li>
                ))}
              </ul>
              {preview.errors.map((e) => (
                <p key={e} className="text-destructive mt-1 text-xs">
                  {e}
                </p>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
