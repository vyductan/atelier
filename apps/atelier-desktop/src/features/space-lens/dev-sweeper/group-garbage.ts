export type ProjectGarbage = {
  name: string;
  path: string;
  size: number;
  project_type: string;
  /** Nearest git repo above the garbage folder (from the Rust scanner). */
  project_root: string;
};

export type GarbageGroup = {
  root: string;
  /** Last path segment of root — the app/repo name shown in the header. */
  name: string;
  items: ProjectGarbage[];
  size: number;
};

/** Group garbage by app (git repo), biggest group first, biggest item first. */
export function groupGarbageByProject(items: ProjectGarbage[]): GarbageGroup[] {
  const byRoot = new Map<string, ProjectGarbage[]>();
  for (const item of items) {
    const root = item.project_root || item.path;
    const list = byRoot.get(root);
    if (list) list.push(item);
    else byRoot.set(root, [item]);
  }

  return [...byRoot.entries()]
    .map(([root, list]) => ({
      root,
      name: root.split("/").filter(Boolean).pop() ?? root,
      items: list.sort((a, b) => b.size - a.size),
      size: list.reduce((sum, i) => sum + i.size, 0),
    }))
    .sort((a, b) => b.size - a.size);
}

/** Path of the garbage folder relative to its project root, e.g. "apps/web/.next". */
export function relativeToRoot(item: ProjectGarbage): string {
  const prefix = item.project_root.endsWith("/") ? item.project_root : item.project_root + "/";
  return item.path.startsWith(prefix) ? item.path.slice(prefix.length) : item.path;
}

/**
 * Folder tree from the scan root down to every project group, so related
 * repos sit under their parent folder (vyductan › apps › atelier …).
 * A node can be both a project (owns `items`) and a parent of other projects,
 * e.g. a non-git workspace holding a git repo in `apps/`.
 */
export type GarbageTreeNode = {
  /** Absolute path of the folder this row stands for. */
  path: string;
  /** Display name; chains of single-child folders are joined: "vyductan/apps". */
  name: string;
  /** Set when this folder is a project group. */
  group?: GarbageGroup;
  children: GarbageTreeNode[];
  /** Every garbage path at or under this node. */
  allPaths: string[];
  size: number;
};

export function buildGarbageTree(groups: GarbageGroup[], scanRoot: string): GarbageTreeNode[] {
  const base = scanRoot.replace(/\/+$/, "");
  const root: GarbageTreeNode = { path: base, name: "", children: [], allPaths: [], size: 0 };

  for (const group of groups) {
    const rel = group.root === base ? "" : group.root.startsWith(base + "/") ? group.root.slice(base.length + 1) : null;
    // A group outside the scan root (should not happen) stays at top level as-is.
    const segments = rel === null ? [group.root] : rel.split("/").filter(Boolean);
    let node = root;
    let path = rel === null ? "" : base;
    for (const seg of segments) {
      path = rel === null ? seg : `${path}/${seg}`;
      let child = node.children.find((c) => c.path === path);
      if (!child) {
        child = { path, name: seg, children: [], allPaths: [], size: 0 };
        node.children.push(child);
      }
      node = child;
    }
    node.group = group;
  }

  const finish = (node: GarbageTreeNode): GarbageTreeNode => {
    let children = node.children.map(finish);
    // Join a plain folder that only leads to one thing: "vyductan" + "apps".
    let current: GarbageTreeNode = { ...node, children };
    while (!current.group && current.children.length === 1 && current !== root && current.name) {
      const only: GarbageTreeNode = current.children[0]!;
      current = { ...only, name: `${current.name}/${only.name}` };
    }
    children = current.children;
    const own = current.group?.items.map((i) => i.path) ?? [];
    current.allPaths = [...own, ...children.flatMap((c) => c.allPaths)];
    current.size = (current.group?.size ?? 0) + children.reduce((s, c) => s + c.size, 0);
    current.children = [...children].sort((a, b) => b.size - a.size);
    return current;
  };

  const top = finish(root);
  // Garbage directly in a project at the scan root itself shows as its own row.
  if (top.group) {
    // Its totals must cover only its own items, not the whole tree below it.
    const own: GarbageTreeNode = {
      ...top,
      name: top.group.name,
      children: [],
      allPaths: top.group.items.map((i) => i.path),
      size: top.group.size,
    };
    return [own, ...top.children].sort((a, b) => b.size - a.size);
  }
  return top.children;
}
