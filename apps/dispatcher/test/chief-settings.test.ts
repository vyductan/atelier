import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

/*
 * The Chiefs' tasks-MCP fence (ticket 6 security review).
 *
 * Non-triage MCP domains (Canvas, English, Bookmarks, and any future domains)
 * are enforced fail-closed server-side per bot token (`CHIEF_PROFILE` in
 * `apps/vyductan.dev/apps/web/src/services/mcp/tool-policy.ts`), so Chiefs
 * never receive those tools in `tools/list` and local settings do not carry
 * per-tool cross-domain deny lists that drift when tools are added.
 *
 * Local settings retain defense-in-depth denies for the 5 unused or
 * destructive tools within the tasks/flows/attachments domains.
 */
const DEFENSE_IN_DEPTH_DENIES = [
  "delete_task",
  "pick_task",
  "set_flow_step_blocker",
  "start_task_attachment",
  "add_task_attachment",
];

const STALE_CROSS_DOMAIN_PREFIXES = [
  "mcp__vyductan-tasks__canvas_",
  "mcp__vyductan-tasks__english_",
  "mcp__vyductan-tasks__bookmark_",
];

/** What triage needs: read, create, update tasks; read flows. */
const CHIEF_TOOLS = new Set([
  "get_task",
  "list_tasks",
  "find_task_by_name",
  "list_task_types",
  "create_task",
  "update_task",
  "list_flows",
  "get_flow",
  "flows_for_task",
  "debug_auth",
  "echo",
]);

const deny = (relPath: string) =>
  (
    JSON.parse(
      readFileSync(new URL(relPath, import.meta.url), "utf8"),
    ) as {
      permissions: { deny: string[] };
    }
  ).permissions.deny;

const CHIEF_SETTINGS: { name: string; relPath: string }[] = [
  { name: "cos", relPath: "../team/settings/cos.json" },
  { name: "bl3q-lead", relPath: "../team/settings/bl3q-lead.json" },
  { name: "orca/cos", relPath: "../team/orca/settings/cos.json" },
];

for (const { name, relPath } of CHIEF_SETTINGS) {
  describe(`${name} tasks-MCP fence`, () => {
    const rules = deny(relPath);

    it("denies unused and destructive tasks/flows/attachments tools in depth", () => {
      for (const tool of DEFENSE_IN_DEPTH_DENIES) {
        assert.ok(
          rules.includes(`mcp__vyductan-tasks__${tool}`),
          `${name} must deny ${tool}`,
        );
      }
    });

    it("keeps the triage tools open (no server-wide deny either)", () => {
      assert.ok(!rules.includes("mcp__vyductan-tasks"));
      for (const tool of CHIEF_TOOLS) {
        assert.ok(
          !rules.includes(`mcp__vyductan-tasks__${tool}`),
          `${name} must keep ${tool}`,
        );
      }
    });

    it("carries no stale per-tool cross-domain denies", () => {
      const stale = rules.filter((rule) =>
        STALE_CROSS_DOMAIN_PREFIXES.some((prefix) => rule.startsWith(prefix)),
      );
      assert.deepEqual(stale, []);
    });
  });
}
