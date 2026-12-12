import { describe, expect, it } from "vitest";

import type { SkillSymlink } from "../../lib/tauri";
import {
  filterSymlinks,
  identifySymlinkAgent,
  sortSymlinks,
} from "./skill-symlinks";

const link = (
  displayPath: string,
  status: SkillSymlink["status"] = "active",
  aliases: string[] = [],
  target = "../../.agents/skills/code-review",
): SkillSymlink => ({
  path: displayPath.replace(/^~/, "/Users/test"),
  displayPath,
  target,
  status,
  aliases,
});

describe("identifySymlinkAgent", () => {
  it("identifies known agent directories and ignores unknown ones", () => {
    expect(identifySymlinkAgent("~/.claude/skills/code-review")).toEqual({
      id: "claude-code",
      label: "Claude Code",
      priority: 1,
    });
    expect(identifySymlinkAgent("~/.gemini/config/skills/code-review")).toEqual(
      {
        id: "antigravity",
        label: "Antigravity",
        priority: 2,
      },
    );
    expect(
      identifySymlinkAgent("~/.codeium/windsurf/skills/code-review"),
    ).toEqual({
      id: "windsurf",
      label: "Windsurf",
      priority: 7,
    });
    expect(identifySymlinkAgent("~/.adal/skills/code-review")).toBeNull();
    expect(
      identifySymlinkAgent("~/Developer/vyductan/.claude/skills/ask-matt"),
    ).toEqual({
      id: "claude-code",
      label: "Claude Code",
      priority: 1,
    });
    expect(
      identifySymlinkAgent("~/Developer/g-bots/.agents/skills/poteto-mode"),
    ).toEqual({
      id: "agents",
      label: "Agents Store",
      priority: 10,
    });
  });
});

describe("sortSymlinks", () => {
  it("sorts by status first, then known agent priority, then path", () => {
    const input = [
      link("~/.codex/skills/x", "saved"),
      link("~/.adal/skills/x", "active"),
      link("~/.claude/skills-disabled/x", "parked"),
      link("~/.gemini/config/skills/x", "active", [
        "~/.gemini/antigravity/skills",
      ]),
      link("~/.claude/skills/x", "active"),
      link("~/.aider-desk/skills/x", "active"),
    ];

    expect(sortSymlinks(input).map((item) => item.displayPath)).toEqual([
      "~/.claude/skills/x",
      "~/.gemini/config/skills/x",
      "~/.adal/skills/x",
      "~/.aider-desk/skills/x",
      "~/.claude/skills-disabled/x",
      "~/.codex/skills/x",
    ]);
  });
});

describe("filterSymlinks", () => {
  const sample = [
    link("~/.claude/skills/code-review", "active"),
    link("~/.gemini/config/skills/code-review", "active", [
      "~/.gemini/antigravity/skills",
    ]),
    link("~/.codeium/windsurf/skills-disabled/code-review", "parked"),
  ];

  it("matches displayPath, agent label, aliases, and status", () => {
    expect(filterSymlinks(sample, "")).toHaveLength(3);
    expect(
      filterSymlinks(sample, "Claude Code").map((l) => l.displayPath),
    ).toEqual(["~/.claude/skills/code-review"]);
    expect(
      filterSymlinks(sample, "antigravity").map((l) => l.displayPath),
    ).toEqual(["~/.gemini/config/skills/code-review"]);
    expect(filterSymlinks(sample, "parked").map((l) => l.displayPath)).toEqual([
      "~/.codeium/windsurf/skills-disabled/code-review",
    ]);
    expect(
      filterSymlinks(sample, "windsurf").map((l) => l.displayPath),
    ).toEqual(["~/.codeium/windsurf/skills-disabled/code-review"]);
  });
});
