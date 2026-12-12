import { describe, expect, it } from "vitest";

import type { InstalledSkill, SkillUsage } from "../../lib/skills-client";
import type { PluginAgent } from "../../lib/tauri";
import {
  buildGroupedSections,
  clearPluginOverrideFlag,
  countDisabledPlugins,
  groupPlugin,
  setPluginFlag,
  withDisabledPlugins,
} from "./plugin-groups";

function standalone(name: string): InstalledSkill {
  return {
    name,
    path: `/s/${name}`,
    scope: "global",
    agents: [],
    inStore: true,
    agentStates: {},
  };
}

function fromPlugin(
  name: string,
  plugin: string,
  enabled: boolean,
  agent: PluginAgent = "claude-code",
  readOnly = false,
  marketplace = "official",
): InstalledSkill {
  return {
    ...standalone(name),
    inStore: false,
    plugin: {
      agent,
      plugin,
      marketplace,
      kind: "skill",
      invokeName: agent === "antigravity" ? name : `${plugin}:${name}`,
      enabled,
      readOnly,
      detail: null,
    },
  };
}

describe("groupPlugin", () => {
  it("names the plugin when every skill in the group comes from it", () => {
    expect(
      groupPlugin([
        fromPlugin("a", "caveman", true),
        fromPlugin("b", "caveman", true),
      ]),
    ).toEqual({
      id: "caveman@official",
      agent: "claude-code",
      enabled: true,
      readOnly: false,
    });
    expect(
      groupPlugin([fromPlugin("mop", "vyductan", true, "antigravity")]),
    ).toEqual({
      id: "vyductan@official",
      agent: "antigravity",
      enabled: true,
      readOnly: false,
    });
    expect(
      groupPlugin([
        fromPlugin("migrate-workflows", "builtin", true, "antigravity", true),
      ]),
    ).toEqual({
      id: "builtin@official",
      agent: "antigravity",
      enabled: true,
      readOnly: true,
    });
  });

  it("gives no plugin switch to mixed, cross-agent, or standalone groups", () => {
    expect(
      groupPlugin([fromPlugin("a", "caveman", true), standalone("b")]),
    ).toBeNull();
    expect(
      groupPlugin([
        fromPlugin("a", "caveman", true),
        fromPlugin("b", "vercel", true),
      ]),
    ).toBeNull();
    expect(
      groupPlugin([
        fromPlugin("a", "vyductan", true, "claude-code"),
        fromPlugin("b", "vyductan", true, "antigravity"),
      ]),
    ).toBeNull();
    expect(groupPlugin([standalone("a")])).toBeNull();
    expect(groupPlugin([])).toBeNull();
  });
});

describe("disabled plugins", () => {
  const groups: [string, InstalledSkill[]][] = [
    ["mattpocock/skills", [standalone("grilling")]],
    ["caveman@official", [fromPlugin("caveman", "caveman", true)]],
    [
      "vercel@official",
      [
        fromPlugin("deploy", "vercel", false),
        fromPlugin("env", "vercel", false),
      ],
    ],
    ["superpowers@official", [fromPlugin("tdd", "superpowers", false)]],
  ];

  it("hides their skills and the groups they leave empty", () => {
    expect(withDisabledPlugins(groups, false).map(([group]) => group)).toEqual([
      "mattpocock/skills",
      "caveman@official",
    ]);
  });

  it("shows everything when asked", () => {
    expect(withDisabledPlugins(groups, true)).toBe(groups);
  });

  it("counts plugins, not skills", () => {
    expect(countDisabledPlugins(groups)).toBe(2);
  });
});

describe("setPluginFlag", () => {
  it("flips only that plugin's skills for its agent", () => {
    const skills = [
      fromPlugin("a", "caveman", true, "claude-code"),
      fromPlugin("a2", "caveman", true, "antigravity"),
      fromPlugin("b", "vercel", true, "claude-code"),
      standalone("c"),
    ];
    const next = setPluginFlag(
      skills,
      "caveman@official",
      false,
      "claude-code",
    );
    expect(next.map((skill) => skill.plugin?.enabled)).toEqual([
      false,
      true,
      true,
      undefined,
    ]);
    expect(next[1]).toBe(skills[1]);
    expect(next[2]).toBe(skills[2]);
    expect(next[3]).toBe(skills[3]);
  });

  it("tracks and clears workspace plugin overrides", () => {
    const base = fromPlugin("poteto-mode", "pstack", false, "claude-code");
    if (base.plugin) {
      base.plugin.globalEnabled = false;
      base.plugin.workspaceOverride = null;
    }
    const overridden = setPluginFlag(
      [base],
      "pstack@official",
      true,
      "claude-code",
      true,
    );
    expect(overridden[0]?.plugin?.enabled).toBe(true);
    expect(overridden[0]?.plugin?.workspaceOverride).toBe(true);
    expect(groupPlugin(overridden)?.workspaceOverride).toBe(true);

    const cleared = clearPluginOverrideFlag(
      overridden,
      "pstack@official",
      "claude-code",
    );
    expect(cleared[0]?.plugin?.enabled).toBe(false);
    expect(cleared[0]?.plugin?.workspaceOverride).toBeNull();
  });
});

describe("buildGroupedSections", () => {
  const usageEntry = (
    name: string,
    total: number,
    lastUsed: string | null = null,
  ): [string, SkillUsage] => [
    name,
    {
      name,
      claudeAuto: total,
      claudeSlash: 0,
      antigravityLoad: 0,
      antigravityRequest: 0,
      total,
      last30Days: total,
      lastUsed,
    },
  ];

  it("nests 2+ toggleable plugins of the same marketplace and agent, sorting children and parents", () => {
    const groups: [string, InstalledSkill[]][] = [
      [
        "sdk@antigravity-plugins-official",
        [
          fromPlugin(
            "agent-skill",
            "sdk",
            true,
            "antigravity",
            false,
            "antigravity-plugins-official",
          ),
        ],
      ],
      [
        "chrome@antigravity-plugins-official",
        [
          fromPlugin(
            "a11y",
            "chrome",
            true,
            "antigravity",
            false,
            "antigravity-plugins-official",
          ),
          fromPlugin(
            "lcp",
            "chrome",
            true,
            "antigravity",
            false,
            "antigravity-plugins-official",
          ),
        ],
      ],
      ["Global Agents", [standalone("archify")]],
    ];
    const usage = new Map<string, SkillUsage>([
      usageEntry("lcp", 5, "2026-10-20T00:00:00Z"),
      usageEntry("a11y", 2, "2026-10-18T00:00:00Z"),
      usageEntry("agent-skill", 1, "2026-10-10T00:00:00Z"),
      usageEntry("archify", 4, "2026-10-19T00:00:00Z"),
    ]);

    const byUses = buildGroupedSections(groups, "uses", usage);
    // marketplace total = 5 + 2 + 1 = 8 > Global Agents (4)
    expect(
      byUses.map((s) =>
        s.kind === "marketplace"
          ? s.marketplace
          : s.kind === "group"
            ? s.group
            : "flat",
      ),
    ).toEqual(["antigravity-plugins-official", "Global Agents"]);
    const mk = byUses[0];
    expect(mk?.kind).toBe("marketplace");
    if (mk?.kind === "marketplace") {
      expect(mk.agent).toBe("antigravity");
      expect(mk.plugins.map((p) => p.group)).toEqual([
        "chrome@antigravity-plugins-official",
        "sdk@antigravity-plugins-official",
      ]);
      expect(mk.plugins[0]?.skills.map((s) => s.name)).toEqual(["lcp", "a11y"]);
    }

    const byName = buildGroupedSections(groups, "name", usage);
    expect(
      byName.map((s) =>
        s.kind === "marketplace"
          ? s.marketplace
          : s.kind === "group"
            ? s.group
            : "flat",
      ),
    ).toEqual(["antigravity-plugins-official", "Global Agents"]);
    const mkByName = byName[0];
    if (mkByName?.kind === "marketplace") {
      expect(mkByName.plugins.map((p) => p.group)).toEqual([
        "chrome@antigravity-plugins-official",
        "sdk@antigravity-plugins-official",
      ]);
      expect(mkByName.plugins[0]?.skills.map((s) => s.name)).toEqual([
        "a11y",
        "lcp",
      ]);
    }

    const byLastUsed = buildGroupedSections(groups, "last-used", usage);
    expect(
      byLastUsed.map((s) =>
        s.kind === "marketplace"
          ? s.marketplace
          : s.kind === "group"
            ? s.group
            : "flat",
      ),
    ).toEqual(["antigravity-plugins-official", "Global Agents"]);
  });

  it("unwraps single-plugin marketplaces into flat group sections", () => {
    const groups: [string, InstalledSkill[]][] = [
      [
        "dak@antigravity",
        [fromPlugin("bq", "dak", true, "antigravity", false, "antigravity")],
      ],
    ];
    const sections = buildGroupedSections(groups, "uses", new Map());
    expect(sections).toHaveLength(1);
    expect(sections[0]?.kind).toBe("group");
  });

  it("keeps read-only built-in groups separate from marketplace nesting", () => {
    const groups: [string, InstalledSkill[]][] = [
      [
        "builtin@antigravity",
        [
          fromPlugin(
            "migrate",
            "builtin",
            true,
            "antigravity",
            true,
            "antigravity",
          ),
        ],
      ],
      [
        "dak@antigravity",
        [fromPlugin("bq", "dak", true, "antigravity", false, "antigravity")],
      ],
      [
        "vyductan-tasks@antigravity",
        [
          fromPlugin(
            "tasks",
            "vyductan-tasks",
            true,
            "antigravity",
            false,
            "antigravity",
          ),
        ],
      ],
    ];
    const sections = buildGroupedSections(groups, "name", new Map());
    expect(
      sections.map((s) =>
        s.kind === "marketplace"
          ? `mk:${s.marketplace}`
          : s.kind === "group"
            ? s.group
            : "flat",
      ),
    ).toEqual(["mk:antigravity", "builtin@antigravity"]);
    const mk = sections[0];
    if (mk?.kind === "marketplace") {
      expect(mk.plugins.map((p) => p.group)).toEqual([
        "dak@antigravity",
        "vyductan-tasks@antigravity",
      ]);
    }
  });

  it("does not merge plugins sharing a marketplace name across different agents", () => {
    const groups: [string, InstalledSkill[]][] = [
      [
        "a@shared",
        [fromPlugin("x", "a", true, "claude-code", false, "shared")],
      ],
      [
        "b@shared",
        [fromPlugin("y", "b", true, "antigravity", false, "shared")],
      ],
    ];
    const sections = buildGroupedSections(groups, "name", new Map());
    expect(sections.map((s) => s.kind)).toEqual(["group", "group"]);
  });
});
