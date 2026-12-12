// @vitest-environment jsdom

import { createContext, useContext } from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { InstalledSkill } from "../../lib/skills-client";
import type { SkillWorkspace } from "../../lib/tauri";
import { SkillsManagerPanel } from "./skills-manager-panel";

const mocks = vi.hoisted(() => ({
  addSkillWorkspace: vi.fn(),
  addToast: vi.fn(),
  checkSkillUpdates:
    vi.fn<(workspacePath?: string | null) => Promise<string[]>>(),
  clearPluginWorkspaceOverride: vi.fn(),
  getInstalledSkills: vi.fn(),
  getSkillMeta: vi.fn(),
  getSkillUsage: vi.fn(),
  installSkill: vi.fn(),
  listSkillWorkspaces: vi.fn<() => Promise<SkillWorkspace[]>>(),
  listUnviewedSkillChanges: vi.fn<() => Promise<string[]>>(),
  markSkillChangesViewed: vi.fn<() => Promise<void>>(),
  moveSkillScope: vi.fn(),
  openDialog: vi.fn(),
  removeSkillWorkspace: vi.fn(),
  searchSkills: vi.fn(),
  setPluginEnabled: vi.fn(),
  setSkillEnabled: vi.fn(),
  setSkillForAgent: vi.fn(),
  uninstallSkill: vi.fn(),
  updateSkill:
    vi.fn<(name: string, workspacePath?: string | null) => Promise<boolean>>(),
}));

vi.mock("@tauri-apps/plugin-dialog", () => ({
  open: mocks.openDialog,
}));

vi.mock("@acme/ui/components/input", () => ({
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <input {...props} />
  ),
}));

vi.mock("@acme/ui/components/tabs", () => {
  const TabsContext = createContext<{
    value: string;
    onValueChange?: (next: string) => void;
  }>({ value: "installed" });

  return {
    Tabs: ({
      value,
      onValueChange,
      children,
      className,
    }: {
      value: string;
      onValueChange?: (next: string) => void;
      children?: React.ReactNode;
      className?: string;
    }) => (
      <TabsContext.Provider value={{ value, onValueChange }}>
        <div className={className}>{children}</div>
      </TabsContext.Provider>
    ),
    TabsList: ({
      children,
      className,
    }: {
      children?: React.ReactNode;
      className?: string;
    }) => <div className={className}>{children}</div>,
    TabsTrigger: ({
      value,
      children,
    }: {
      value: string;
      children?: React.ReactNode;
    }) => {
      const ctx = useContext(TabsContext);
      return (
        <button
          type="button"
          aria-selected={ctx.value === value}
          onClick={() => ctx.onValueChange?.(value)}
        >
          {children}
        </button>
      );
    },
    TabsContent: ({
      value,
      children,
    }: {
      value: string;
      children?: React.ReactNode;
    }) => {
      const ctx = useContext(TabsContext);
      return ctx.value === value ? <div>{children}</div> : null;
    },
  };
});

vi.mock("./skill-content-drawer", () => ({
  SkillContentDrawer: () => null,
}));

vi.mock("../../lib/tauri", () => ({
  addSkillWorkspace: mocks.addSkillWorkspace,
  checkSkillUpdates: mocks.checkSkillUpdates,
  installSkill: mocks.installSkill,
  listSkillWorkspaces: mocks.listSkillWorkspaces,
  listUnviewedSkillChanges: mocks.listUnviewedSkillChanges,
  markSkillChangesViewed: mocks.markSkillChangesViewed,
  removeSkillWorkspace: mocks.removeSkillWorkspace,
  updateSkill: mocks.updateSkill,
}));

vi.mock("../../lib/skills-client", () => ({
  skillsClient: {
    clearPluginWorkspaceOverride: mocks.clearPluginWorkspaceOverride,
    getInstalledSkills: mocks.getInstalledSkills,
    getSkillMeta: mocks.getSkillMeta,
    getSkillUsage: mocks.getSkillUsage,
    moveSkillScope: mocks.moveSkillScope,
    searchSkills: mocks.searchSkills,
    setPluginEnabled: mocks.setPluginEnabled,
    setSkillEnabled: mocks.setSkillEnabled,
    setSkillForAgent: mocks.setSkillForAgent,
    uninstallSkill: mocks.uninstallSkill,
  },
}));

vi.mock("../../store/toast-store", () => ({
  useToastStore: () => ({ addToast: mocks.addToast }),
}));

function makeSkill(
  name: string,
  opts: Partial<InstalledSkill> = {},
): InstalledSkill {
  return {
    name,
    path: `/Users/me/.agents/skills/${name}`,
    scope: "global",
    agents: ["claude-code"],
    inStore: true,
    agentStates: { "claude-code": "on" },
    ...opts,
  };
}

const vyductanWs: SkillWorkspace = {
  id: "vyductan-1",
  name: "vyductan",
  path: "/Users/me/Developer/vyductan",
  displayPath: "~/Developer/vyductan",
  exists: true,
};

const nlabsWs: SkillWorkspace = {
  id: "nlabs-2",
  name: "nlabs",
  path: "/Users/me/Developer/QBase/nlabs",
  displayPath: "~/Developer/QBase/nlabs",
  exists: true,
};

const missingWs: SkillWorkspace = {
  id: "missing-3",
  name: "missing",
  path: "/Users/me/Developer/missing",
  displayPath: "~/Developer/missing",
  exists: false,
};

describe("SkillsManagerPanel", () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    const storage = new Map<string, string>();
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      writable: true,
      value: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => {
          storage.set(key, value);
        },
        removeItem: (key: string) => {
          storage.delete(key);
        },
        clear: () => {
          storage.clear();
        },
      },
    });

    vi.clearAllMocks();
    mocks.listSkillWorkspaces.mockResolvedValue([]);
    mocks.getSkillUsage.mockResolvedValue({
      skills: [],
      since: null,
      scannedFiles: 0,
    });
    mocks.getSkillMeta.mockResolvedValue({});
    mocks.listUnviewedSkillChanges.mockResolvedValue([]);
    mocks.markSkillChangesViewed.mockResolvedValue();
    mocks.checkSkillUpdates.mockResolvedValue([]);
    mocks.updateSkill.mockResolvedValue(false);
    mocks.uninstallSkill.mockResolvedValue();
    mocks.searchSkills.mockResolvedValue({
      query: "",
      searchType: "empty",
      skills: [],
      count: 0,
      duration_ms: 0,
    });
  });

  it("loads Global (~) once on mount, ignores window focus, and reloads manually", async () => {
    mocks.getInstalledSkills.mockResolvedValue({
      skills: [makeSkill("archify", { source: "tt-a1i/archify" })],
      agents: [{ id: "claude-code", name: "Claude Code" }],
    });

    render(<SkillsManagerPanel />);
    await screen.findByText("archify");

    window.dispatchEvent(new Event("focus"));
    await new Promise((resolve) => setTimeout(resolve, 25));

    expect(mocks.getInstalledSkills).toHaveBeenCalledTimes(1);
    expect(mocks.getInstalledSkills).toHaveBeenCalledWith(null);

    fireEvent.click(screen.getByRole("button", { name: "Reload skills" }));

    await waitFor(() => {
      expect(mocks.getInstalledSkills).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByText("archify")).toBeTruthy();
  });

  it("avoids double-load in workspace scope and preserves collapsed groups on manual reload", async () => {
    localStorage.setItem("atelier.skills.activeScope", vyductanWs.path);
    mocks.listSkillWorkspaces.mockResolvedValue([vyductanWs, nlabsWs]);
    mocks.getInstalledSkills.mockImplementation(
      async (scope?: string | null) => {
        if (scope === vyductanWs.path) {
          return {
            skills: [
              makeSkill("ask-matt", {
                scope: "project",
                source: "mattpocock/skills",
                path: `${vyductanWs.path}/.agents/skills/ask-matt`,
              }),
            ],
            agents: [{ id: "claude-code", name: "Claude Code" }],
          };
        }
        return {
          skills: [makeSkill("archify", { source: "tt-a1i/archify" })],
          agents: [{ id: "claude-code", name: "Claude Code" }],
        };
      },
    );

    render(<SkillsManagerPanel />);
    await screen.findByText("ask-matt");
    await new Promise((resolve) => setTimeout(resolve, 25));

    expect(mocks.getInstalledSkills).toHaveBeenCalledTimes(2);
    expect(mocks.getInstalledSkills).toHaveBeenNthCalledWith(
      1,
      vyductanWs.path,
    );
    expect(mocks.getInstalledSkills).toHaveBeenNthCalledWith(2, null);

    const groupToggle = screen.getByRole("button", {
      name: /^mattpocock\/skills/i,
    });
    expect(groupToggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(groupToggle);
    expect(groupToggle.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: "Reload skills" }));
    await waitFor(() => {
      expect(mocks.getInstalledSkills).toHaveBeenCalledTimes(4);
    });

    expect(
      screen
        .getByRole("button", { name: /^mattpocock\/skills/i })
        .getAttribute("aria-expanded"),
    ).toBe("false");
  });

  it("supports single and batch uninstall for disabled store skills and hides stale Update badges", async () => {
    localStorage.setItem("atelier.skills.activeScope", vyductanWs.path);
    mocks.listSkillWorkspaces.mockResolvedValue([vyductanWs]);
    mocks.checkSkillUpdates.mockResolvedValue(["caveman"]);
    mocks.getInstalledSkills.mockImplementation(
      async (scope?: string | null) => {
        if (scope === vyductanWs.path) {
          return {
            skills: [
              makeSkill("caveman", {
                scope: "project",
                source: "JuliusBrussee/caveman",
                disabled: true,
                agentStates: {},
                path: `${vyductanWs.path}/.agents/skills-disabled/caveman`,
              }),
              makeSkill("caveman-help", {
                scope: "project",
                source: "JuliusBrussee/caveman",
                disabled: true,
                agentStates: {},
                path: `${vyductanWs.path}/.agents/skills-disabled/caveman-help`,
              }),
            ],
            agents: [{ id: "claude-code", name: "Claude Code" }],
          };
        }
        return { skills: [], agents: [] };
      },
    );

    render(<SkillsManagerPanel />);
    await screen.findByText("caveman");
    await waitFor(() => {
      expect(mocks.checkSkillUpdates).toHaveBeenCalledWith(vyductanWs.path);
    });

    expect(screen.queryByText(/^Update(\s+\d+)?$/)).toBeNull();
    expect(
      screen.getByRole("button", { name: "Uninstall caveman" }),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", {
        name: "Uninstall 2 skills in JuliusBrussee/caveman",
      }),
    );
    await screen.findByText("Uninstall 2 skills from vyductan?");
    fireEvent.click(screen.getByRole("button", { name: "Uninstall" }));

    await waitFor(() => {
      expect(mocks.addToast).toHaveBeenCalledWith(
        "Uninstalled 2 skills",
        "success",
      );
    });
    expect(mocks.uninstallSkill.mock.calls).toEqual([
      ["caveman", vyductanWs.path],
      ["caveman-help", vyductanWs.path],
    ]);
  });

  it("checks and updates all existing scopes when clicking Update all scopes", async () => {
    localStorage.setItem("atelier.skills.activeScope", vyductanWs.path);
    mocks.listSkillWorkspaces.mockResolvedValue([
      vyductanWs,
      missingWs,
      nlabsWs,
    ]);
    mocks.getInstalledSkills.mockImplementation(
      async (scope?: string | null) => {
        if (scope === vyductanWs.path) {
          return {
            skills: [
              makeSkill("ask-matt", {
                scope: "project",
                source: "mattpocock/skills",
                path: `${vyductanWs.path}/.agents/skills/ask-matt`,
              }),
            ],
            agents: [{ id: "claude-code", name: "Claude Code" }],
          };
        }
        return {
          skills: [makeSkill("archify", { source: "tt-a1i/archify" })],
          agents: [{ id: "claude-code", name: "Claude Code" }],
        };
      },
    );

    render(<SkillsManagerPanel />);
    await screen.findByText("ask-matt");
    await waitFor(() => {
      expect(mocks.checkSkillUpdates).toHaveBeenCalledTimes(1);
    });
    const updateAllBtn = await screen.findByRole("button", {
      name: "Update all scopes",
    });
    await waitFor(() => {
      expect((updateAllBtn as HTMLButtonElement).disabled).toBe(false);
    });

    mocks.checkSkillUpdates.mockClear();
    mocks.checkSkillUpdates.mockImplementation(async (ws?: string | null) => {
      if (ws === null) return ["archify"];
      if (ws === nlabsWs.path) return ["tdd"];
      return [];
    });
    mocks.updateSkill.mockImplementation(
      async (name: string, ws?: string | null) =>
        name === "archify" && ws === null,
    );

    fireEvent.click(updateAllBtn);

    await waitFor(() => {
      expect(mocks.addToast).toHaveBeenCalledWith(
        "Updated 2 skills in 2 scopes · 1 changed",
        "success",
      );
    });
    expect(mocks.checkSkillUpdates.mock.calls.map(([ws]) => ws)).toEqual([
      null,
      vyductanWs.path,
      nlabsWs.path,
    ]);
    expect(mocks.updateSkill.mock.calls).toEqual([
      ["archify", null],
      ["tdd", nlabsWs.path],
    ]);
  });
});
