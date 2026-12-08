import { invoke } from "@tauri-apps/api/core";
import { confirm, message } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  ChevronRight,
  LayoutGrid,
  PackageOpen,
  Sparkles,
} from "lucide-react";

import { useCallback, useEffect, useState } from "react";

import { trashPaths } from "../lib/disk-usage-bar";
import { formatBytes } from "../lib/format-bytes";
import { FullDiskAccessNotice } from "../lib/full-disk-access";
import { toast } from "../lib/toast";
import type { FileNode } from "../types";
import type {
  AppInfo,
  LeftoverApp,
  LibraryFile,
  UninstallerListItem,
} from "./types";
import {
  buildUninstallerListItems,
  filterUninstallerListItems,
  resolveSelectedFiles,
} from "./uninstaller-list";

function AppIconImage({ appPath }: { appPath: string }) {
  const [icon, setIcon] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    invoke("get_app_icon_base64", { appPath })
      .then((res: unknown) => {
        if (mounted && typeof res === "string") setIcon(res);
      })
      .catch(() => {
        // ignore
      });
    return () => {
      mounted = false;
    };
  }, [appPath]);

  if (icon) {
    return (
      <img src={icon} className="h-5 w-5 shrink-0 rounded-sm object-contain" />
    );
  }
  return <LayoutGrid className="text-muted-foreground h-5 w-5 shrink-0" />;
}

// Last app scan, kept while the window lives. Switching tabs unmounts the
// view; without this every visit started from an empty list and rescanned.
let uninstallerCache: { apps: AppInfo[]; leftovers: LeftoverApp[] } | null = null;

export function AppUninstallerView() {
  const [apps, setAppsState] = useState<AppInfo[]>(() => uninstallerCache?.apps ?? []);
  const [leftovers, setLeftoversState] = useState<LeftoverApp[]>(() => uninstallerCache?.leftovers ?? []);
  const setApps = (next: AppInfo[]) => {
    uninstallerCache = { apps: next, leftovers: uninstallerCache?.leftovers ?? [] };
    setAppsState(next);
  };
  const setLeftovers = (next: LeftoverApp[]) => {
    uninstallerCache = { apps: uninstallerCache?.apps ?? [], leftovers: next };
    setLeftoversState(next);
  };
  const [loadingApps, setLoadingApps] = useState(false);
  const [search, setSearch] = useState("");
  const [selectedApp, setSelectedApp] = useState<UninstallerListItem | null>(null);
  const [appFiles, setAppFiles] = useState<LibraryFile[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [checkedFiles, setCheckedFiles] = useState<Set<string>>(new Set());
  const [isDeleting, setIsDeleting] = useState(false);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [analysisResult, setAnalysisResult] = useState<string | null>(null);

  const loadApps = useCallback(async () => {
    setLoadingApps(true);
    try {
      const result: AppInfo[] = await invoke("get_installed_apps");
      setApps(result);
      invoke("get_leftovers")
        .then((res: unknown) => {
          setLeftovers(res as LeftoverApp[]);
        })
        .catch((error: unknown) => console.error("Leftovers error", error));
    } catch (error) {
      console.error(error);
      alert("Error loading apps: " + error);
    } finally {
      setLoadingApps(false);
    }
  }, []);

  // Show the cached list at once and refresh it in the background.
  useEffect(() => {
    void Promise.resolve().then(() => loadApps());
  }, [loadApps]);

  const selectApp = async (app: UninstallerListItem) => {
    setSelectedApp(app);
    setLoadingFiles(true);
    setAnalysisResult(null);

    if (app.isVirtual) {
      const files = resolveSelectedFiles(
        app,
        [],
        {
          name: `${app.name} Application Bundle`,
          path: app.path,
          size: 0,
          kind: app.kind,
          last_accessed: app.lastAccessed,
        },
      );
      setAppFiles(files);
      setCheckedFiles(new Set(files.map((file) => file.path)));
      setLoadingFiles(false);
      return;
    }

    try {
      const files: LibraryFile[] = await invoke("find_app_files", {
        bundleId: app.bundleId,
        appName: app.name,
        appPath: app.path,
      });
      let mainBundleSize = 0;
      try {
        const mainNode: FileNode = await invoke("scan_path", {
          path: app.path,
        });
        mainBundleSize = mainNode.size;
      } catch (error) {
        console.error("Could not scan main app bundle", error);
      }

      const mainBundle: LibraryFile = {
        name: `${app.name} Application Bundle`,
        path: app.path,
        size: mainBundleSize,
        kind: app.kind,
        last_accessed: app.lastAccessed,
      };

      const allFiles = resolveSelectedFiles(app, files, mainBundle);
      setAppFiles(allFiles);
      setCheckedFiles(new Set(allFiles.map((file) => file.path)));
    } catch (error) {
      console.error(error);
      alert("Error finding app files: " + error);
    } finally {
      setLoadingFiles(false);
    }
  };

  const handleAIAnalyze = async () => {
    if (!selectedApp) return;
    setIsAnalyzing(true);
    setAnalysisResult(null);

    const apiKey = import.meta.env.VITE_AI_API_KEY;
    if (!apiKey || apiKey === "your_api_key_here") {
      setAnalysisResult(
        "Error: Missing VITE_AI_API_KEY in the applications .env file.",
      );
      setIsAnalyzing(false);
      return;
    }

    const appName = selectedApp.name;
    const filesList = appFiles
      .map((f) => `- ${f.name} (${f.kind})`)
      .slice(0, 50)
      .join("\n");

    const prompt = `You are a macOS system expert. The user is checking the application '${appName}' in their Uninstaller.
Please concisely analyze this app based on its name and related files.
Is it safe to delete? What does this app usually do? 
Related files (limited to 50):
${filesList}`;

    try {
      const response = await fetch(
        "http://127.0.0.1:8317/v1/chat/completions",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${apiKey}`,
          },
          body: JSON.stringify({
            model: "cliproxyapi",
            messages: [
              {
                role: "system",
                content:
                  "You are a helpful macOS assistant. Format your response clearly in Markdown. Keep it strictly brief and highly objective.",
              },
              { role: "user", content: prompt },
            ],
            temperature: 0.3,
          }),
        },
      );

      if (!response.ok) {
        throw new Error(`API Error: ${response.status}`);
      }

      const data = await response.json();
      const content =
        data.choices[0]?.message?.content || "No analysis generated.";
      setAnalysisResult(content);
    } catch (error: unknown) {
      console.error("AI Error:", error);
      setAnalysisResult(
        `Failed to analyze: ${error instanceof Error ? error.message : String(error)}`,
      );
    } finally {
      setIsAnalyzing(false);
    }
  };

  const handleUninstall = async () => {
    if (checkedFiles.size === 0) return;

    const isConfirmed = await confirm(
      `Are you sure you want to permanently delete ${checkedFiles.size} files related to ${selectedApp?.name}?`,
      {
        title: "Uninstall Application",
        kind: "warning",
      },
    );

    if (!isConfirmed) return;

    setIsDeleting(true);
    try {
      const paths = [...checkedFiles];
      const sizeOf = new Map(appFiles.map((f) => [f.path, f.size]));
      await trashPaths(paths.map((path) => ({ path, size: sizeOf.get(path) ?? 0 })));
      // Drop what was deleted from the lists we already have. A full rescan
      // here re-sized every app and made the whole list jump.
      const gone = new Set(paths);
      setApps(apps.filter((a) => !gone.has(a.path)));
      setLeftovers(
        leftovers
          .map((l) => {
            const files = l.files.filter((f) => !gone.has(f.path));
            return { ...l, files, size: files.reduce((sum, f) => sum + f.size, 0) };
          })
          .filter((l) => l.files.length > 0),
      );
      setSelectedApp(null);
      toast(`Đã chuyển ${paths.length} mục vào Thùng rác`);
    } catch (error) {
      console.error(error);
      await message("Error during uninstallation: " + error, {
        title: "Error",
        kind: "error",
      });
    } finally {
      setIsDeleting(false);
    }
  };

  const toggleCheck = (path: string) => {
    const next = new Set(checkedFiles);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    setCheckedFiles(next);
  };

  const [expandedRows, setExpandedRows] = useState<Set<string>>(new Set());
  const toggleRow = (id: string) => {
    const next = new Set(expandedRows);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setExpandedRows(next);
  };
  const listItems = buildUninstallerListItems(apps, leftovers);
  const filteredApps = filterUninstallerListItems(listItems, search);
  const totalCheckedSize = appFiles
    .filter((f) => checkedFiles.has(f.path))
    .reduce((sum, f) => sum + f.size, 0);

  const renderAppRow = (app: UninstallerListItem) => {
    const kids = app.children ?? [];
    // While searching, open parents so the matching children are visible.
    const open = kids.length > 0 && (expandedRows.has(app.id) || search.trim() !== "");
    const kidsSize = kids.reduce((sum, k) => sum + k.size, 0);
    return (
      <div key={app.id} className="mb-1">
        <div
          className={`flex cursor-pointer flex-col rounded-lg p-3 transition-colors ${selectedApp?.id === app.id ? "bg-primary/10 border-primary/20 border" : "hover:bg-muted border border-transparent"}`}
          onClick={() => selectApp(app)}
        >
          <div className="text-foreground flex items-center justify-between gap-2 font-medium">
            <div className="flex items-center gap-2 overflow-hidden">
              {app.isVirtual ? (
                <LayoutGrid className="text-muted-foreground h-5 w-5 shrink-0" />
              ) : (
                <AppIconImage appPath={app.path} />
              )}
              <span className="truncate">{app.name}</span>
            </div>
            {app.size > 0 && (
              <span className="bg-muted text-muted-foreground shrink-0 rounded border px-1.5 py-0.5 text-[10px] whitespace-nowrap">
                {formatBytes(app.size, 0)}
              </span>
            )}
          </div>
          <div className="text-muted-foreground mt-1 flex items-center justify-between gap-2 pl-7 text-[11px]">
            {/* Kind, toggle and date never shrink; only the vendor warning truncates. */}
            <span className="flex min-w-0 flex-1 items-center gap-1 overflow-hidden">
              <span className="border-border/50 bg-background shrink-0 rounded border px-1 whitespace-nowrap">
                {app.kind}
              </span>
              {app.installedSiblings && (
                <span
                  title={`Còn app cùng hãng đang cài: ${app.installedSiblings.join(", ")}`}
                  className="flex min-w-0 items-center gap-0.5 text-amber-600"
                >
                  <AlertTriangle className="h-3 w-3 shrink-0" />
                  <span className="truncate">
                    {app.installedSiblings[0]}
                    {app.installedSiblings.length > 1 ? ` +${app.installedSiblings.length - 1}` : ""}
                  </span>
                </span>
              )}
              {kids.length > 0 && (
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleRow(app.id);
                  }}
                  className="text-primary hover:bg-primary/10 flex shrink-0 cursor-pointer items-center gap-0.5 rounded px-1 whitespace-nowrap"
                  title={open ? "Thu gọn" : "Xem các mục con"}
                >
                  <ChevronRight className={`h-3 w-3 transition-transform ${open ? "rotate-90" : ""}`} />
                  {app.isVirtual ? `${kids.length} bundle` : `+${kids.length} rác · ${formatBytes(kidsSize, 0)}`}
                </button>
              )}
            </span>
            <span className="shrink-0">{new Date(app.lastAccessed * 1000).toLocaleDateString()}</span>
          </div>
        </div>

        {open && (
          <div className="border-border/60 mt-0.5 ml-5 border-l pl-2">
            {kids.map((kid) => (
              <div
                key={kid.id}
                onClick={() => selectApp(kid)}
                title={kid.files.map((f) => f.path).join("\n")}
                className={`flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-xs transition-colors ${selectedApp?.id === kid.id ? "bg-primary/10" : "hover:bg-muted"}`}
              >
                <span className="text-foreground min-w-0 flex-1 truncate font-mono">{kid.name}</span>
                <span className="text-muted-foreground shrink-0">{kid.files.length} mục</span>
                <span className="text-muted-foreground w-14 shrink-0 text-right whitespace-nowrap">
                  {formatBytes(kid.size, 0)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <FullDiskAccessNotice />
      <div className="animate-in fade-in flex min-h-0 flex-1 gap-6 duration-300">
        {/* Left: App List */}
        <div className="border-border/50 bg-card flex h-full w-1/3 flex-col overflow-hidden rounded-xl border shadow-sm">
          <div className="border-border/50 bg-muted/40 flex flex-col gap-3 border-b p-4">
            <div className="flex items-center justify-between">
              <h3 className="font-semibold">Installed Apps</h3>
              <button
                onClick={loadApps}
                disabled={loadingApps}
                className="bg-primary text-primary-foreground hover:bg-primary/90 rounded-md px-3 py-1.5 text-xs transition-colors disabled:opacity-50"
              >
                {loadingApps ? "Scanning..." : "Scan Apps"}
              </button>
            </div>
            <input
              type="text"
              placeholder="Search apps..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="bg-background border-input placeholder:text-muted-foreground focus-visible:ring-ring flex h-9 w-full rounded border px-3 py-1 text-sm shadow-sm transition-colors file:border-0 file:bg-transparent file:text-sm file:font-medium focus-visible:ring-1 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {apps.length === 0 && !loadingApps && (
              <div className="text-muted-foreground p-8 text-center text-sm italic">
                Click "Scan Apps" to begin.
              </div>
            )}

            {filteredApps.map((app) => renderAppRow(app))}
          </div>
        </div>

        {/* Right: Leftover Files & Uninstall Action */}
        <div className="border-border/50 bg-card flex h-full w-2/3 flex-col overflow-hidden rounded-xl border shadow-sm">
          {selectedApp ? (
            <>
              <div className="border-border/50 bg-muted/20 flex items-start justify-between border-b p-6">
                <div>
                  <h2 className="text-foreground mb-1 text-2xl font-bold">
                    {selectedApp.name}
                  </h2>
                  <p className="text-muted-foreground text-sm">
                    {selectedApp.bundleId}
                  </p>
                  {selectedApp.bundleIds && (
                    <p className="text-muted-foreground mt-1 font-mono text-[11px] leading-relaxed">
                      {selectedApp.bundleIds.join(" · ")}
                    </p>
                  )}
                  {selectedApp.owner && (
                    <div className="mt-2 flex items-start gap-1.5 rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-1.5 text-xs text-sky-800 dark:text-sky-300">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>
                        Đây là dữ liệu của <b>{selectedApp.owner}</b> — app vẫn đang cài, không phải rác của app đã gỡ.
                        Cache / bộ cập nhật (vd. <code>ShipIt</code>) thường xoá được, app tự tạo lại khi cần; còn
                        dữ liệu người dùng thì sẽ mất.
                      </span>
                    </div>
                  )}
                  {selectedApp.installedSiblings && (
                    <div className="mt-2 flex items-start gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-xs text-amber-700 dark:text-amber-400">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>
                        Hãng này vẫn còn app đang cài: <b>{selectedApp.installedSiblings.join(", ")}</b>.
                        Vài mục ở đây có thể là thành phần dùng chung mà app đó còn cần
                        (vd. audio engine, helper) — kiểm tra kỹ trước khi xoá.
                      </span>
                    </div>
                  )}
                </div>
                <button
                  onClick={handleAIAnalyze}
                  disabled={isAnalyzing}
                  className="flex items-center gap-2 rounded-lg border border-[hsl(240,80%,60%)]/20 bg-[hsl(240,80%,60%)]/10 px-3 py-1.5 text-sm font-medium text-[hsl(240,80%,60%)] transition-colors hover:bg-[hsl(240,80%,60%)]/20 disabled:opacity-50"
                >
                  <Sparkles
                    className={`h-4 w-4 ${isAnalyzing ? "animate-pulse" : ""}`}
                  />
                  {isAnalyzing ? "Analyzing..." : "AI Analyze"}
                </button>
              </div>

              {analysisResult && (
                <div className="border-b border-[hsl(240,80%,60%)]/20 bg-[hsl(240,80%,60%)]/5 p-5">
                  <div className="text-foreground/90 max-h-48 overflow-y-auto text-sm leading-relaxed font-medium whitespace-pre-wrap">
                    {analysisResult}
                  </div>
                </div>
              )}

              <div className="bg-background/50 flex-1 overflow-y-auto p-4">
                <h4 className="mb-4 flex items-center gap-2 font-semibold">
                  <span>Related Files & Folders</span>
                  {loadingFiles && (
                    <span className="text-muted-foreground animate-pulse text-xs">
                      Scanning...
                    </span>
                  )}
                </h4>

                <div className="space-y-2">
                  {appFiles.length === 0 && !loadingFiles && (
                    <p className="text-muted-foreground text-sm italic">
                      No associated library files found.
                    </p>
                  )}
                  {appFiles.map((file, i) => (
                    <label
                      key={i}
                      className="border-border/50 bg-card hover:border-primary/50 flex cursor-pointer items-start gap-3 rounded-lg border p-3 shadow-sm transition-colors"
                    >
                      <input
                        type="checkbox"
                        checked={checkedFiles.has(file.path)}
                        onChange={() => toggleCheck(file.path)}
                        className="text-primary focus:ring-primary mt-1 h-4 w-4 cursor-pointer rounded border-gray-300"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="mb-0.5 flex items-start justify-between gap-2">
                          <p className="text-foreground truncate text-sm font-medium">
                            {file.name}
                          </p>
                          <div className="bg-muted text-muted-foreground shrink-0 rounded border px-1.5 py-0.5 font-mono text-xs font-medium whitespace-nowrap">
                            {formatBytes(file.size)}
                          </div>
                        </div>
                        <p
                          className="text-muted-foreground mb-1.5 line-clamp-1 text-[11px] leading-relaxed break-all"
                          title={file.path}
                        >
                          {file.path}
                        </p>
                        <div className="text-muted-foreground flex items-center gap-2 text-[10px]">
                          <span className="bg-background rounded border px-1.5 py-0.5">
                            {file.kind}
                          </span>
                          <span className="text-muted-foreground/60">•</span>
                          <span className="text-muted-foreground/80">
                            Last accessed:{" "}
                            {new Date(
                              file.last_accessed * 1000,
                            ).toLocaleDateString()}
                          </span>
                        </div>
                      </div>
                    </label>
                  ))}
                </div>
              </div>

              <div className="border-border/50 bg-muted/40 flex items-center justify-between border-t p-4">
                <div className="text-sm font-medium">
                  {checkedFiles.size} items selected
                  {totalCheckedSize > 0 && (
                    <span className="bg-background text-muted-foreground ml-2 rounded-full border px-2 py-0.5 shadow-sm">
                      {formatBytes(totalCheckedSize)} cleanup
                    </span>
                  )}
                </div>
                <button
                  onClick={handleUninstall}
                  disabled={checkedFiles.size === 0 || isDeleting}
                  className="bg-destructive hover:bg-destructive/90 text-destructive-foreground flex items-center gap-2 rounded-lg px-6 py-2 font-medium shadow-sm transition-all disabled:opacity-50"
                >
                  {isDeleting ? "Uninstalling..." : "Uninstall Selected"}
                </button>
              </div>
            </>
          ) : (
            <div className="text-muted-foreground flex flex-1 flex-col items-center justify-center space-y-4 p-8 text-center">
              <div className="text-muted-foreground/20">
                <PackageOpen className="h-24 w-24 stroke-[1]" />
              </div>
              <p>
                Select an application from the list to search for its leftover
                Library files and preferences.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
