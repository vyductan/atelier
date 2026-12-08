export type AppInfo = {
  name: string;
  path: string;
  bundle_id: string;
  size: number;
  kind: string;
  last_accessed: number;
};

export type LibraryFile = {
  name: string;
  path: string;
  size: number;
  kind: string;
  last_accessed: number;
};

export type LeftoverApp = {
  bundle_id: string;
  size: number;
  files: LibraryFile[];
};

export type UninstallerListItem = {
  id: string;
  name: string;
  path: string;
  bundleId: string;
  size: number;
  kind: string;
  lastAccessed: number;
  isVirtual: boolean;
  files: LibraryFile[];
  /** Leftover row merging several bundle ids of one vendor (com.rogueamoeba.*). */
  bundleIds?: string[];
  /** Installed apps from the same vendor: "leftovers" may be shared parts they still use. */
  installedSiblings?: string[];
  /** Installed app this leftover belongs to (its bundle id extends the app's: com.vng.zalo.ShipIt). */
  owner?: string;
  /** Rows shown nested under this one: an app's own leftovers, or a vendor group's bundles. */
  children?: UninstallerListItem[];
};
