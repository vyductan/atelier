import { describe, expect, it } from "vitest";

import type { InstalledSkill } from "../../lib/skills-client";
import type { SkillWorkspace } from "../../lib/tauri";
import {
  buildAllScopeTargets,
  buildMoveTargets,
  canUninstallSkill,
  computeInheritedGlobal,
  formatAllScopesProgress,
  formatAllScopesUpdateToast,
} from "./workspace-scope";

function skill(
  name: string,
  opts: Partial<InstalledSkill> = {},
): InstalledSkill {
  return {
    name,
    path: `/s/${name}`,
    scope: "global",
    agents: [],
    inStore: true,
    agentStates: {},
    ...opts,
  };
}

describe("computeInheritedGlobal", () => {
  it("lists active non-plugin global skills and flags workspace overlaps", () => {
    const globalSkills = [
      skill("archify"),
      skill("tdd"),
      skill("disabled-one", { disabled: true }),
      skill("parked-one", {
        agentStates: { "claude-code": "off", antigravity: "off" },
      }),
      skill("plugin-skill", {
        inStore: false,
        plugin: {
          agent: "claude-code",
          plugin: "caveman",
          marketplace: "official",
          kind: "skill",
          invokeName: "caveman:plugin-skill",
          enabled: true,
          readOnly: false,
          detail: null,
        },
      }),
    ];
    const workspaceSkills = [
      skill("tdd", { scope: "project" }),
      skill("ask-matt", { scope: "project" }),
      skill("archify", { scope: "project", disabled: true }),
    ];

    const summary = computeInheritedGlobal(globalSkills, workspaceSkills);
    expect(summary.inherited.map((s) => s.name)).toEqual(["archify", "tdd"]);
    expect([...summary.overlappingNames]).toEqual(["tdd"]);
  });
});

describe("buildMoveTargets", () => {
  const workspaces: SkillWorkspace[] = [
    {
      id: "vyductan-1",
      name: "vyductan",
      path: "/Users/me/Developer/vyductan",
      displayPath: "~/Developer/vyductan",
      exists: true,
    },
    {
      id: "nlabs-2",
      name: "nlabs",
      path: "/Users/me/Developer/QBase/nlabs",
      displayPath: "~/Developer/QBase/nlabs",
      exists: true,
    },
    {
      id: "missing-3",
      name: "missing",
      path: "/Users/me/Developer/missing",
      displayPath: "~/Developer/missing",
      exists: false,
    },
  ];

  it("offers existing workspaces from global", () => {
    expect(buildMoveTargets(null, workspaces)).toEqual([
      {
        id: "vyductan-1",
        label: "vyductan",
        workspacePath: "/Users/me/Developer/vyductan",
      },
      {
        id: "nlabs-2",
        label: "nlabs",
        workspacePath: "/Users/me/Developer/QBase/nlabs",
      },
    ]);
  });

  it("includes Global and other existing workspaces from a workspace scope", () => {
    expect(
      buildMoveTargets("/Users/me/Developer/vyductan", workspaces),
    ).toEqual([
      { id: "global", label: "Global (~)", workspacePath: null },
      {
        id: "nlabs-2",
        label: "nlabs",
        workspacePath: "/Users/me/Developer/QBase/nlabs",
      },
    ]);
  });
});

describe("canUninstallSkill", () => {
  it("allows active, disabled, and all-parked store skills", () => {
    expect(canUninstallSkill(skill("archify"))).toBe(true);
    expect(canUninstallSkill(skill("caveman", { disabled: true }))).toBe(true);
    expect(
      canUninstallSkill(
        skill("parked-store", {
          agentStates: { "claude-code": "off", antigravity: "off" },
        }),
      ),
    ).toBe(true);
  });

  it("allows active non-store agent skills, rejects parked non-store and plugin skills", () => {
    expect(
      canUninstallSkill(
        skill("local-skill", {
          inStore: false,
          agentStates: { "claude-code": "on" },
        }),
      ),
    ).toBe(true);
    expect(
      canUninstallSkill(
        skill("parked-local", {
          inStore: false,
          agentStates: { "claude-code": "off" },
        }),
      ),
    ).toBe(false);
    expect(
      canUninstallSkill(
        skill("plugin-skill", {
          inStore: false,
          plugin: {
            agent: "claude-code",
            plugin: "pstack",
            marketplace: "cursor-plugins",
            kind: "skill",
            invokeName: "pstack:plugin-skill",
            enabled: true,
            readOnly: false,
            detail: null,
          },
        }),
      ),
    ).toBe(false);
  });
});

describe("buildAllScopeTargets", () => {
  it("starts with Global (~) followed by existing workspaces", () => {
    const workspaces: SkillWorkspace[] = [
      {
        id: "vyductan-1",
        name: "vyductan",
        path: "/Users/me/Developer/vyductan",
        displayPath: "~/Developer/vyductan",
        exists: true,
      },
      {
        id: "missing-2",
        name: "missing",
        path: "/Users/me/Developer/missing",
        displayPath: "~/Developer/missing",
        exists: false,
      },
      {
        id: "nlabs-3",
        name: "nlabs",
        path: "/Users/me/Developer/QBase/nlabs",
        displayPath: "~/Developer/QBase/nlabs",
        exists: true,
      },
    ];

    expect(buildAllScopeTargets(workspaces)).toEqual([
      { workspacePath: null, label: "Global (~)" },
      { workspacePath: "/Users/me/Developer/vyductan", label: "vyductan" },
      { workspacePath: "/Users/me/Developer/QBase/nlabs", label: "nlabs" },
    ]);
  });
});

describe("formatAllScopesProgress", () => {
  it("formats checking and updating phases", () => {
    expect(
      formatAllScopesProgress({
        phase: "checking",
        scopeLabel: "vyductan",
        completedScopes: 1,
        totalScopes: 4,
      }),
    ).toBe("Checking vyductan (2/4)…");

    expect(
      formatAllScopesProgress({
        phase: "updating",
        scopeLabel: "nlabs",
        skillName: "tdd",
        completedScopes: 2,
        totalScopes: 4,
      }),
    ).toBe("Updating tdd · nlabs…");
  });
});

describe("formatAllScopesUpdateToast", () => {
  it("summarizes up-to-date, success, failure, and partial runs", () => {
    expect(
      formatAllScopesUpdateToast({
        checkedScopes: 4,
        updatedCount: 0,
        updatedScopes: [],
        changed: [],
        failed: [],
      }),
    ).toEqual({
      variant: "success",
      message: "All 4 scopes are up to date",
    });

    expect(
      formatAllScopesUpdateToast({
        checkedScopes: 4,
        updatedCount: 1,
        updatedScopes: ["vyductan"],
        changed: [],
        failed: [],
      }),
    ).toEqual({
      variant: "success",
      message: "Updated 1 skill in vyductan · no content changed",
    });

    expect(
      formatAllScopesUpdateToast({
        checkedScopes: 4,
        updatedCount: 3,
        updatedScopes: ["vyductan", "nlabs"],
        changed: ["tdd (vyductan)", "pr (nlabs)"],
        failed: [],
      }),
    ).toEqual({
      variant: "success",
      message: "Updated 3 skills in 2 scopes · 2 changed",
    });

    expect(
      formatAllScopesUpdateToast({
        checkedScopes: 2,
        updatedCount: 0,
        updatedScopes: [],
        changed: [],
        failed: ["Global (~): check failed"],
      }),
    ).toEqual({
      variant: "error",
      message: "Update all scopes failed: Global (~): check failed",
    });

    expect(
      formatAllScopesUpdateToast({
        checkedScopes: 4,
        updatedCount: 2,
        updatedScopes: ["vyductan"],
        changed: ["tdd (vyductan)"],
        failed: ["pr (nlabs)"],
      }),
    ).toEqual({
      variant: "error",
      message: "Updated 2 skills (1 changed); failed: pr (nlabs)",
    });
  });
});
