import { describe, expect, it } from "vitest";

import { buildGarbageTree, groupGarbageByProject } from "./group-garbage";
import type { ProjectGarbage } from "./group-garbage";

const g = (path: string, project_root: string, size: number): ProjectGarbage => ({
  path,
  name: path.split("/").pop()!,
  size,
  project_type: "Node.js",
  project_root,
});

const D = "/Users/x/Developer";

describe("buildGarbageTree", () => {
  const items = [
    g(`${D}/vyductan/apps/atelier/node_modules`, `${D}/vyductan/apps/atelier`, 300),
    g(`${D}/vyductan/apps/notes/node_modules`, `${D}/vyductan/apps/notes`, 100),
    g(`${D}/QBase/nlabs/apps/a/node_modules`, `${D}/QBase/nlabs`, 50),
    g(`${D}/Thinh/@acme/ui/node_modules`, `${D}/Thinh`, 20),
    g(`${D}/Thinh/apps/otta/node_modules`, `${D}/Thinh/apps/otta`, 10),
  ];
  const tree = buildGarbageTree(groupGarbageByProject(items), D);

  it("nests repos under their parent folder, joining single-child chains", () => {
    expect(tree.map((n) => n.name)).toEqual(["vyductan/apps", "QBase/nlabs", "Thinh"]);
    const va = tree[0]!;
    expect(va.group).toBeUndefined();
    expect(va.children.map((c) => c.name)).toEqual(["atelier", "notes"]);
    expect(va.size).toBe(400);
  });

  it("does not swallow a project into its only child", () => {
    // QBase/nlabs is the project itself: joined name, keeps its group.
    expect(tree[1]!.group?.items).toHaveLength(1);
    expect(tree[1]!.children).toHaveLength(0);
  });

  it("lets a project also hold a nested project", () => {
    const thinh = tree[2]!;
    expect(thinh.group?.items.map((i) => i.path)).toEqual([`${D}/Thinh/@acme/ui/node_modules`]);
    expect(thinh.children.map((c) => c.name)).toEqual(["apps/otta"]);
    expect(thinh.allPaths).toHaveLength(2);
    expect(thinh.size).toBe(30);
  });

  it("keeps a project at the scan root as its own row, counting only its own items", () => {
    const t = buildGarbageTree(
      groupGarbageByProject([
        g(`${D}/node_modules`, D, 5),
        g(`${D}/vyductan/apps/atelier/node_modules`, `${D}/vyductan/apps/atelier`, 300),
      ]),
      D,
    );
    expect(t.map((n) => n.name)).toEqual(["vyductan/apps/atelier", "Developer"]);
    const root = t.find((n) => n.name === "Developer")!;
    expect(root.allPaths).toEqual([`${D}/node_modules`]);
    expect(root.size).toBe(5);
    expect(root.children).toHaveLength(0);
  });
});
