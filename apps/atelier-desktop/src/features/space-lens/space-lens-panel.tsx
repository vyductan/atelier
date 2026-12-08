import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import {
  Eraser,
  FolderTree,
  PieChart,
  Trash2,
} from "lucide-react";
import { ResponsiveContainer, Tooltip, Treemap } from "recharts";

import { useEffect, useState } from "react";

import { AppUninstallerView } from "./app-uninstaller/app-uninstaller-view";
import { DevSweeperView } from "./dev-sweeper/dev-sweeper-view";
import { DiskUsageBar, trashPaths } from "./lib/disk-usage-bar";
import { formatBytes } from "./lib/format-bytes";
import { ScanMetaNotice, usePersistentState, useRecentPaths } from "./lib/scan-cache";
import type { CachedScan, ScanMeta } from "./lib/scan-cache";
import { Toaster } from "./lib/toast";
import type { FileNode } from "./types";



const CustomizedContent = (props: {
  depth?: number;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  name?: string;
  path?: string;
  is_dir?: boolean;
  onItemClick?: (path: string) => void;
}) => {
  const {
    depth = 0,
    x = 0,
    y = 0,
    width = 0,
    height = 0,
    name = "",
    path = "",
    is_dir = false,
    onItemClick,
  } = props;

  // Choose colors based on depth to create a nice visual scale
  const colors = ["#2563eb", "#3b82f6", "#60a5fa", "#93c5fd", "#bfdbfe"];
  const color = colors[Math.min(depth, colors.length - 1)];
  const clipId = `clip-${name}-${x}-${y}`.replaceAll(/[^a-zA-Z0-9-]/g, "");

  return (
    <g
      onClick={(e) => {
        e.stopPropagation();
        if (is_dir && path && !path.endsWith("__others__") && onItemClick) {
          onItemClick(path);
        }
      }}
      style={{ cursor: is_dir ? "pointer" : "default" }}
    >
      <defs>
        <clipPath id={clipId}>
          <rect x={x} y={y} width={width} height={height} />
        </clipPath>
      </defs>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        style={{
          fill: color,
          stroke: "hsl(var(--background))",
          strokeWidth: 2 / (depth + 1e-10),
          strokeOpacity: 1,
        }}
      />
      {width > 80 && height > 30 && (
        <text
          clipPath={`url(#${clipId})`}
          x={x + 8}
          y={y + 20}
          fill="#ffffff"
          fontSize={13}
          fillOpacity={0.9}
          className="pointer-events-none font-medium drop-shadow-sm"
        >
          {name}
        </text>
      )}
    </g>
  );
};

// --- Miller Columns Component ---
function MillerColumns({
  rootData,
  onDelete,
}: {
  rootData: FileNode;
  onDelete: (path: string) => void;
}) {
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);

  const columns: FileNode[][] = [rootData.children || []];
  let currentChildren = rootData.children;

  for (const selectedPath of selectedPaths) {
    if (!currentChildren) break;
    const selectedTarget = currentChildren.find((c) => c.path === selectedPath);
    if (selectedTarget && selectedTarget.children) {
      columns.push(selectedTarget.children);
      currentChildren = selectedTarget.children;
    } else {
      break;
    }
  }

  const lastSelectedPath =
    selectedPaths.length > 0
      ? (selectedPaths.at(-1) ?? rootData.path)
      : rootData.path;

  return (
    <div className="bg-card border-border/50 animate-in fade-in flex h-full flex-col overflow-hidden rounded-xl border shadow-sm duration-300">
      <div className="no-scrollbar flex flex-1 overflow-x-auto">
        {columns.map((colData, colIndex) => (
          <div
            key={colIndex}
            className="border-border/50 bg-background/50 flex h-full w-[280px] min-w-[280px] flex-col overflow-y-auto border-r"
          >
            {colData.map((node) => {
              const isSelected = selectedPaths[colIndex] === node.path;
              return (
                <div
                  key={node.path}
                  onClick={() => {
                    const newSelected = selectedPaths.slice(0, colIndex);
                    newSelected.push(node.path);
                    setSelectedPaths(newSelected);
                  }}
                  onDoubleClick={() => {
                    if (!node.is_dir) return;
                    // Can't directly "drill down" as root in Miller view, we just expand it.
                    // If preferred, we could `handleScan(node.path)` to reset root.
                  }}
                  className={`flex cursor-pointer items-center justify-between px-3 py-1.5 text-sm transition-colors select-none ${isSelected ? "bg-primary text-primary-foreground" : "hover:bg-muted text-foreground"}`}
                >
                  <div className="flex items-center gap-2 truncate pr-2">
                    <span className="flex-shrink-0 opacity-80">
                      {node.is_dir ? "📁" : "📄"}
                    </span>
                    <span className="truncate">{node.name}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1 text-xs opacity-80">
                    <span>{formatBytes(node.size, 0)}</span>
                    {node.is_dir && <span className="">›</span>}
                  </div>
                </div>
              );
            })}
          </div>
        ))}
      </div>

      <div className="border-border/50 bg-muted/20 flex items-center justify-between border-t p-3">
        <div
          className="text-muted-foreground max-w-[60%] truncate text-sm font-medium"
          title={lastSelectedPath}
        >
          {lastSelectedPath}
        </div>
        <div className="flex shrink-0 gap-3">
          <button
            className="bg-secondary border-border hover:bg-secondary/80 text-secondary-foreground cursor-pointer rounded-md border px-4 py-1.5 text-sm font-medium transition-colors"
            onClick={() => {
              navigator.clipboard.writeText(lastSelectedPath);
            }}
          >
            Copy Path
          </button>
          {lastSelectedPath !== rootData.path &&
            !lastSelectedPath.endsWith("__others__") && (
              <button
                className="bg-destructive hover:bg-destructive/90 text-destructive-foreground cursor-pointer rounded-md px-4 py-1.5 text-sm font-medium shadow-sm transition-colors"
                onClick={() => onDelete(lastSelectedPath)}
              >
                Delete permanently
              </button>
            )}
        </div>
      </div>
    </div>
  );
}

function findNodeSize(node: FileNode, path: string): number | undefined {
  if (node.path === path) return node.size;
  for (const c of node.children ?? []) {
    if (path === c.path || path.startsWith(c.path.replace(/\/+$/, "") + "/")) {
      return findNodeSize(c, path);
    }
  }
  return undefined;
}

// --- Helper logic to optimistically remove deleted node from tree ---
function removeNodeAndUpdateSize(
  root: FileNode,
  pathToDelete: string,
): FileNode | null {
  if (root.path === pathToDelete) {
    return null; // Root deleted
  }

  if (!root.children) return root;

  let sizeReduction = 0;
  const newChildren = root.children.filter((child) => {
    if (child.path === pathToDelete) {
      sizeReduction = child.size;
      return false; // Remove this child
    }
    return true;
  });

  if (sizeReduction === 0) {
    const updatedChildren = [];
    for (const child of newChildren) {
      const oldSize = child.size;
      const updatedChild = removeNodeAndUpdateSize(child, pathToDelete);
      if (updatedChild) {
        updatedChildren.push(updatedChild);
        if (updatedChild.size < oldSize) {
          sizeReduction += oldSize - updatedChild.size;
        }
      }
    }
    return {
      ...root,
      size: root.size - sizeReduction,
      children: updatedChildren,
    };
  }

  return {
    ...root,
    size: root.size - sizeReduction,
    children: newChildren,
  };
}

export function SpaceLensPanel() {
  const [targetPath, setTargetPath] = useState("/Users/vyductan");
  const [data, setData] = useState<FileNode | null>(null);
  const [loading, setLoading] = useState(false);
  const [deletingPath, setDeletingPath] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [viewMode, setViewMode] = usePersistentState(
    "spaceLensViewMode",
    ["space-lens", "file-browser", "app-uninstaller", "dev-sweeper"] as const,
    "file-browser",
  );
  const { recent: history, remember: rememberPath } = useRecentPaths("spaceLensHistory");
  const [scanMeta, setScanMeta] = useState<ScanMeta | null>(null);

  // Show the last scan (saved by Rust after every scan) until the user rescans.
  useEffect(() => {
    invoke<CachedScan<FileNode> | null>("load_space_lens_cache")
      .then((cached) => {
        if (!cached) return;
        setData((cur) => cur ?? cached.data);
        setTargetPath(cached.root);
        setScanMeta({ scannedAt: cached.scanned_at, prunedBelow: cached.pruned_below, fromCache: true });
      })
      .catch((e) => console.error("load_space_lens_cache", e));
  }, []);

  async function handleScan(path: string = targetPath) {
    if (!path) return;
    setLoading(true);
    try {
      const result: FileNode = await invoke("scan_path", { path });
      setData(result);
      setTargetPath(path);
      setScanMeta({ scannedAt: Date.now(), prunedBelow: 0, fromCache: false });
      rememberPath(path);
    } catch (error) {
      console.error(error);
      alert("Error scanning path: " + String(error));
    } finally {
      setLoading(false);
    }
  }

  async function executeDelete(path: string) {
    setIsDeleting(true);
    try {
      await trashPaths([{ path, size: data ? (findNodeSize(data, path) ?? 0) : 0 }]);
      invoke("remove_from_space_lens_cache", { path }).catch((e) =>
        console.error("remove_from_space_lens_cache", e),
      );

      // Instantly update UI without triggering a new disk scan!
      setData((prev) => {
        if (!prev) return prev;
        return removeNodeAndUpdateSize(prev, path);
      });
      setDeletingPath(null);
    } catch (error) {
      console.error(error);
      alert("Failed to delete: " + String(error));
      setDeletingPath(null);
    } finally {
      setIsDeleting(false);
    }
  }

  async function handleBrowse() {
    try {
      const selected = await open({
        directory: true,
        multiple: false,
        defaultPath: targetPath,
      });
      if (selected && typeof selected === "string") {
        setTargetPath(selected);
        handleScan(selected);
      }
    } catch (error) {
      console.error("Failed to open dialog", error);
    }
  }

  // Recharts Treemap will crash if depth is too massive! Truncate depth to max 2 levels.
  function stripDeepChildren(node: FileNode, depth: number): FileNode {
    return {
      name: node.name,
      size: node.size,
      path: node.path,
      is_dir: node.is_dir,
      children:
        depth > 0 && node.children
          ? node.children.map((c) => stripDeepChildren(c, depth - 1))
          : undefined,
    };
  }

  // Convert FileNode to Treemap data format
  const treemapData =
    data && data.children
      ? data.children.map((c) => stripDeepChildren(c, 1))
      : [];

  return (
    <div className="relative container mx-auto flex min-h-0 flex-1 flex-col space-y-6 overflow-hidden p-6">
      <Toaster />
      {deletingPath && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
          <div className="bg-background border-border animate-in fade-in zoom-in mx-4 w-full max-w-md rounded-xl border p-6 shadow-lg duration-200">
            <h3 className="text-foreground mb-3 text-xl font-bold">
              Confirm Deletion
            </h3>
            <p className="text-muted-foreground mb-6 break-all">
              Are you sure you want to permanently delete: <br />
              <strong className="text-foreground bg-muted mt-2 inline-block rounded border px-2 py-1">
                {deletingPath}
              </strong>
              ?
            </p>
            <div className="flex justify-end gap-3">
              <button
                className="border-border bg-background hover:bg-muted cursor-pointer rounded border px-4 py-2 font-medium transition-colors disabled:opacity-50"
                onClick={() => setDeletingPath(null)}
                disabled={isDeleting}
              >
                Cancel
              </button>
              <button
                className="bg-destructive text-destructive-foreground hover:bg-destructive/90 flex cursor-pointer items-center gap-2 rounded px-4 py-2 font-medium transition-colors disabled:cursor-wait disabled:opacity-75"
                onClick={() => executeDelete(deletingPath)}
                disabled={isDeleting}
              >
                {isDeleting && (
                  <svg
                    className="h-4 w-4 animate-spin text-white"
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                  >
                    <circle
                      className="opacity-25"
                      cx="12"
                      cy="12"
                      r="10"
                      stroke="currentColor"
                      strokeWidth="4"
                    ></circle>
                    <path
                      className="opacity-75"
                      fill="currentColor"
                      d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                    ></path>
                  </svg>
                )}
                {isDeleting ? "Deleting..." : "Yes, Delete"}
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="flex shrink-0 items-center justify-between">
        <div>
          <h1 className="text-foreground mb-2 text-3xl font-bold tracking-tight">
            Space Lens
          </h1>
          <p className="text-muted-foreground">
            Analyze your local disk usage and efficiently clean your Mac.
          </p>
          <div className="mt-3">
            <DiskUsageBar />
          </div>
        </div>

        {/* View Switcher Tabs */}
        <div className="bg-muted border-border/50 flex rounded-xl border p-1 shadow-sm">
          <button
            className={`flex cursor-pointer items-center gap-2 rounded-lg px-6 py-2 text-sm font-medium transition-all ${viewMode === "file-browser" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground hover:bg-muted/80"}`}
            onClick={() => setViewMode("file-browser")}
          >
            <FolderTree className="h-4 w-4" />
            File Browser
          </button>
          <button
            className={`flex cursor-pointer items-center gap-2 rounded-lg px-6 py-2 text-sm font-medium transition-all ${viewMode === "space-lens" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground hover:bg-muted/80"}`}
            onClick={() => setViewMode("space-lens")}
          >
            <PieChart className="h-4 w-4" />
            Space Lens
          </button>
          <button
            className={`flex cursor-pointer items-center gap-2 rounded-lg px-6 py-2 text-sm font-medium transition-all ${viewMode === "app-uninstaller" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground hover:bg-muted/80"}`}
            onClick={() => setViewMode("app-uninstaller")}
          >
            <Trash2 className="h-4 w-4" />
            App Uninstaller
          </button>
          <button
            className={`flex cursor-pointer items-center gap-2 rounded-lg px-6 py-2 text-sm font-medium transition-all ${viewMode === "dev-sweeper" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground hover:bg-muted/80"}`}
            onClick={() => setViewMode("dev-sweeper")}
          >
            <Eraser className="h-4 w-4" />
            Dev Sweeper
          </button>
        </div>
      </div>

      {viewMode === "app-uninstaller" ? (
        <AppUninstallerView />
      ) : viewMode === "dev-sweeper" ? (
        <DevSweeperView />
      ) : (
        <>
          <div className="shrink-0">
            <div className="flex gap-4">
              <input
                className="border-input bg-background text-foreground flex-1 rounded border px-3 py-2 shadow-sm"
                value={targetPath}
                onChange={(e) => setTargetPath(e.currentTarget.value)}
                placeholder="Enter an absolute directory path..."
                onKeyDown={(e) => e.key === "Enter" && handleScan()}
              />
              <button
                className="bg-secondary hover:bg-secondary/80 text-secondary-foreground border-border cursor-pointer rounded border px-4 py-2 font-medium shadow-sm transition-colors"
                onClick={handleBrowse}
              >
                Browse...
              </button>
              <button
                className="bg-primary hover:bg-primary/90 text-primary-foreground cursor-pointer rounded px-6 py-2 font-medium shadow-sm transition-colors disabled:opacity-50"
                onClick={() => handleScan()}
                disabled={loading}
              >
                {loading ? "Scanning..." : "Scan Directory"}
              </button>
            </div>

            {history.length > 0 && (
              <div className="text-muted-foreground mt-3 flex flex-wrap items-center gap-2 text-xs">
                <span className="mr-1 font-medium">Recent:</span>
                {history.map((h) => (
                  <button
                    key={h}
                    className="bg-muted hover:bg-muted/80 text-foreground border-border/50 cursor-pointer rounded border px-2 py-1 transition-colors"
                    title={h}
                    onClick={() => {
                      setTargetPath(h);
                      handleScan(h);
                    }}
                  >
                    {h.split("/").pop() || h}
                  </button>
                ))}
              </div>
            )}
            {scanMeta && data && !loading && (
              <div className="mt-2">
                <ScanMetaNotice meta={scanMeta} onRescan={() => handleScan(targetPath)} />
              </div>
            )}
          </div>

          {loading && (
            <div className="text-muted-foreground bg-card flex flex-1 animate-pulse items-center justify-center rounded-xl border p-6 shadow-sm">
              Scanning directory tree, computing massive sizes...
            </div>
          )}

          {!loading && !data && (
            <div className="text-muted-foreground bg-card flex flex-1 items-center justify-center rounded-xl border p-6 shadow-sm">
              Enter a path and click scan to see disk usage visualization.
            </div>
          )}

          {!loading && data && viewMode === "file-browser" && (
            <div className="min-h-0 flex-1">
              <MillerColumns rootData={data} onDelete={setDeletingPath} />
            </div>
          )}

          {!loading && data && viewMode === "space-lens" && (
            <div className="animate-in fade-in zoom-in-95 flex min-h-0 flex-1 gap-6 overflow-hidden duration-300">
              {/* Left Side: Treemap */}
              <div className="border-border/50 bg-card text-card-foreground flex h-full w-[55%] flex-col rounded-xl border p-4 shadow-sm">
                <h2 className="mb-4 flex items-center justify-between text-xl font-semibold">
                  <span
                    className="truncate border-b pr-4 pb-1"
                    title={data.path}
                  >
                    {data.name}
                  </span>
                  <span className="text-muted-foreground bg-muted rounded-full px-3 py-1 text-sm font-medium whitespace-nowrap shadow-sm">
                    Total: {formatBytes(data.size)}
                  </span>
                </h2>
                <div className="min-h-0 flex-1">
                  <ResponsiveContainer width="100%" height="100%">
                    <Treemap
                      data={treemapData}
                      dataKey="size"
                      aspectRatio={4 / 3}
                      isAnimationActive={false}
                      content={<CustomizedContent onItemClick={handleScan} />}
                    >
                      <Tooltip
                        formatter={(value: number) => formatBytes(value)}
                        contentStyle={{
                          backgroundColor: "hsl(var(--popover))",
                          color: "hsl(var(--popover-foreground))",
                          borderRadius: "8px",
                          border: "1px solid hsl(var(--border))",
                        }}
                      />
                    </Treemap>
                  </ResponsiveContainer>
                </div>
                <p className="text-muted-foreground mt-4 text-center text-xs">
                  Click on a block to drill down into that folder.
                </p>
              </div>

              {/* Right Side: File List & Clean Actions */}
              <div className="border-border/50 bg-card text-card-foreground flex h-full w-[45%] flex-col overflow-hidden rounded-xl border shadow-sm">
                <div className="border-border/50 bg-muted/40 border-b p-4">
                  <h3 className="flex items-center justify-between text-lg font-semibold">
                    Largest Items
                    <button
                      onClick={() => {
                        // Go up one directory
                        const parts = data.path.split("/");
                        parts.pop();
                        const parent = parts.join("/") || "/";
                        handleScan(parent);
                      }}
                      className="bg-secondary text-secondary-foreground hover:bg-secondary/80 cursor-pointer rounded-md px-3 py-1.5 text-sm font-medium shadow-sm transition-colors"
                    >
                      ↑ Go Up
                    </button>
                  </h3>
                </div>
                <div className="flex-1 overflow-auto p-2">
                  <table className="w-full table-fixed text-left text-sm select-none">
                    <colgroup>
                      <col className="w-[60%]" />
                      <col className="w-[20%]" />
                      <col className="w-[20%]" />
                    </colgroup>
                    <tbody>
                      {data.children?.map((child, i) => (
                        <tr
                          key={i}
                          className={`border-border/40 group border-b transition-colors last:border-0 ${child.is_dir && child.name !== "Others" ? "hover:bg-muted/70 cursor-pointer select-none" : "hover:bg-muted/50"}`}
                          onDoubleClick={() =>
                            child.is_dir &&
                            child.path &&
                            !child.path.endsWith("__others__") &&
                            handleScan(child.path)
                          }
                        >
                          <td
                            className="flex items-center gap-2 truncate p-2"
                            title={child.name}
                          >
                            <span className="flex-shrink-0 opacity-70 transition-opacity group-hover:opacity-100">
                              {child.is_dir ? "📁" : "📄"}
                            </span>
                            <span className="group-hover:text-primary truncate transition-colors">
                              {child.name}
                            </span>
                          </td>
                          <td className="text-muted-foreground p-2 text-right font-mono text-xs whitespace-nowrap">
                            {formatBytes(child.size)}
                          </td>
                          <td className="p-2 text-right">
                            {child.name !== "Others" && (
                              <button
                                onClick={(e) => {
                                  // Prevent row click when clicking delete
                                  e.stopPropagation();
                                  setDeletingPath(child.path);
                                }}
                                className="text-destructive hover:bg-destructive/10 w-full cursor-pointer rounded px-2 py-1.5 text-center text-xs font-medium opacity-0 transition-all group-hover:opacity-100"
                              >
                                Delete
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                      {(!data.children || data.children.length === 0) && (
                        <tr>
                          <td
                            colSpan={3}
                            className="text-muted-foreground p-6 text-center italic"
                          >
                            Empty directory
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
