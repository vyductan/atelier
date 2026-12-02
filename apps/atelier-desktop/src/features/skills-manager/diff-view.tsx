/**
 * A unified diff read the way lazygit and `git diff` show it: whole lines
 * red or green, hunk headers in cyan, long lines wrapped instead of cut.
 */

export type DiffLineKind = "add" | "del" | "hunk" | "meta" | "context";

export interface DiffFile {
  /** Path from the `diff --git` header; null for a bare hunk list. */
  path: string | null;
  lines: { kind: DiffLineKind; text: string }[];
}

function kindOf(line: string): DiffLineKind {
  if (line.startsWith("@@")) return "hunk";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  if (line.startsWith("\\")) return "meta"; // "\ No newline at end of file"
  return "context";
}

/**
 * Splits a patch into files. A `git diff` patch carries `diff --git a/x b/x`
 * headers (with index/---/+++ lines, dropped here: the path says it all);
 * a GitHub per-file patch starts straight at the first `@@`.
 */
export function parseDiff(patch: string): DiffFile[] {
  const files: DiffFile[] = [];
  let current: DiffFile | null = null;
  let inHeader = false;
  for (const line of patch.replace(/\n$/, "").split("\n")) {
    const header = /^diff --git a\/(.*) b\/(.*)$/.exec(line);
    if (header) {
      current = { path: header[2] ?? header[1] ?? null, lines: [] };
      files.push(current);
      inHeader = true;
      continue;
    }
    if (!current) {
      current = { path: null, lines: [] };
      files.push(current);
    }
    if (inHeader) {
      if (line.startsWith("@@")) inHeader = false;
      else {
        // new/deleted/binary notes are worth keeping; index and ---/+++ are not.
        if (/^(new|deleted) file|^Binary files/.test(line))
          current.lines.push({ kind: "meta", text: line });
        continue;
      }
    }
    current.lines.push({ kind: kindOf(line), text: line });
  }
  return files;
}

const LINE_CLASS: Record<DiffLineKind, string> = {
  add: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
  del: "bg-red-500/10 text-red-700 dark:text-red-400",
  hunk: "mt-1 text-cyan-700 dark:text-cyan-400 first:mt-0",
  meta: "text-muted-foreground italic",
  context: "text-foreground/80",
};

export function DiffView({
  patch,
  path,
}: {
  patch: string;
  /** Shown above a patch that names no file itself (GitHub's per-file patches). */
  path?: string;
}) {
  const files = parseDiff(patch);
  return (
    <div className="space-y-3">
      {files.map((file, index) => (
        <div key={`${file.path ?? path ?? ""}-${index}`}>
          {(file.path ?? path) ? (
            <p className="mb-1 font-mono text-xs font-semibold">
              {file.path ?? path}
            </p>
          ) : null}
          <pre className="overflow-hidden rounded-md border bg-muted/30 py-1 font-mono text-[12px] leading-[1.45]">
            {file.lines.map((line, lineIndex) => (
              <div
                key={lineIndex}
                className={`px-2.5 whitespace-pre-wrap [overflow-wrap:anywhere] ${LINE_CLASS[line.kind]}`}
              >
                {line.text || " "}
              </div>
            ))}
          </pre>
        </div>
      ))}
    </div>
  );
}
