import { describe, expect, it } from "vitest";

import type { InstalledSkill } from "../../lib/skills-client";
import type { PluginAgent } from "../../lib/tauri";
import {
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
): InstalledSkill {
  return {
    ...standalone(name),
    inStore: false,
    plugin: {
      agent,
      plugin,
      marketplace: "official",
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
});
