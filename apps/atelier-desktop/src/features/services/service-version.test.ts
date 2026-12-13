import { describe, expect, it } from "vitest";

import type {
  ServiceStatus,
  ServiceVersionInfo,
} from "../../lib/services-client";
import { countServiceUpdates, describeServiceVersion } from "./service-version";

function makeVersion(
  overrides: Partial<ServiceVersionInfo> = {},
): ServiceVersionInfo {
  return {
    current: "0.1.205",
    latest: "0.1.205",
    updateAvailable: false,
    package: "npm:openmausbot",
    releaseUrl: "https://www.npmjs.com/package/openmausbot",
    checkedAtMs: 1_700_000_000_000,
    ...overrides,
  };
}

function makeService(version: ServiceVersionInfo | null): ServiceStatus {
  return {
    def: {
      id: "svc",
      kind: "process",
      name: null,
      group: null,
      cwd: null,
      cmd: "run",
      stop_cmd: null,
      port: null,
      health: null,
      url: null,
      label: null,
      log: null,
      icon: null,
      version: null,
      env: {},
      keep_alive: false,
    },
    launchd: null,
    listener: null,
    health: null,
    logPath: null,
    favicon: null,
    atLogin: null,
    externalPid: null,
    version,
  };
}

describe("describeServiceVersion", () => {
  it("returns null when version is absent or empty", () => {
    expect(describeServiceVersion(null)).toBeNull();
    expect(
      describeServiceVersion(
        makeVersion({
          current: null,
          latest: null,
          updateAvailable: false,
        }),
      ),
    ).toBeNull();
  });

  it("renders a muted badge when up to date", () => {
    const badge = describeServiceVersion(makeVersion());
    expect(badge).toEqual({
      text: "v0.1.205",
      tone: "muted",
      releaseUrl: "https://www.npmjs.com/package/openmausbot",
      title:
        "npm:openmausbot · Installed v0.1.205 · Up to date · Click to open release page",
    });
  });

  it("renders an update badge with releaseUrl when a newer release exists", () => {
    const badge = describeServiceVersion(
      makeVersion({
        current: "0.1.199",
        latest: "0.1.205",
        updateAvailable: true,
      }),
    );
    expect(badge).toEqual({
      text: "v0.1.199 → v0.1.205",
      tone: "update",
      releaseUrl: "https://www.npmjs.com/package/openmausbot",
      title:
        "npm:openmausbot · Installed v0.1.199 · Latest v0.1.205 · Click to open release page",
    });
  });

  it("renders an update badge without releaseUrl when releaseUrl is missing", () => {
    const badge = describeServiceVersion(
      makeVersion({
        current: "1.50.11",
        latest: "1.56.3",
        updateAvailable: true,
        package: "github:stripe/stripe-cli",
        releaseUrl: null,
      }),
    );
    expect(badge).toEqual({
      text: "v1.50.11 → v1.56.3",
      tone: "update",
      releaseUrl: null,
      title: "github:stripe/stripe-cli · Installed v1.50.11 · Latest v1.56.3",
    });
  });

  it("rejects non-https release URLs", () => {
    for (const url of ["javascript:alert(1)", "http://example.com"]) {
      const badge = describeServiceVersion(
        makeVersion({
          current: "0.1.199",
          latest: "0.1.205",
          updateAvailable: true,
          releaseUrl: url,
        }),
      );
      expect(badge?.releaseUrl).toBeNull();
    }
  });

  it("renders local-only badge when remote lookup is unavailable", () => {
    const badge = describeServiceVersion(
      makeVersion({
        current: "2.117.0",
        latest: null,
        package: null,
        releaseUrl: null,
      }),
    );
    expect(badge).toEqual({
      text: "v2.117.0",
      tone: "muted",
      releaseUrl: null,
      title: "Installed v2.117.0 · Local version only",
    });
  });

  it("renders latest-only badge when local binary is missing", () => {
    const badge = describeServiceVersion(
      makeVersion({
        current: null,
        latest: "3.6.0",
        updateAvailable: false,
        package: "npm:supabase",
        releaseUrl: "https://www.npmjs.com/package/supabase",
      }),
    );
    expect(badge).toEqual({
      text: "latest v3.6.0",
      tone: "muted",
      releaseUrl: "https://www.npmjs.com/package/supabase",
      title:
        "npm:supabase · Latest v3.6.0 (local version not detected) · Click to open release page",
    });
  });
});

describe("countServiceUpdates", () => {
  it("counts only services with updateAvailable set to true", () => {
    expect(
      countServiceUpdates([
        makeService(null),
        makeService(makeVersion({ updateAvailable: false })),
        makeService(
          makeVersion({
            current: "0.1.199",
            latest: "0.1.205",
            updateAvailable: true,
          }),
        ),
        makeService(
          makeVersion({
            current: "1.50.11",
            latest: "1.56.3",
            updateAvailable: true,
          }),
        ),
      ]),
    ).toBe(2);
  });
});
