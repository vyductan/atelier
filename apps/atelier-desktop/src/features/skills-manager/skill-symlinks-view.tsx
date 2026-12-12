import { useMemo, useState } from "react";
import { FolderOpen, Link2, Loader2, Search } from "lucide-react";

import { Button } from "@acme/ui/components/button";
import { Input } from "@acme/ui/components/input";

import type { SkillSymlinks, SkillSymlinkStatus } from "../../lib/tauri";
import { revealSkillSymlink } from "../../lib/tauri";
import {
  filterSymlinks,
  identifySymlinkAgent,
  sortSymlinks,
} from "./skill-symlinks";

function StatusBadge({ status }: { status: SkillSymlinkStatus }) {
  if (status === "active") return null;
  if (status === "parked") {
    return (
      <span className="shrink-0 rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-px text-[10px] font-medium text-amber-700 dark:text-amber-400">
        Parked
      </span>
    );
  }
  return (
    <span className="shrink-0 rounded-full bg-muted px-1.5 py-px text-[10px] font-medium text-muted-foreground">
      Saved
    </span>
  );
}

export function SkillSymlinksView({
  symlinks,
  workspacePath,
  onRevealSource,
}: {
  symlinks: { data: SkillSymlinks } | { error: string } | null;
  workspacePath: string | null;
  onRevealSource: () => void;
}) {
  const [query, setQuery] = useState("");
  const data = symlinks && "data" in symlinks ? symlinks.data : null;

  const sorted = useMemo(() => (data ? sortSymlinks(data.links) : []), [data]);
  const filtered = useMemo(
    () => filterSymlinks(sorted, query),
    [sorted, query],
  );

  if (symlinks === null) {
    return <Loader2 className="size-4 animate-spin text-muted-foreground" />;
  }

  if ("error" in symlinks) {
    return <p className="text-sm text-destructive">{symlinks.error}</p>;
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="flex items-center justify-between gap-2 rounded-md border bg-muted/30 px-3 py-2">
        <div className="min-w-0">
          <div className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
            Source path
          </div>
          <div
            className="truncate font-mono text-xs text-foreground"
            title={symlinks.data.canonicalPath}
          >
            {symlinks.data.displayCanonicalPath}
          </div>
        </div>
        <Button
          type="default"
          size="small"
          icon={<FolderOpen className="size-3.5" />}
          onClick={onRevealSource}
        >
          Finder
        </Button>
      </div>

      {sorted.length > 8 ? (
        <div className="flex items-center gap-3">
          <div className="relative flex-1">
            <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              placeholder="Filter symlinks…"
              value={query}
              onChange={(event: React.ChangeEvent<HTMLInputElement>) =>
                setQuery(event.target.value)
              }
              className="h-8 pl-8 text-sm"
            />
          </div>
          <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
            {filtered.length === sorted.length
              ? `${sorted.length} symlinks`
              : `${filtered.length} of ${sorted.length} symlinks`}
          </span>
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto">
        {sorted.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-4 py-8 text-center">
            <Link2 className="mb-2 size-5 text-muted-foreground" />
            <p className="text-sm font-medium">No symlinks found</p>
            <p className="mt-1 text-xs text-muted-foreground">
              {workspacePath ? (
                "No agent folders in this workspace currently symlink to this skill."
              ) : (
                <>
                  No agent folders under <span className="font-mono">~/</span>{" "}
                  currently symlink to this skill.
                </>
              )}
            </p>
          </div>
        ) : filtered.length === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-muted-foreground">
            No symlinks match &ldquo;{query}&rdquo;.
          </p>
        ) : (
          <div className="divide-y rounded-lg border">
            {filtered.map((link) => {
              const agent = identifySymlinkAgent(link.displayPath);
              return (
                <div
                  key={`${link.status}:${link.path}`}
                  className="flex items-center justify-between gap-2 px-3 py-2 hover:bg-muted/30"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        className="truncate font-mono text-xs font-medium text-foreground"
                        title={link.path}
                      >
                        {link.displayPath}
                      </span>
                      {agent ? (
                        <span className="shrink-0 rounded-full bg-muted px-1.5 py-px text-[10px] font-medium text-muted-foreground">
                          {agent.label}
                        </span>
                      ) : null}
                      <StatusBadge status={link.status} />
                    </div>
                    <div
                      className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground"
                      title={`→ ${link.target}${link.aliases.length > 0 ? ` · via ${link.aliases.join(", ")}` : ""}`}
                    >
                      → {link.target}
                      {link.aliases.length > 0
                        ? ` · via ${link.aliases.join(", ")}`
                        : ""}
                    </div>
                  </div>
                  {link.status !== "saved" ? (
                    <button
                      type="button"
                      onClick={() =>
                        void revealSkillSymlink(link.path, workspacePath)
                      }
                      aria-label={`Reveal ${link.displayPath} in Finder`}
                      title="Reveal symlink in Finder"
                      className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <FolderOpen className="size-3.5" />
                    </button>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
