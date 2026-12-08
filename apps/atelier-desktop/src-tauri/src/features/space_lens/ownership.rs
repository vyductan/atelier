use std::collections::HashSet;

use plist::Value;

pub(crate) struct InstalledAppSummary {
    pub name: String,
    pub path: String,
    pub bundle_id: String,
    pub vendor: String,
    pub embedded_ids: Vec<String>,
}

/// Keep HOSTING namespaces aligned with `vendorKey()` in
/// `src/features/space-lens/app-uninstaller/uninstaller-list.ts`.
pub(crate) fn vendor_key(bundle_id: &str) -> String {
    const HOSTING: [&str; 5] = ["github", "gitlab", "bitbucket", "sourceforge", "codeberg"];
    let lower = bundle_id.to_ascii_lowercase();
    let parts: Vec<&str> = lower.split('.').collect();
    let depth = if parts.get(1).is_some_and(|p| HOSTING.contains(p)) {
        3
    } else {
        2
    };
    if parts.len() > depth {
        parts[..depth].join(".")
    } else {
        parts.join(".")
    }
}

pub(crate) fn matches_bundle_prefix(candidate: &str, bundle_id: &str) -> bool {
    if bundle_id.is_empty() {
        return false;
    }
    let c = candidate.to_ascii_lowercase();
    let b = bundle_id.to_ascii_lowercase();
    c == b || c.starts_with(&format!("{b}."))
}

pub(crate) fn app_name_tokens(app_name: &str, bundle_id: &str, vendor: &str) -> Vec<String> {
    const STOP_WORDS: [&str; 13] = [
        "app", "desktop", "macos", "client", "helper", "agent", "daemon", "studio", "creator",
        "pro", "lite", "free", "beta",
    ];
    let vendor_parts: Vec<&str> = vendor.split('.').collect();
    let mut tokens = Vec::new();
    let mut push_token = |raw: &str| {
        let t = raw.to_ascii_lowercase();
        if t.len() < 4 || STOP_WORDS.contains(&t.as_str()) || vendor_parts.contains(&t.as_str()) {
            return;
        }
        if !tokens.iter().any(|existing| existing == &t) {
            tokens.push(t);
        }
    };

    for part in app_name.split(|c: char| !c.is_ascii_alphanumeric()) {
        push_token(part);
    }

    let bid_lower = bundle_id.to_ascii_lowercase();
    let prefix = format!("{vendor}.");
    let suffix = bid_lower.strip_prefix(&prefix).unwrap_or("");
    for part in suffix.split(['.', '-', '_']) {
        push_token(part);
        let trimmed = part.trim_end_matches(|c: char| c.is_ascii_digit());
        if trimmed != part {
            push_token(trimmed);
        }
    }

    tokens
}

pub(crate) fn system_component_owner<'a>(
    candidate_bundle_id: &str,
    installed: &'a [InstalledAppSummary],
) -> Option<&'a InstalledAppSummary> {
    // 1. Direct or embedded bundle-id prefix match (longest prefix wins).
    let mut best: Option<(&InstalledAppSummary, usize)> = None;
    for app in installed {
        for id in std::iter::once(app.bundle_id.as_str())
            .chain(app.embedded_ids.iter().map(String::as_str))
        {
            if matches_bundle_prefix(candidate_bundle_id, id)
                && best.is_none_or(|(_, len)| id.len() > len)
            {
                best = Some((app, id.len()));
            }
        }
    }
    if let Some((app, _)) = best {
        return Some(app);
    }

    // 2. Same-vendor lookup for system helpers/drivers scoped to vendor namespace.
    let vendor = vendor_key(candidate_bundle_id);
    let same_vendor: Vec<&InstalledAppSummary> =
        installed.iter().filter(|a| a.vendor == vendor).collect();
    match same_vendor.len() {
        0 => None,
        1 => Some(same_vendor[0]),
        _ => {
            let cand_lower = candidate_bundle_id.to_ascii_lowercase();
            let suffix = cand_lower
                .strip_prefix(&format!("{vendor}."))
                .unwrap_or(&cand_lower);
            let matching: Vec<&InstalledAppSummary> = same_vendor
                .into_iter()
                .filter(|app| {
                    app_name_tokens(&app.name, &app.bundle_id, &app.vendor)
                        .iter()
                        .any(|tok| suffix.contains(tok))
                })
                .collect();
            if matching.len() == 1 {
                Some(matching[0])
            } else {
                None
            }
        }
    }
}

pub(crate) fn plist_associated_bundle_ids(dict: &plist::Dictionary) -> Vec<String> {
    match dict.get("AssociatedBundleIdentifiers") {
        Some(Value::String(s)) => vec![s.clone()],
        Some(Value::Array(arr)) => arr
            .iter()
            .filter_map(|v| v.as_string().map(str::to_string))
            .collect(),
        _ => Vec::new(),
    }
}

pub(crate) fn plist_program_path(dict: &plist::Dictionary) -> Option<String> {
    if let Some(p) = dict.get("Program").and_then(|v| v.as_string()) {
        return Some(p.to_string());
    }
    dict.get("ProgramArguments")
        .and_then(|v| v.as_array())
        .and_then(|arr| arr.first())
        .and_then(|v| v.as_string())
        .map(str::to_string)
}

pub(crate) fn app_bundle_prefix(program: &str) -> Option<&str> {
    program.find(".app/").map(|idx| &program[..idx + 4])
}

pub(crate) fn is_system_tool_program(program: &str) -> bool {
    const PREFIXES: [&str; 6] = [
        "/bin/",
        "/sbin/",
        "/usr/bin/",
        "/usr/sbin/",
        "/opt/homebrew/",
        "/usr/local/",
    ];
    PREFIXES.iter().any(|p| program.starts_with(p))
}

pub(crate) fn launch_plist_leftover_bundle_id(
    file_name: &str,
    dict: Option<&plist::Dictionary>,
    installed_bundles: &HashSet<String>,
    installed_app_paths: &HashSet<String>,
) -> Option<String> {
    let bundle_id = leftover_bundle_id(file_name, false)?;
    if installed_bundles.contains(&bundle_id) {
        return None;
    }
    if let Some(d) = dict {
        let assoc = plist_associated_bundle_ids(d);
        if assoc.iter().any(|id| installed_bundles.contains(id)) {
            return None;
        }
        if let Some(prog) = plist_program_path(d) {
            if app_bundle_prefix(&prog).is_some_and(|root| installed_app_paths.contains(root)) {
                return None;
            }
            if is_system_tool_program(&prog) && assoc.is_empty() {
                return None;
            }
        }
    }
    Some(bundle_id)
}

pub(crate) fn privileged_helper_bundle_id(file_name: &str) -> Option<String> {
    if file_name.starts_with("com.apple.") {
        return None;
    }
    if looks_like_bundle_id(file_name) {
        Some(file_name.to_string())
    } else {
        None
    }
}

/// Reverse-DNS bundle id ("com.vercel.cli", "ch.protonvpn.mac", "dev.foo.app").
/// A fixed list of TLDs (com/org/net/io/co) used to hide every vendor on a
/// country or newer TLD -- ProtonVPN's `ch.` leftovers never showed up.
/// Common TLDs may have two labels; any other 2-6 letter TLD needs three, so
/// ordinary dotted folder names are not mistaken for apps.
pub(crate) fn looks_like_bundle_id(id: &str) -> bool {
    let labels: Vec<&str> = id.split('.').collect();
    if labels.len() < 2 || labels.iter().any(|l| l.is_empty()) {
        return false;
    }
    let tld = labels[0];
    if matches!(tld, "com" | "org" | "net" | "io" | "co") {
        return true;
    }
    labels.len() >= 3 && (2..=6).contains(&tld.len()) && tld.chars().all(|c| c.is_ascii_lowercase())
}

pub(crate) fn is_ignored_bundle_id(id: &str) -> bool {
    const IGNORED_PREFIXES: [&str; 15] = [
        "com.apple",
        "is.workflow",
        "org.swift.swiftpm",
        "org.sparkle-project.Sparkle",
        "com.crashlytics.data",
        "com.plausiblelabs.crashreporter",
        "io.sentry",
        "com.firebase.FIRInstallations",
        "com.onevcat.Kingfisher",
        "org.webkit.Playwright",
        "com.google.chrome.for.testing",
        "com.github.Electron",
        "com.qtproject",
        "org.chromium.Chromium",
        "com.google.gmp.measurement",
    ];
    IGNORED_PREFIXES
        .iter()
        .any(|ignored| matches_bundle_prefix(id, ignored))
}

pub(crate) fn is_active_vendor_shared_component(
    bundle_id: &str,
    installed_vendors: &HashSet<String>,
    installed_bundles: &HashSet<String>,
) -> bool {
    const VENDOR_SHARED_PREFIXES: [&str; 9] = [
        "com.google.GoogleUpdater",
        "com.google.keystone",
        "com.google.common",
        "com.microsoft.autoupdate",
        "com.microsoft.autoupdate2",
        "com.microsoft.update.agent",
        "com.microsoft.shared",
        "com.microsoft.oneauth",
        "com.microsoft.entrabroker",
    ];
    const APP_SHARED_GROUPS: [(&str, &str); 1] = [("com.google.gemini", "com.google.GeminiMacOS")];

    if installed_vendors.contains(&vendor_key(bundle_id))
        && VENDOR_SHARED_PREFIXES
            .iter()
            .any(|p| matches_bundle_prefix(bundle_id, p))
    {
        return true;
    }

    if APP_SHARED_GROUPS.iter().any(|(group_prefix, owner_bid)| {
        matches_bundle_prefix(bundle_id, group_prefix)
            && installed_bundles
                .iter()
                .any(|b| b.eq_ignore_ascii_case(owner_bid))
    }) {
        return true;
    }

    if bundle_id.split('.').count() >= 3
        && installed_bundles
            .iter()
            .any(|installed| matches_bundle_prefix(installed, bundle_id))
    {
        return true;
    }

    false
}

/// Bundle id a ~/Library entry belongs to, or None if it is not app data.
///   com.foo.plist / com.foo.savedState / com.foo.binarycookies -> com.foo
///   S8EX82NJP6.com.macpaw.CleanMyMac5 (Team ID prefix)       -> com.macpaw.CleanMyMac5
///   J6S6Q257EK.group.ch.protonvpn.mac (Team ID + App Group)  -> ch.protonvpn.mac
///   group.W5364U7YZB.io.tailscale.shared (App Group + Team)  -> io.tailscale.shared
/// Plain files without one of those suffixes are not app data.
pub(crate) fn leftover_bundle_id(name: &str, is_dir: bool) -> Option<String> {
    let mut id = name;
    let mut suffixed = false;
    for suffix in [".plist", ".savedState", ".binarycookies"] {
        if let Some(stripped) = id.strip_suffix(suffix) {
            id = stripped;
            suffixed = true;
            break;
        }
    }
    if !is_dir && !suffixed {
        return None;
    }
    // Application Scripts / Group Containers may prefix with a 10-char Team ID
    // and/or `group.` / `groups.` in either order (each at most once).
    let mut app_group = false;
    let mut stripped_team = false;
    loop {
        if !stripped_team {
            if let Some((team, rest)) = id.split_once('.') {
                if team.len() == 10
                    && team
                        .chars()
                        .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit())
                {
                    id = rest;
                    stripped_team = true;
                    continue;
                }
            }
        }
        if !app_group {
            if let Some(rest) = id
                .strip_prefix("group.")
                .or_else(|| id.strip_prefix("groups."))
            {
                id = rest;
                app_group = true;
                continue;
            }
        }
        break;
    }
    if is_ignored_bundle_id(id) {
        return None;
    }
    // "group." already says this is app data, so a short id (app.nicegram)
    // is trusted there; elsewhere the stricter shape check guards plain folders.
    let shaped = if app_group {
        id.split('.').count() >= 2 && id.split('.').all(|l| !l.is_empty())
    } else {
        looks_like_bundle_id(id)
    };
    if !shaped {
        return None;
    }
    Some(id.to_string())
}

pub(crate) fn cli_binary_candidates(bundle_id: &str) -> Vec<String> {
    const STOP_NAMES: [&str; 12] = [
        "github",
        "gitlab",
        "bitbucket",
        "sourceforge",
        "codeberg",
        "apple",
        "google",
        "microsoft",
        "app",
        "mac",
        "macos",
        "desktop",
    ];
    let parts: Vec<&str> = bundle_id.split('.').collect();
    if parts.len() < 3 {
        return Vec::new();
    }
    let last = parts[parts.len() - 1].to_ascii_lowercase();
    if last == "cli" {
        let tool = parts[parts.len() - 2].to_ascii_lowercase();
        if tool.len() >= 2 && !STOP_NAMES.contains(&tool.as_str()) {
            return vec![tool.clone(), format!("{tool}-cli")];
        }
    } else if let Some(prefix) = last.strip_suffix("-cli").or_else(|| last.strip_suffix("_cli")) {
        if prefix.len() >= 2 && !STOP_NAMES.contains(&prefix) {
            return vec![last.clone(), prefix.to_string()];
        }
    }
    Vec::new()
}

#[cfg(test)]
#[path = "ownership_tests.rs"]
mod tests;
