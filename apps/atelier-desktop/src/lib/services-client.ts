import { invoke } from "@tauri-apps/api/core";

import type { ServicesOrder } from "../features/services/services-order";

// Mirrors src-tauri/src/features/services. `ServiceDef` keeps the snake_case
// keys of ~/.atelier/services.yaml; runtime facts are camelCase.

export type ServiceKind = "process" | "launchd" | "remote";

export interface ServiceVersionSpec {
  npm?: string | null;
  dir?: string | null;
  github?: string | null;
  cmd?: string | null;
  tag?: string | null;
}

export interface ServiceVersionInfo {
  current: string | null;
  latest: string | null;
  updateAvailable: boolean;
  package: string | null;
  releaseUrl: string | null;
  checkedAtMs: number | null;
}

export interface ServiceDef {
  id: string;
  kind: ServiceKind;
  name: string | null;
  group: string | null;
  cwd: string | null;
  cmd: string | null;
  stop_cmd: string | null;
  port: number | null;
  health: string | null;
  url: string | null;
  label: string | null;
  log: string | null;
  icon: string | null;
  version: ServiceVersionSpec | null;
  env: Record<string, string>;
  keep_alive: boolean;
}

export interface Listener {
  pid: number;
  command: string;
  address: string;
  port: number;
  cwd: string | null;
  /** Executable path, when ps reports one. */
  exe: string | null;
  /** App bundle the process ships in, or its parent's. */
  app: string | null;
  /** Executable ships with macOS. */
  system: boolean;
  launchdLabel: string | null;
  launchdPlist: string | null;
}

/** `known:` entry in services.yaml: a note on a port no service claims. */
export interface KnownListener {
  match: {
    command?: string | null;
    port?: number | null;
    label?: string | null;
  };
  note?: string | null;
  group?: string | null;
  hide?: boolean | null;
}

export interface LaunchdState {
  label: string;
  loaded: boolean;
  pid: number | null;
  lastExitCode: number | null;
}

export interface HealthResult {
  url: string;
  statusCode: number | null;
  latencyMs: number;
  error: string | null;
}

export interface ServiceStatus {
  def: ServiceDef;
  launchd: LaunchdState | null;
  listener: Listener | null;
  health: HealthResult | null;
  logPath: string | null;
  /** Cached favicon as a data URL, kept while the service is down. */
  favicon: string | null;
  /** Whether launchd starts it at login; null when that is not this service's choice. */
  atLogin: boolean | null;
  /**
   * A portless service running outside Atelier: the pid whose command line
   * and working directory match `cmd`/`cwd`. Stop signals that process.
   */
  externalPid: number | null;
  /** Installed and latest package versions when `def.version` is set. */
  version: ServiceVersionInfo | null;
}

export interface ServicesSnapshot {
  configPath: string;
  configError: string | null;
  services: ServiceStatus[];
  unregistered: Listener[];
  known: KnownListener[];
}

export const servicesClient = {
  list: () => invoke<ServicesSnapshot>("list_services"),
  start: (id: string) => invoke<void>("start_service", { id }),
  stop: (id: string) => invoke<void>("stop_service", { id }),
  setAtLogin: (id: string, enabled: boolean) =>
    invoke<void>("set_service_at_login", { id, enabled }),
  restart: (id: string) => invoke<void>("restart_service", { id }),
  refreshVersions: () => invoke<void>("refresh_service_versions"),
  readLog: (id: string, lines?: number) =>
    invoke<string>("read_service_log", { id, lines }),
  openConfig: () => invoke<void>("open_services_config"),
  getOrder: () => invoke<ServicesOrder>("get_services_order"),
  saveOrder: (order: ServicesOrder) =>
    invoke<void>("save_services_order", { order }),
};
