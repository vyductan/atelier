import type {
  ServiceStatus,
  ServiceVersionInfo,
} from "../../lib/services-client";

export interface VersionBadge {
  text: string;
  title: string;
  tone: "muted" | "update";
  releaseUrl: string | null;
}

function safeHttpsUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  const trimmed = url.trim();
  return trimmed.startsWith("https://") ? trimmed : null;
}

/**
 * Formats installed and latest versions for display on a service row.
 * Returns null when the service has no detected current or latest version.
 */
export function describeServiceVersion(
  version: ServiceVersionInfo | null,
): VersionBadge | null {
  if (!version) return null;
  const { current, latest, updateAvailable } = version;
  if (!current && !latest) return null;

  const pkg = version.package?.trim() || null;
  const releaseUrl = safeHttpsUrl(version.releaseUrl);
  const clickHint = releaseUrl ? "Click to open release page" : null;

  if (updateAvailable && current && latest) {
    return {
      text: `v${current} → v${latest}`,
      tone: "update",
      releaseUrl,
      title: [pkg, `Installed v${current}`, `Latest v${latest}`, clickHint]
        .filter(Boolean)
        .join(" · "),
    };
  }

  if (current) {
    return {
      text: `v${current}`,
      tone: "muted",
      releaseUrl,
      title: [
        pkg,
        `Installed v${current}`,
        latest ? "Up to date" : "Local version only",
        clickHint,
      ]
        .filter(Boolean)
        .join(" · "),
    };
  }

  return {
    text: `latest v${latest}`,
    tone: "muted",
    releaseUrl,
    title: [pkg, `Latest v${latest} (local version not detected)`, clickHint]
      .filter(Boolean)
      .join(" · "),
  };
}

export function countServiceUpdates(
  services: readonly ServiceStatus[],
): number {
  return services.reduce(
    (count, service) => count + (service.version?.updateAvailable ? 1 : 0),
    0,
  );
}
