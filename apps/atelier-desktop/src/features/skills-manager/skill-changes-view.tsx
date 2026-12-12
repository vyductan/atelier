import { useEffect, useState } from "react";
import { ArrowUpCircle, ExternalLink, Loader2 } from "lucide-react";

import { Button } from "@acme/ui/components/button";

import type { SkillChanges, SkillUpdatePreview } from "../../lib/tauri";
import { getSkillChanges, previewSkillUpdate } from "../../lib/tauri";
import { DiffView } from "./diff-view";

const short = (sha: string | null) => (sha ? sha.slice(0, 7) : "?");
const day = (iso: string) => new Date(iso).toLocaleDateString();

type Loadable<T> = { data: T } | { error: string } | null;

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}

function Section({
  title,
  extra,
  children,
}: {
  title: React.ReactNode;
  extra?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="mb-5">
      <div className="mb-2 flex items-center justify-between gap-2 border-b pb-1">
        <h3 className="text-sm font-semibold">{title}</h3>
        {extra}
      </div>
      {children}
    </section>
  );
}

/** The pending update, read from GitHub when this view opens. */
function PendingUpdate({
  name,
  workspacePath,
  updating,
  onUpdate,
}: {
  name: string;
  workspacePath: string | null;
  updating: boolean;
  onUpdate: () => void;
}) {
  const [preview, setPreview] = useState<Loadable<SkillUpdatePreview>>(null);

  useEffect(() => {
    let live = true;
    previewSkillUpdate(name, workspacePath)
      .then((data) => {
        if (live) setPreview({ data });
      })
      .catch((error: unknown) => {
        if (live) setPreview({ error: errorText(error) });
      });
    return () => {
      live = false;
    };
  }, [name, workspacePath]);

  const data = preview && "data" in preview ? preview.data : null;
  return (
    <Section
      title="Update available"
      extra={
        <div className="flex gap-1.5">
          {data ? (
            <Button
              type="default"
              size="small"
              icon={<ExternalLink className="size-3.5" />}
              onClick={() => window.open(data.compareUrl, "_blank")}
            >
              GitHub
            </Button>
          ) : null}
          <Button
            size="small"
            icon={
              updating ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <ArrowUpCircle className="size-3.5" />
              )
            }
            onClick={onUpdate}
            disabled={updating}
          >
            Update
          </Button>
        </div>
      }
    >
      {preview === null ? (
        <Loader2 className="size-4 animate-spin text-muted-foreground" />
      ) : "error" in preview ? (
        <p className="text-sm text-destructive">
          Could not load the changes: {preview.error}
        </p>
      ) : (
        <div className="space-y-3">
          <p className="text-xs text-muted-foreground">
            <span className="font-mono">{preview.data.source}</span>{" "}
            {short(preview.data.base)} → {short(preview.data.head)}
          </p>
          {preview.data.files.length === 0 ? (
            // skills check flags any new commit in the repo, even one that
            // leaves this skill's folder alone.
            <p className="text-sm">
              No content change: the repo moved, this skill&apos;s files did
              not.
            </p>
          ) : null}
          {preview.data.commits.length > 0 ? (
            <ul className="space-y-0.5 text-xs">
              {preview.data.commits.map((commit) => (
                <li key={commit.sha} className="flex gap-2">
                  <span className="shrink-0 font-mono text-muted-foreground">
                    {commit.sha}
                  </span>
                  <span className="min-w-0 truncate" title={commit.subject}>
                    {commit.subject}
                  </span>
                  {commit.date ? (
                    <span className="ml-auto shrink-0 text-muted-foreground">
                      {day(commit.date)}
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {preview.data.files.map((file) => (
            <div key={file.path}>
              {file.patch ? (
                <DiffView
                  patch={file.patch}
                  path={
                    file.status === "modified"
                      ? file.path
                      : `${file.path} (${file.status})`
                  }
                />
              ) : (
                <p className="text-xs text-muted-foreground">
                  <span className="font-mono font-semibold text-foreground">
                    {file.path}
                  </span>{" "}
                  ({file.status}): no text diff (binary or too large); see
                  GitHub.
                </p>
              )}
            </div>
          ))}
          {preview.data.truncated ? (
            <p className="text-xs text-muted-foreground">
              GitHub listed only part of the files; see GitHub for the rest.
            </p>
          ) : null}
        </div>
      )}
    </Section>
  );
}

/**
 * What an update would change and what past updates did change. The
 * history reloads when an update finishes.
 */
export function SkillChangesView({
  name,
  workspacePath,
  outdated,
  updating,
  onUpdate,
  onViewed,
}: {
  name: string;
  workspacePath: string | null;
  outdated: boolean;
  updating: boolean;
  onUpdate: () => void;
  /** Called once the history is on screen. */
  onViewed: () => void;
}) {
  const [history, setHistory] = useState<Loadable<SkillChanges>>(null);
  const loaded = history !== null && "data" in history;

  useEffect(() => {
    if (loaded) onViewed();
  }, [loaded, onViewed]);

  useEffect(() => {
    if (updating) return;
    let live = true;
    getSkillChanges(name, workspacePath)
      .then((data) => {
        if (live) setHistory({ data });
      })
      .catch((error: unknown) => {
        if (live) setHistory({ error: errorText(error) });
      });
    return () => {
      live = false;
    };
  }, [name, updating, workspacePath]);

  const data = history && "data" in history ? history.data : null;
  return (
    <div className="h-full overflow-y-auto pr-1">
      {outdated ? (
        <PendingUpdate
          name={name}
          workspacePath={workspacePath}
          updating={updating}
          onUpdate={onUpdate}
        />
      ) : null}
      <Section
        title="Content changes"
        extra={
          data?.installedAt ? (
            <span className="text-xs text-muted-foreground">
              Installed {day(data.installedAt)}
            </span>
          ) : null
        }
      >
        {history === null ? (
          <Loader2 className="size-4 animate-spin text-muted-foreground" />
        ) : "error" in history ? (
          <p className="text-sm text-destructive">{history.error}</p>
        ) : history.data.changes.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            None recorded. Atelier records an update that changes this
            skill&apos;s files, the newest five.
          </p>
        ) : (
          <div className="space-y-2">
            {history.data.changes.map((change, index) => (
              <details
                key={change.at}
                open={index === 0}
                className="rounded-md border text-sm"
              >
                <summary className="flex cursor-pointer items-center gap-2 px-2.5 py-1.5">
                  <span className="font-medium">{day(change.at)}</span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {short(change.oldCommit)} → {short(change.newCommit)}
                  </span>
                  {change.via === "outside" ? (
                    <span className="ml-auto text-xs text-muted-foreground">
                      updated outside Atelier
                    </span>
                  ) : null}
                </summary>
                <div className="border-t px-2.5 py-2">
                  {change.patch ? (
                    <>
                      <DiffView patch={change.patch} />
                      {change.patchTruncated ? (
                        <p className="mt-1 text-xs text-muted-foreground">
                          Cut short: the full patch is in
                          ~/.atelier/skills/changes/{name}/.
                        </p>
                      ) : null}
                    </>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      No diff: this update ran outside Atelier, which only saw
                      that the files had changed.
                    </p>
                  )}
                </div>
              </details>
            ))}
          </div>
        )}
      </Section>
    </div>
  );
}
