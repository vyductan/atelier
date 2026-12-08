import type {
  AppInfo,
  LeftoverApp,
  LibraryFile,
  UninstallerListItem,
} from "./types";

export function resolveSelectedFiles(
  item: UninstallerListItem,
  discoveredFiles: LibraryFile[],
  applicationBundle: LibraryFile,
): LibraryFile[] {
  if (item.isVirtual) {
    return item.files;
  }

  return [applicationBundle, ...discoveredFiles];
}

export function buildUninstallerListItems(
  apps: AppInfo[],
  leftovers: LeftoverApp[],
): UninstallerListItem[] {
  const installedBundleIds = new Set(apps.map((app) => app.bundle_id));

  const installedItems: UninstallerListItem[] = apps.map((app) => ({
    id: `installed:${app.bundle_id || app.path}`,
    name: app.name,
    path: app.path,
    bundleId: app.bundle_id,
    size: app.size,
    kind: app.kind,
    lastAccessed: app.last_accessed,
    isVirtual: false,
    files: [],
  }));

  // Installed app names per vendor, to flag leftovers that may still be in use.
  const installedByVendor = new Map<string, string[]>();
  for (const app of apps) {
    if (!app.bundle_id) continue;
    const key = vendorKey(app.bundle_id);
    installedByVendor.set(key, [...(installedByVendor.get(key) ?? []), app.name]);
  }

  const leftoverRow = (group: LeftoverApp, extra: Partial<UninstallerListItem>): UninstallerListItem => ({
    id: `leftover:${group.bundle_id}`,
    name: group.bundle_id,
    path: `leftover:${group.bundle_id}`,
    bundleId: group.bundle_id,
    size: group.size,
    kind: "Leftover",
    lastAccessed: Math.max(0, ...group.files.map((file) => file.last_accessed)),
    isVirtual: true,
    files: [...group.files],
    ...extra,
  });

  // 1. A leftover whose bundle id extends an installed app's id is that app's
  //    own data (com.vng.zalo.ShipIt under Zalo): nest it under the app.
  const unowned: LeftoverApp[] = [];
  for (const group of leftovers) {
    if (installedBundleIds.has(group.bundle_id)) continue;
    const owner = ownerOf(group.bundle_id, installedItems);
    if (owner) {
      owner.children = [...(owner.children ?? []), leftoverRow(group, { owner: owner.name })];
    } else {
      unowned.push(group);
    }
  }

  // 2. The rest: one row per vendor; vendors with several bundles open into them.
  const byVendor = new Map<string, LeftoverApp[]>();
  for (const group of unowned) {
    const key = vendorKey(group.bundle_id);
    byVendor.set(key, [...(byVendor.get(key) ?? []), group]);
  }

  const virtualItems: UninstallerListItem[] = [...byVendor.entries()].map(([vendor, groups]) => {
    const siblings = installedByVendor.get(vendor);
    const flag = siblings ? { installedSiblings: siblings } : {};
    if (groups.length === 1) return leftoverRow(groups[0]!, flag);
    const files = groups.flatMap((g) => g.files);
    return {
      id: `leftover-vendor:${vendor}`,
      name: vendor,
      path: `leftover-vendor:${vendor}`,
      bundleId: `${vendor}.*`,
      size: groups.reduce((sum, g) => sum + g.size, 0),
      kind: `Leftover · ${groups.length} bundle`,
      lastAccessed: Math.max(0, ...files.map((file) => file.last_accessed)),
      isVirtual: true,
      files,
      bundleIds: groups.map((g) => g.bundle_id).sort(),
      children: groups.map((g) => leftoverRow(g, flag)).sort((l, r) => r.size - l.size),
      ...flag,
    };
  });

  for (const item of installedItems) item.children?.sort((l, r) => r.size - l.size);

  return [...installedItems, ...virtualItems].sort((left, right) =>
    left.name.localeCompare(right.name),
  );
}

/**
 * Installed app with the longest bundle id that `bundleId` belongs to:
 *   com.vng.zalo                -> com.vng.zalo.ShipIt                    (".": sub-component)
 *   com.firecore.infuse         -> com.firecore.infuse~iosmac             ("~": iPad app on Mac)
 *   com.lamquangminh.evkey      -> com.lamquangminh.evkeyhelper           (glued helper/launcher/agent)
 *   com.rileytestut.AltServer   -> com.rileytestut.AltServer-LaunchAtLoginHelper
 * A bare shared prefix is not enough: com.foo does not own com.foobar.
 */
export function ownerOf(bundleId: string, installed: UninstallerListItem[]): UninstallerListItem | undefined {
  const id = bundleId.toLowerCase();
  let best: UninstallerListItem | undefined;
  for (const app of installed) {
    const prefix = app.bundleId.toLowerCase();
    if (!prefix || !id.startsWith(prefix) || id === prefix) continue;
    const rest = id.slice(prefix.length);
    const belongs =
      rest[0] === "." ||
      rest[0] === "~" ||
      /^-?(?:(?:launch|login)[a-z0-9-]*)?(?:helper|launcher|agent|daemon)\b/.test(rest);
    if (belongs && prefix.length > (best?.bundleId.length ?? 0)) best = app;
  }
  return best;
}

export function filterUninstallerListItems(
  items: UninstallerListItem[],
  search: string,
): UninstallerListItem[] {
  const q = search.trim().toLowerCase();
  if (!q) return items;

  const hit = (item: UninstallerListItem) =>
    item.name.toLowerCase().includes(q) || item.bundleId.toLowerCase().includes(q);

  // A parent that matches keeps all its children; otherwise it stays only to
  // show the children that match.
  return items.flatMap((item) => {
    if (hit(item)) return [item];
    const kids = item.children?.filter(hit) ?? [];
    return kids.length ? [{ ...item, children: kids }] : [];
  });
}

// Code-hosting namespaces are not vendors: com.github.wez and
// com.github.Electron are unrelated authors, so the vendor is one label deeper.
const HOSTING = new Set(["github", "gitlab", "bitbucket", "sourceforge", "codeberg"]);

/** "com.rogueamoeba.Audio-Hijack" -> "com.rogueamoeba"; "com.github.wez.wezterm" -> "com.github.wez". */
export function vendorKey(bundleId: string): string {
  const parts = bundleId.toLowerCase().split(".");
  const depth = HOSTING.has(parts[1] ?? "") ? 3 : 2;
  return parts.length > depth ? parts.slice(0, depth).join(".") : parts.join(".");
}
