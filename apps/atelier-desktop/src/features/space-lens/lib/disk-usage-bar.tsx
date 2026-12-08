import { invoke } from "@tauri-apps/api/core";
import { message } from "@tauri-apps/plugin-dialog";
import { HardDrive, RefreshCw, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

type DiskUsage = { total: number; free: number };

const EVENT = "space-lens:disk-changed";
/** Something just failed for lack of Full Disk Access: re-check and show the notice. */
export const FDA_EVENT = "space-lens:fda-needed";

/** Call after anything that frees space so the bar updates right away. */
export function notifyDiskChanged() {
  window.dispatchEvent(new Event(EVENT));
}

// ---- Bytes sitting in the Trash because of us ----
// We cannot read ~/.Trash (macOS privacy), so we track what we put there.
// `freeBefore` is the disk's free space when the first of those went in: once
// free space climbs back by most of `bytes`, the Trash was emptied.

type PendingTrash = { bytes: number; freeBefore: number | null };
const PENDING_KEY = "spaceLensPendingTrash";

function readPending(): PendingTrash | null {
  try {
    const v = JSON.parse(localStorage.getItem(PENDING_KEY) || "null") as PendingTrash | null;
    return v && v.bytes > 0 ? v : null;
  } catch {
    return null;
  }
}

function writePending(v: PendingTrash | null) {
  if (v) localStorage.setItem(PENDING_KEY, JSON.stringify(v));
  else localStorage.removeItem(PENDING_KEY);
}

let lastKnownFree: number | null = null;

/**
 * Delete through the backend (Trash first, `rm -rf` fallback) and remember how
 * much went to the Trash, so the UI can say the space is not free yet.
 */
export async function trashPaths(items: { path: string; size: number }[]): Promise<void> {
  const { trashed, blocked } = await invoke<{ trashed: string[]; blocked: string[] }>("delete_paths", {
    paths: items.map((i) => i.path),
  });
  if (blocked.length > 0) {
    // Tell why instead of failing silently; the caller's success message
    // still runs for the rest.
    await message(
      `${blocked.length} mục là thư mục sandbox (~/Library/Containers) mà macOS chỉ cho xoá khi Space Lens có Full Disk Access:\n\n` +
        blocked.map((p) => p.replace(/^\/Users\/[^/]+/, "~")).join("\n") +
        `\n\nCấp quyền trong System Settings → Privacy & Security → Full Disk Access rồi thử lại.`,
      { title: "Cần Full Disk Access", kind: "warning" },
    );
    window.dispatchEvent(new Event(FDA_EVENT));
  }
  const set = new Set(trashed);
  const bytes = items.filter((i) => set.has(i.path)).reduce((s, i) => s + i.size, 0);
  if (bytes > 0) {
    const prev = readPending();
    writePending({ bytes: (prev?.bytes ?? 0) + bytes, freeBefore: prev?.freeBefore ?? lastKnownFree });
  }
  notifyDiskChanged();
}

/** Decimal units (1 GB = 10^9), the way Finder and diskutil count disks. */
function gb(bytes: number) {
  const v = bytes / 1e9;
  return v >= 100 ? `${v.toFixed(0)} GB` : `${v.toFixed(1)} GB`;
}

export function DiskUsageBar() {
  const [usage, setUsage] = useState<DiskUsage | null>(null);
  const [error, setError] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [pending, setPending] = useState<PendingTrash | null>(readPending);

  const fetchUsage = useCallback(() => {
    return invoke<DiskUsage>("get_disk_usage")
      .then((u) => {
        setUsage(u);
        setError(false);
        lastKnownFree = u.free;
        let p = readPending();
        if (p && p.freeBefore === null) {
          p = { ...p, freeBefore: u.free };
          writePending(p);
        }
        // Free space came back by most of what we trashed: it was emptied.
        if (p && p.freeBefore !== null && u.free >= p.freeBefore + p.bytes * 0.8) {
          writePending(null);
          p = null;
        }
        setPending(p);
      })
      .catch((e) => {
        console.error("get_disk_usage", e);
        setError(true);
      });
  }, []);

  const handleManualRefresh = () => {
    setRefreshing(true);
    void fetchUsage().finally(() => setRefreshing(false));
  };

  useEffect(() => {
    void fetchUsage();
    const timer = window.setInterval(() => void fetchUsage(), 30_000);
    const onRefresh = () => void fetchUsage();
    window.addEventListener(EVENT, onRefresh);
    window.addEventListener("focus", onRefresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(EVENT, onRefresh);
      window.removeEventListener("focus", onRefresh);
    };
  }, [fetchUsage]);

  if (!usage) {
    return error ? <p className="text-muted-foreground text-xs">Không đọc được dung lượng ổ đĩa.</p> : null;
  }

  const used = usage.total - usage.free;
  const usedPct = (used / usage.total) * 100;
  const freePct = 100 - usedPct;
  const tone = freePct < 5 ? "bg-red-500" : freePct < 15 ? "bg-amber-500" : "bg-primary";
  const freeTone = freePct < 5 ? "text-red-600" : freePct < 15 ? "text-amber-600" : "text-foreground";

  return (
    <div className="flex w-full max-w-xl flex-col gap-1">
      <div className="flex items-center gap-2 text-xs">
        <HardDrive className="text-muted-foreground h-3.5 w-3.5" />
        <span className="text-muted-foreground">Macintosh HD</span>
        <span className={`font-medium ${freeTone}`}>còn trống {gb(usage.free)}</span>
        <span className="text-muted-foreground">/ {gb(usage.total)}</span>
        {pending && (
          // Same line as the disk numbers: showing it must not push the page down.
          <span className="flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/10 py-0.5 pr-1 pl-1.5 text-amber-700 dark:text-amber-400">
            <button
              onClick={() => invoke("open_trash").catch((e) => console.error("open_trash", e))}
              title="Đổ Thùng rác để lấy lại chỗ — bấm để mở Thùng rác"
              className="flex cursor-pointer items-center gap-1 hover:underline"
            >
              <Trash2 className="h-3 w-3" />
              {gb(pending.bytes)} trong Thùng rác
            </button>
            <button
              onClick={() => {
                writePending(null);
                setPending(null);
              }}
              title="Ẩn (đã đổ thùng rác)"
              className="cursor-pointer opacity-60 hover:opacity-100"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        )}
        <button
          onClick={handleManualRefresh}
          title="Cập nhật"
          className="text-muted-foreground hover:text-foreground ml-auto cursor-pointer"
        >
          <RefreshCw className={`h-3 w-3 ${refreshing ? "animate-spin" : ""}`} />
        </button>
      </div>
      <div className="bg-muted h-1.5 w-full overflow-hidden rounded-full">
        <div className={`h-full rounded-full transition-all ${tone}`} style={{ width: `${usedPct}%` }} />
      </div>
    </div>
  );
}
