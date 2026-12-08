import { invoke } from "@tauri-apps/api/core";
import { ShieldAlert } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { FDA_EVENT } from "./disk-usage-bar";

type Access = "granted" | "denied" | "unknown";

/**
 * macOS cannot be asked for Full Disk Access from code: we check, explain,
 * open the right Settings pane, and re-check when the user comes back.
 */
export function FullDiskAccessNotice() {
  const [access, setAccess] = useState<Access | null>(null);

  const check = useCallback(() => {
    invoke<Access>("full_disk_access_status")
      .then(setAccess)
      .catch((e) => console.error("full_disk_access_status", e));
  }, []);

  useEffect(() => {
    check();
    window.addEventListener("focus", check);
    window.addEventListener(FDA_EVENT, check);
    return () => {
      window.removeEventListener("focus", check);
      window.removeEventListener(FDA_EVENT, check);
    };
  }, [check]);

  if (access !== "denied") return null;

  return (
    <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-medium">Space Lens chưa có Full Disk Access</p>
        <p>
          Không có quyền này, macOS chặn xoá thư mục sandbox (<code>~/Library/Containers</code>) của app đã gỡ —
          kể cả qua Thùng rác hay quyền admin. Bật Space Lens trong danh sách (bấm <b>+</b> nếu chưa có), rồi quay
          lại đây; macOS có thể yêu cầu mở lại app.
        </p>
        {
          // eslint-disable-next-line turbo/no-undeclared-env-vars
          import.meta.env.DEV && (
          <p className="opacity-80">
            Bản dev: macOS tính quyền cho app đã chạy <code>pnpm tauri dev</code> (Terminal / IDE), nên cấp cho app
            đó thay vì binary <code>desktop</code>.
          </p>
        )
        }
      </div>
      <div className="flex shrink-0 flex-col gap-1">
        <button
          onClick={() => invoke("open_full_disk_access_settings").catch((e) => console.error(e))}
          className="cursor-pointer rounded-md bg-amber-600 px-2.5 py-1 font-medium text-white hover:bg-amber-700"
        >
          Mở cài đặt
        </button>
        <button onClick={check} className="cursor-pointer rounded-md px-2.5 py-1 hover:bg-amber-500/15">
          Kiểm tra lại
        </button>
      </div>
    </div>
  );
}
