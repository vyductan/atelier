import type { SkillSymlink, SkillSymlinkStatus } from "../../lib/tauri";

export interface SymlinkAgentInfo {
  id: string;
  label: string;
  priority: number;
}

const AGENT_MATCHERS: readonly {
  prefixes: readonly string[];
  info: SymlinkAgentInfo;
}[] = [
  {
    prefixes: ["~/.claude/"],
    info: { id: "claude-code", label: "Claude Code", priority: 1 },
  },
  {
    prefixes: ["~/.gemini/config/", "~/.gemini/antigravity/"],
    info: { id: "antigravity", label: "Antigravity", priority: 2 },
  },
  {
    prefixes: ["~/.gemini/antigravity-ide/"],
    info: { id: "antigravity-ide", label: "Antigravity IDE", priority: 3 },
  },
  {
    prefixes: ["~/.gemini/skills/"],
    info: { id: "gemini-cli", label: "Gemini CLI", priority: 4 },
  },
  {
    prefixes: ["~/.codex/"],
    info: { id: "codex", label: "Codex", priority: 5 },
  },
  {
    prefixes: ["~/.cursor/"],
    info: { id: "cursor", label: "Cursor", priority: 6 },
  },
  {
    prefixes: ["~/.codeium/windsurf/", "~/.windsurf/"],
    info: { id: "windsurf", label: "Windsurf", priority: 7 },
  },
  {
    prefixes: ["~/.roo/"],
    info: { id: "roo-code", label: "Roo Code", priority: 8 },
  },
  {
    prefixes: ["~/.cline/"],
    info: { id: "cline", label: "Cline", priority: 9 },
  },
  {
    prefixes: ["~/.agents/"],
    info: { id: "agents", label: "Agents Store", priority: 10 },
  },
];

const STATUS_RANK: Record<SkillSymlinkStatus, number> = {
  active: 0,
  parked: 1,
  saved: 2,
};

export function identifySymlinkAgent(
  displayPath: string,
): SymlinkAgentInfo | null {
  for (const matcher of AGENT_MATCHERS) {
    if (
      matcher.prefixes.some(
        (prefix) =>
          displayPath.startsWith(prefix) ||
          displayPath.includes(prefix.slice(1)),
      )
    ) {
      return matcher.info;
    }
  }
  return null;
}

export function sortSymlinks(links: readonly SkillSymlink[]): SkillSymlink[] {
  return [...links].sort((a, b) => {
    const statusDiff = STATUS_RANK[a.status] - STATUS_RANK[b.status];
    if (statusDiff !== 0) return statusDiff;
    const priorityA = identifySymlinkAgent(a.displayPath)?.priority ?? 100;
    const priorityB = identifySymlinkAgent(b.displayPath)?.priority ?? 100;
    if (priorityA !== priorityB) return priorityA - priorityB;
    return a.displayPath.localeCompare(b.displayPath);
  });
}

export function filterSymlinks(
  links: readonly SkillSymlink[],
  query: string,
): SkillSymlink[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...links];
  return links.filter((link) => {
    const agent = identifySymlinkAgent(link.displayPath);
    return (
      link.displayPath.toLowerCase().includes(needle) ||
      link.target.toLowerCase().includes(needle) ||
      link.status.toLowerCase().includes(needle) ||
      (agent?.label.toLowerCase().includes(needle) ?? false) ||
      link.aliases.some((alias) => alias.toLowerCase().includes(needle))
    );
  });
}
