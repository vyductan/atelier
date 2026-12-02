import { describe, expect, it } from "vitest";

import { parseDiff } from "./diff-view";

describe("parseDiff", () => {
  it("splits a git diff into files and drops index and ---/+++ lines", () => {
    const files = parseDiff(
      [
        "diff --git a/SKILL.md b/SKILL.md",
        "index 1111111..2222222 100644",
        "--- a/SKILL.md",
        "+++ b/SKILL.md",
        "@@ -1,2 +1,2 @@",
        " keep",
        "-old",
        "+new",
        "diff --git a/extra.md b/extra.md",
        "new file mode 100644",
        "--- /dev/null",
        "+++ b/extra.md",
        "@@ -0,0 +1 @@",
        "+added",
        "",
      ].join("\n"),
    );
    expect(files.map((f) => f.path)).toEqual(["SKILL.md", "extra.md"]);
    expect(files[0]?.lines.map((l) => l.kind)).toEqual([
      "hunk",
      "context",
      "del",
      "add",
    ]);
    expect(files[1]?.lines.map((l) => l.text)).toEqual([
      "new file mode 100644",
      "@@ -0,0 +1 @@",
      "+added",
    ]);
  });

  it("reads a GitHub per-file patch that starts at the first hunk", () => {
    const files = parseDiff("@@ -1 +1 @@\n-a\n+b\n\\ No newline at end of file");
    expect(files).toHaveLength(1);
    expect(files[0]?.path).toBeNull();
    expect(files[0]?.lines.map((l) => l.kind)).toEqual([
      "hunk",
      "del",
      "add",
      "meta",
    ]);
  });
});
