import { useState } from "react";

/** Mirrors `scan_cache::Cached<T>` in src-tauri. */
export type CachedScan<T> = {
  scanned_at: number;
  root: string;
  /** Entries smaller than this many bytes were dropped from the saved copy; 0 = complete. */
  pruned_below: number;
  data: T;
};

/** What the UI needs to say about the result on screen. */
export type ScanMeta = { scannedAt: number; prunedBelow: number; fromCache: boolean };

export function formatScannedAt(ms: number): string {
  const d = new Date(ms);
  const time = d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  const today = new Date();
  if (d.toDateString() === today.toDateString()) return `hôm nay ${time}`;
  return `${time} ${d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" })}`;
}

export function ScanMetaNotice({ meta, onRescan }: { meta: ScanMeta; onRescan: () => void }) {
  return (
    <div className="text-muted-foreground flex flex-wrap items-center gap-1.5 text-xs">
      <span className={meta.fromCache ? "text-amber-600 dark:text-amber-400" : ""}>
        {meta.fromCache ? "Kết quả đã lưu" : "Quét"} lúc {formatScannedAt(meta.scannedAt)}
      </span>
      {meta.fromCache && meta.prunedBelow > 0 && (
        <span>· chỉ giữ mục ≥ {Math.round(meta.prunedBelow / 1024 / 1024)} MB</span>
      )}
      {meta.fromCache && (
        <>
          <span>·</span>
          <button onClick={onRescan} className="text-primary cursor-pointer font-medium hover:underline">
            Quét lại
          </button>
        </>
      )}
    </div>
  );
}

/** Most-recent-first list of scanned paths, persisted in localStorage. */
export function useRecentPaths(storageKey: string, max = 6) {
  const [recent, setRecent] = useState<string[]>(() => {
    try {
      const v: unknown = JSON.parse(localStorage.getItem(storageKey) || "[]");
      return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
    } catch {
      return [];
    }
  });
  const remember = (path: string) => {
    setRecent((prev) => {
      const next = [path, ...prev.filter((p) => p !== path)].slice(0, max);
      localStorage.setItem(storageKey, JSON.stringify(next));
      return next;
    });
  };
  return { recent, remember };
}

/** useState backed by localStorage, for small UI prefs like the open tab. */
export function usePersistentState<T extends string>(
  storageKey: string,
  allowed: readonly T[],
  fallback: T,
) {
  const [value, setValue] = useState<T>(() => {
    const saved = localStorage.getItem(storageKey);
    return saved && (allowed as readonly string[]).includes(saved) ? (saved as T) : fallback;
  });
  const set = (next: T) => {
    localStorage.setItem(storageKey, next);
    setValue(next);
  };
  return [value, set] as const;
}
