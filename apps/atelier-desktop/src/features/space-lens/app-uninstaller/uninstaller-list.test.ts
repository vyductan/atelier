import { describe, expect, test } from "vitest";

import {
  buildUninstallerListItems,
  filterUninstallerListItems,
  resolveSelectedFiles,
  vendorKey,
} from "./uninstaller-list";
import type { AppInfo, LeftoverApp, LibraryFile, UninstallerListItem } from "./types";

const installedApps: AppInfo[] = [
  {
    name: "Calculator",
    path: "/Applications/Calculator.app",
    bundle_id: "com.apple.calculator",
    size: 1024,
    kind: "Application",
    last_accessed: 1713686400,
  },
];

const leftoverOnly: LeftoverApp = {
  bundle_id: "com.electron.onvue",
  size: 4096,
  files: [
    {
      name: "com.electron.onvue.plist",
      path: "/Users/vyductan/Library/Preferences/com.electron.onvue.plist",
      size: 4096,
      kind: "PLIST File",
      last_accessed: 1713772800,
    },
  ],
};

describe("buildUninstallerListItems", () => {
  test("creates a virtual row for leftovers with no installed app", () => {
    const items = buildUninstallerListItems(installedApps, [leftoverOnly]);

    expect(items).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          id: "leftover:com.electron.onvue",
          name: "com.electron.onvue",
          bundleId: "com.electron.onvue",
          kind: "Leftover",
          isVirtual: true,
          size: 4096,
          files: leftoverOnly.files,
        }),
      ]),
    );
  });

  test("does not duplicate a bundle that is already installed", () => {
    const duplicateLeftover: LeftoverApp = {
      bundle_id: "com.apple.calculator",
      size: 2048,
      files: [
        {
          name: "com.apple.calculator.plist",
          path: "/Users/vyductan/Library/Preferences/com.apple.calculator.plist",
          size: 2048,
          kind: "PLIST File",
          last_accessed: 1713772800,
        },
      ],
    };

    const items = buildUninstallerListItems(installedApps, [duplicateLeftover]);

    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      id: "installed:com.apple.calculator",
      isVirtual: false,
    });
  });
});

describe("resolveSelectedFiles", () => {
  test("installed apps prepend the application bundle", () => {
    const item: UninstallerListItem = {
      id: "installed:com.apple.calculator",
      name: "Calculator",
      path: "/Applications/Calculator.app",
      bundleId: "com.apple.calculator",
      size: 1024,
      kind: "Application",
      lastAccessed: 1713686400,
      isVirtual: false,
      files: [],
    };
    const applicationBundle: LibraryFile = {
      name: "Calculator.app",
      path: "/Applications/Calculator.app",
      size: 1024,
      kind: "Application",
      last_accessed: 1713686400,
    };
    const discoveredFiles: LibraryFile[] = [
      {
        name: "com.apple.calculator.plist",
        path: "/Users/vyductan/Library/Preferences/com.apple.calculator.plist",
        size: 2048,
        kind: "PLIST File",
        last_accessed: 1713772800,
      },
    ];

    expect(resolveSelectedFiles(item, discoveredFiles, applicationBundle)).toEqual([
      applicationBundle,
      ...discoveredFiles,
    ]);
  });

  test("virtual rows return leftover files only", () => {
    const item: UninstallerListItem = {
      id: "leftover:com.electron.onvue",
      name: "com.electron.onvue",
      path: "leftover:com.electron.onvue",
      bundleId: "com.electron.onvue",
      size: 4096,
      kind: "Leftover",
      lastAccessed: 1713772800,
      isVirtual: true,
      files: leftoverOnly.files,
    };
    const applicationBundle: LibraryFile = {
      name: "OnVue.app",
      path: "/Applications/OnVue.app",
      size: 4096,
      kind: "Application",
      last_accessed: 1713686400,
    };
    const discoveredFiles: LibraryFile[] = [
      {
        name: "ignored.plist",
        path: "/Users/vyductan/Library/Preferences/ignored.plist",
        size: 1,
        kind: "PLIST File",
        last_accessed: 1713772801,
      },
    ];

    expect(resolveSelectedFiles(item, discoveredFiles, applicationBundle)).toEqual(
      leftoverOnly.files,
    );
  });
});

describe("filterUninstallerListItems", () => {
  test("matches both installed rows and virtual leftover rows", () => {
    const items = buildUninstallerListItems(installedApps, [leftoverOnly]);

    expect(filterUninstallerListItems(items, "calc")).toHaveLength(1);
    expect(filterUninstallerListItems(items, "onvue")).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ bundleId: "com.electron.onvue", isVirtual: true }),
      ]),
    );
  });
});

describe("vendor grouping", () => {
  const lf = (bundle_id: string, size: number): LeftoverApp => ({
    bundle_id,
    size,
    files: [{ name: `${bundle_id}.plist`, path: `/L/${bundle_id}.plist`, size, kind: "PLIST File", last_accessed: 1 }],
  });

  test("merges leftovers of one vendor into one row with every file", () => {
    const items = buildUninstallerListItems([], [
      lf("com.rogueamoeba.APE", 4),
      lf("com.rogueamoeba.audiohijack", 4),
      lf("com.electron.onvue", 8),
    ]);
    const ra = items.find((i) => i.name === "com.rogueamoeba")!;
    expect(ra.bundleIds).toEqual(["com.rogueamoeba.APE", "com.rogueamoeba.audiohijack"]);
    expect(ra.files).toHaveLength(2);
    expect(ra.size).toBe(8);
    expect(items.find((i) => i.name === "com.electron.onvue")!.bundleIds).toBeUndefined();
  });

  test("flags vendor leftovers when an app of that vendor is still installed", () => {
    const soundSource: AppInfo = {
      name: "SoundSource",
      path: "/Applications/SoundSource.app",
      bundle_id: "com.rogueamoeba.soundsource",
      size: 1,
      kind: "Application",
      last_accessed: 1,
    };
    const items = buildUninstallerListItems([soundSource], [lf("com.rogueamoeba.APE", 4), lf("com.rogueamoeba.ACE", 4)]);
    expect(items.find((i) => i.isVirtual)!.installedSiblings).toEqual(["SoundSource"]);
  });
});

describe("leftovers nested under their app", () => {
  const lf = (bundle_id: string, size: number): LeftoverApp => ({
    bundle_id,
    size,
    files: [{ name: bundle_id, path: `/L/${bundle_id}`, size, kind: "Folder", last_accessed: 1 }],
  });
  const zalo: AppInfo = {
    name: "Zalo",
    path: "/Applications/Zalo.app",
    bundle_id: "com.vng.zalo",
    size: 100,
    kind: "Application",
    last_accessed: 1,
  };

  test("a leftover extending an installed app's bundle id becomes its child", () => {
    const items = buildUninstallerListItems([zalo], [lf("com.vng.zalo.ShipIt", 76)]);
    expect(items).toHaveLength(1);
    const child = items[0]!.children![0]!;
    expect(child).toMatchObject({ name: "com.vng.zalo.ShipIt", owner: "Zalo", isVirtual: true });
  });

  test("a mere vendor match is not ownership: com.vng.other stays its own row", () => {
    const items = buildUninstallerListItems([zalo], [lf("com.vng.other", 4)]);
    expect(items.map((i) => i.name)).toEqual(["com.vng.other", "Zalo"]);
    expect(items[0]!.installedSiblings).toEqual(["Zalo"]);
    expect(items[1]!.children).toBeUndefined();
  });

  test("a vendor group opens into one child per bundle", () => {
    const items = buildUninstallerListItems([], [lf("com.x.a", 1), lf("com.x.b", 9)]);
    expect(items[0]!.children!.map((c) => c.name)).toEqual(["com.x.b", "com.x.a"]);
  });

  test("search finds a nested leftover and keeps its parent", () => {
    const items = buildUninstallerListItems([zalo], [lf("com.vng.zalo.ShipIt", 76)]);
    const found = filterUninstallerListItems(items, "shipit");
    expect(found[0]!.name).toBe("Zalo");
    expect(found[0]!.children!.map((c) => c.name)).toEqual(["com.vng.zalo.ShipIt"]);
  });
});

describe("ownership and vendor edge cases", () => {
  const app = (bundle_id: string, name: string): AppInfo => ({
    name, path: `/Applications/${name}.app`, bundle_id, size: 1, kind: "Application", last_accessed: 1,
  });
  const lf = (bundle_id: string): LeftoverApp => ({
    bundle_id, size: 4, files: [{ name: bundle_id, path: `/L/${bundle_id}`, size: 4, kind: "Folder", last_accessed: 1 }],
  });

  test("~iosmac and glued helper ids nest under their app", () => {
    const items = buildUninstallerListItems(
      [app("com.firecore.infuse", "Infuse"), app("com.lamquangminh.evkey", "EVKey")],
      [lf("com.firecore.infuse~iosmac"), lf("com.lamquangminh.evkeyhelper")],
    );
    expect(items.map((i) => [i.name, i.children?.map((c) => c.name)])).toEqual([
      ["EVKey", ["com.lamquangminh.evkeyhelper"]],
      ["Infuse", ["com.firecore.infuse~iosmac"]],
    ]);
  });

  test("-LaunchAtLoginHelper and -LoginHelper nest under their app, while sibling variants stay separate", () => {
    const items = buildUninstallerListItems(
      [app("com.rileytestut.AltServer", "AltServer"), app("com.foo.App", "App")],
      [
        lf("com.rileytestut.AltServer-LaunchAtLoginHelper"),
        lf("com.foo.App-LoginHelper"),
        lf("com.foo.App-Pro"),
      ],
    );
    expect(items.find((i) => i.name === "AltServer")!.children!.map((c) => c.name)).toEqual([
      "com.rileytestut.AltServer-LaunchAtLoginHelper",
    ]);
    expect(items.find((i) => i.name === "App")!.children!.map((c) => c.name)).toEqual([
      "com.foo.App-LoginHelper",
    ]);
    expect(items.find((i) => i.name === "com.foo.App-Pro")).toMatchObject({
      isVirtual: true,
      installedSiblings: ["App"],
    });
  });

  test("a shared prefix alone is not ownership", () => {
    const items = buildUninstallerListItems([app("com.foo", "Foo")], [lf("com.foobar.x")]);
    expect(items.find((i) => i.name === "Foo")!.children).toBeUndefined();
  });

  test("code-hosting namespaces are not one vendor", () => {
    expect(vendorKey("com.github.Electron")).toBe("com.github.electron");
    expect(vendorKey("com.github.wez.wezterm")).toBe("com.github.wez");
    const items = buildUninstallerListItems([app("com.github.wez.wezterm", "WezTerm")], [lf("com.github.Electron")]);
    expect(items.find((i) => i.name === "com.github.Electron")!.installedSiblings).toBeUndefined();
  });
});
