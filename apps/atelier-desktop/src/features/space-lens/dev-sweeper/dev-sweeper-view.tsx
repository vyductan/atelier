import { invoke } from "@tauri-apps/api/core";
import { confirm, message, open } from "@tauri-apps/plugin-dialog";
import { Eraser } from "lucide-react";

import { useEffect, useState } from "react";

import { trashPaths } from "../lib/disk-usage-bar";
import { formatBytes } from "../lib/format-bytes";
import { ScanMetaNotice, useRecentPaths } from "../lib/scan-cache";
import type { CachedScan, ScanMeta } from "../lib/scan-cache";
import { toast } from "../lib/toast";
import { AutoCleanSettings } from "./auto-clean-settings";
import { GarbageTree } from "./garbage-group-list";
import { buildGarbageTree, groupGarbageByProject } from "./group-garbage";
import type { ProjectGarbage } from "./group-garbage";

export function DevSweeperView() {
  const [targetPath, setTargetPath] = useState("/Users/vyductan/Developer");
  const [items, setItems] = useState<ProjectGarbage[]>([]);
  const [loading, setLoading] = useState(false);
  const [checkedItems, setCheckedItems] = useState<Set<string>>(new Set());
  const [isDeleting, setIsDeleting] = useState(false);
  const [scannedRoot, setScannedRoot] = useState("");
  const [scanMeta, setScanMeta] = useState<ScanMeta | null>(null);
  const { recent, remember } = useRecentPaths("devSweeperHistory");
  const groups = groupGarbageByProject(items);
  const tree = buildGarbageTree(groups, scannedRoot);

  // Restore the last scan (also survives switching tabs, which unmounts this view).
  useEffect(() => {
    invoke<CachedScan<ProjectGarbage[]> | null>("load_dev_sweeper_cache")
      .then((cached) => {
        if (!cached) return;
        setItems((cur) => (cur.length ? cur : cached.data));
        setTargetPath(cached.root);
        setScannedRoot(cached.root);
        setScanMeta({ scannedAt: cached.scanned_at, prunedBelow: 0, fromCache: true });
      })
      .catch((e) => console.error("load_dev_sweeper_cache", e));
  }, []);

  const handleBrowse = async () => {
    try {
      const selected = await open({
        directory: true,
        multiple: false,
        defaultPath: targetPath,
      });
      if (selected && typeof selected === "string") {
        setTargetPath(selected);
      }
    } catch (error) {
      console.error(error);
    }
  };

  const handleScan = async (path: string = targetPath) => {
    if (!path) return;
    setTargetPath(path);
    setLoading(true);
    setItems([]);
    setCheckedItems(new Set());
    try {
      const result: ProjectGarbage[] = await invoke("scan_project_garbage", { path });
      setItems(result);
      setScannedRoot(path);
      setScanMeta({ scannedAt: Date.now(), prunedBelow: 0, fromCache: false });
      remember(path);
    } catch (error) {
      console.error(error);
      alert("Error scanning projects: " + error);
    } finally {
      setLoading(false);
    }
  };

  const toggleAll = () => {
    if (checkedItems.size === items.length) {
      setCheckedItems(new Set());
    } else {
      setCheckedItems(new Set(items.map((i) => i.path)));
    }
  };

  const handleClean = async () => {
    if (checkedItems.size === 0) return;

    const isConfirmed = await confirm(
      `Are you sure you want to permanently delete ${checkedItems.size} folders?`,
      {
        title: "Clean Project Garbage",
        kind: "warning",
      },
    );

    if (!isConfirmed) return;

    setIsDeleting(true);
    try {
      const paths = [...checkedItems];
      await trashPaths(items.filter((i) => checkedItems.has(i.path)));
      invoke("remove_from_dev_sweeper_cache", { paths }).catch((e) =>
        console.error("remove_from_dev_sweeper_cache", e),
      );

      // Remove deleted items from UI
      setItems((prev) => prev.filter((item) => !checkedItems.has(item.path)));
      setCheckedItems(new Set());

      toast(`Đã chuyển ${paths.length} thư mục vào Thùng rác`);
    } catch (error) {
      console.error(error);
      await message("Error during cleanup: " + error, {
        title: "Error",
        kind: "error",
      });
    } finally {
      setIsDeleting(false);
    }
  };

  const totalCheckedSize = items
    .filter((f) => checkedItems.has(f.path))
    .reduce((sum, f) => sum + f.size, 0);

  return (
    <div className="animate-in fade-in flex h-full min-h-0 flex-col gap-4 duration-300">
      <AutoCleanSettings />
      <div className="bg-card border-border/50 flex flex-col gap-2 rounded-xl border p-3 shadow-sm">
        <div className="flex gap-2">
          <input
            className="border-input bg-background text-foreground flex-1 rounded border px-2.5 py-1.5 text-sm shadow-sm"
            value={targetPath}
            onChange={(e) => setTargetPath(e.currentTarget.value)}
            placeholder="Enter an absolute directory path to scan for project garbage..."
            onKeyDown={(e) => e.key === "Enter" && void handleScan()}
          />
          <button
            className="bg-secondary hover:bg-secondary/80 text-secondary-foreground border-border cursor-pointer rounded border px-3 py-1.5 text-sm font-medium shadow-sm transition-colors"
            onClick={handleBrowse}
          >
            Browse...
          </button>
          <button
            className="bg-primary hover:bg-primary/90 text-primary-foreground cursor-pointer rounded px-4 py-1.5 text-sm font-medium shadow-sm transition-colors disabled:opacity-50"
            onClick={() => void handleScan()}
            disabled={loading}
          >
            {loading ? "Scanning..." : "Find Garbage"}
          </button>
        </div>
        <p className="text-muted-foreground text-xs">
          Scans for leftover build artifacts and dependency folders like <code className="bg-muted px-1 rounded">node_modules</code>, <code className="bg-muted px-1 rounded">target</code>, <code className="bg-muted px-1 rounded">dist</code>, <code className="bg-muted px-1 rounded">.next</code>, etc.
        </p>
        {recent.length > 0 && (
          <div className="text-muted-foreground flex flex-wrap items-center gap-1.5 text-xs">
            <span className="font-medium">Recent:</span>
            {recent.map((r) => (
              <button
                key={r}
                title={r}
                disabled={loading}
                onClick={() => void handleScan(r)}
                className="bg-muted hover:bg-muted/80 text-foreground border-border/50 cursor-pointer rounded border px-1.5 py-0.5 disabled:opacity-50"
              >
                {r.split("/").filter(Boolean).pop() || r}
              </button>
            ))}
          </div>
        )}
        {scanMeta && items.length > 0 && !loading && (
          <ScanMetaNotice meta={scanMeta} onRescan={() => void handleScan(scannedRoot)} />
        )}
      </div>

      <div className="border-border/50 bg-card flex flex-1 flex-col overflow-hidden rounded-xl border shadow-sm">
        <div className="border-border/50 bg-muted/40 flex items-center justify-between border-b px-3 py-2">
          <h3 className="flex items-center gap-2 text-sm font-semibold">
            <span>Found Garbage</span>
            {items.length > 0 && (
              <span className="bg-muted text-muted-foreground rounded-full px-2 py-0.5 text-xs font-normal">
                {groups.length} apps · {items.length} items ·{" "}
                {formatBytes(items.reduce((sum, i) => sum + i.size, 0))}
              </span>
            )}
          </h3>
          {items.length > 0 && (
            <button
              onClick={toggleAll}
              className="text-primary hover:text-primary/80 text-xs font-medium transition-colors cursor-pointer"
            >
              {checkedItems.size === items.length ? "Deselect All" : "Select All"}
            </button>
          )}
        </div>

        <div className="flex-1 overflow-y-auto">
          {loading && (
            <div className="text-muted-foreground flex h-full animate-pulse items-center justify-center">
              Scanning directories... This might take a minute.
            </div>
          )}

          {!loading && items.length === 0 && (
            <div className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2">
              <Eraser className="h-12 w-12 opacity-20" />
              <p>No project garbage found or not scanned yet.</p>
            </div>
          )}

          {!loading && items.length > 0 && (
            <GarbageTree
              nodes={tree}
              checked={checkedItems}
              onCheckedChange={setCheckedItems}
            />
          )}
        </div>

        {items.length > 0 && (
          <div className="border-border/50 bg-muted/40 flex items-center justify-between border-t px-3 py-2">
            <div className="text-xs font-medium">
              {checkedItems.size} items selected
              {totalCheckedSize > 0 && (
                <span className="bg-background text-muted-foreground ml-2 rounded-full border px-2 py-0.5 shadow-sm">
                  {formatBytes(totalCheckedSize)} to free
                </span>
              )}
            </div>
            <button
              onClick={handleClean}
              disabled={checkedItems.size === 0 || isDeleting}
              className="bg-destructive hover:bg-destructive/90 text-destructive-foreground flex items-center gap-2 rounded-md px-4 py-1.5 text-sm font-medium shadow-sm transition-all disabled:opacity-50"
            >
              {isDeleting ? "Cleaning..." : "Clean Selected"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
