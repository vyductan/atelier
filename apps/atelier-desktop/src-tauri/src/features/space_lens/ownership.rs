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
    for part in suffix.split(|c: char| matches!(c, '.' | '-' | '_')) {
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

/// Bundle id a ~/Library entry belongs to, or None if it is not app data.
///   com.foo.plist / com.foo.savedState / com.foo.binarycookies -> com.foo
///   S8EX82NJP6.com.macpaw.CleanMyMac5 (Team ID prefix)       -> com.macpaw.CleanMyMac5
///   J6S6Q257EK.group.ch.protonvpn.mac (Team ID + App Group)  -> ch.protonvpn.mac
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
    // Application Scripts / Group Containers prefix ids with the 10-char Team ID.
    if let Some((team, rest)) = id.split_once('.') {
        if team.len() == 10 && team.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit()) {
            id = rest;
        }
    }
    // App Group ids are "group.<bundle id>": the bundle id after the prefix is
    // the app it belongs to. Left in, "group" read as a TLD and lumped 114
    // unrelated groups into one "group.com" vendor.
    let mut app_group = false;
    if let Some(rest) = id.strip_prefix("group.") {
        id = rest;
        app_group = true;
    }
    if id.starts_with("com.apple.") {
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn leftover_names() {
        let cases = [
            ("com.macpaw.CleanMyMac5", true, Some("com.macpaw.CleanMyMac5")),
            ("com.macpaw.CleanMyMac5.binarycookies", false, Some("com.macpaw.CleanMyMac5")),
            ("S8EX82NJP6.com.macpaw.CleanMyMac4", true, Some("com.macpaw.CleanMyMac4")),
            ("ch.protonvpn.mac.plist", false, Some("ch.protonvpn.mac")),
            ("J6S6Q257EK.group.ch.protonvpn.mac", true, Some("ch.protonvpn.mac")),
            ("group.app.nicegram", true, Some("app.nicegram")),
            ("group.com.apple.notes", true, None),
            ("com.firecore.infuse~iosmac.savedState", false, Some("com.firecore.infuse~iosmac")),
            ("com.apple.Safari", true, None),
            ("067D2083-4D92-4B6D-BCF4-32DA79A37F2F", true, None),
            ("MiniLauncher", true, None),
            ("com.foo.bar.json", false, None),
        ];
        for (name, dir, want) in cases {
            assert_eq!(leftover_bundle_id(name, dir).as_deref(), want, "{name}");
        }
    }

    #[test]
    fn bundle_id_shapes() {
        for ok in [
            "com.vercel.cli",
            "ch.protonvpn.mac",
            "net.xmind.vana.app.preview",
            "dev.zed.Zed",
            "de.appsolute.MAMP",
        ] {
            assert!(looks_like_bundle_id(ok), "{ok}");
        }
        for no in ["Code", "node_modules", "v1.2", "Foo.Bar.baz", "ch.mac", "a..b.c", "toolong.x.y"] {
            assert!(!looks_like_bundle_id(no), "{no}");
        }
    }

    #[test]
    fn bundle_prefix_and_app_root_matching() {
        assert!(matches_bundle_prefix("com.foo.app", "com.foo.app"));
        assert!(matches_bundle_prefix("COM.FOO.APP.agent", "com.foo.app"));
        assert!(!matches_bundle_prefix("com.foo.appbar", "com.foo.app"));
        assert!(!matches_bundle_prefix("com.foo.app", ""));

        assert_eq!(
            app_bundle_prefix("/Applications/Kiri.app/Contents/MacOS/kiri"),
            Some("/Applications/Kiri.app")
        );
        assert_eq!(
            app_bundle_prefix("/Library/Audio/Plug-Ins/HAL/ARK.driver/Contents/Resources/Audio Routing Kit (ARK).app/Contents/MacOS/arkaudiod"),
            Some("/Library/Audio/Plug-Ins/HAL/ARK.driver/Contents/Resources/Audio Routing Kit (ARK).app")
        );
        assert_eq!(app_bundle_prefix("/usr/bin/python3"), None);
    }

    #[test]
    fn launch_plist_leftover_filtering() {
        let installed_bundles: HashSet<String> = ["dev.kiri.app", "com.docker.docker"]
            .into_iter()
            .map(str::to_string)
            .collect();
        let installed_apps: HashSet<String> = ["/Applications/Kiri.app", "/Applications/Docker.app"]
            .into_iter()
            .map(str::to_string)
            .collect();

        // 1. Installed AssociatedBundleIdentifiers -> skipped
        let mut dict_assoc = plist::Dictionary::new();
        dict_assoc.insert(
            "AssociatedBundleIdentifiers".into(),
            Value::Array(vec![Value::String("dev.kiri.app".into())]),
        );
        dict_assoc.insert(
            "ProgramArguments".into(),
            Value::Array(vec![Value::String("/opt/homebrew/bin/kiri".into())]),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "dev.kiri.daemon.plist",
                Some(&dict_assoc),
                &installed_bundles,
                &installed_apps,
            ),
            None
        );

        // 2. Installed .app Program -> skipped
        let mut dict_prog = plist::Dictionary::new();
        dict_prog.insert(
            "Program".into(),
            Value::String("/Applications/Docker.app/Contents/MacOS/Docker".into()),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "com.docker.helper.plist",
                Some(&dict_prog),
                &installed_bundles,
                &installed_apps,
            ),
            None
        );

        // 3. System shell/python script without AssociatedBundleIdentifiers -> skipped
        let mut dict_script = plist::Dictionary::new();
        dict_script.insert(
            "ProgramArguments".into(),
            Value::Array(vec![
                Value::String("/usr/bin/python3".into()),
                Value::String("/Users/test/bin/gate.py".into()),
            ]),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "com.vyductan.vdt-gate.plist",
                Some(&dict_script),
                &installed_bundles,
                &installed_apps,
            ),
            None
        );

        // 4. Rogue Amoeba arkaudiod (not in /Applications) -> caught
        let mut dict_ark = plist::Dictionary::new();
        dict_ark.insert(
            "AssociatedBundleIdentifiers".into(),
            Value::String("com.rogueamoeba.arkaudiod".into()),
        );
        dict_ark.insert(
            "Program".into(),
            Value::String("/Library/Audio/Plug-Ins/HAL/ARK.driver/Contents/Resources/Audio Routing Kit (ARK).app/Contents/MacOS/arkaudiod".into()),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "com.rogueamoeba.arkaudiod.plist",
                Some(&dict_ark),
                &installed_bundles,
                &installed_apps,
            )
            .as_deref(),
            Some("com.rogueamoeba.arkaudiod")
        );

        // 5. PrivilegedHelper daemon -> caught
        let mut dict_helper = plist::Dictionary::new();
        dict_helper.insert(
            "Program".into(),
            Value::String("/Library/PrivilegedHelperTools/com.oldapp.Helper".into()),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "com.oldapp.Helper.plist",
                Some(&dict_helper),
                &installed_bundles,
                &installed_apps,
            )
            .as_deref(),
            Some("com.oldapp.Helper")
        );

        // 6. Deleted .app launch agent -> caught
        let mut dict_deleted = plist::Dictionary::new();
        dict_deleted.insert(
            "Program".into(),
            Value::String("/Applications/Deleted.app/Contents/MacOS/Helper".into()),
        );
        assert_eq!(
            launch_plist_leftover_bundle_id(
                "com.deleted.agent.plist",
                Some(&dict_deleted),
                &installed_bundles,
                &installed_apps,
            )
            .as_deref(),
            Some("com.deleted.agent")
        );
    }

    #[test]
    fn vendor_key_matches_standard_and_hosting_namespaces() {
        assert_eq!(vendor_key("com.teamviewer.Helper"), "com.teamviewer");
        assert_eq!(vendor_key("com.github.wez.wezterm"), "com.github.wez");
        assert_eq!(vendor_key("dev.vyductan.atelier"), "dev.vyductan");
    }

    #[test]
    fn system_component_owner_handles_sole_vendor_and_multi_vendor_tokens() {
        let summary = |name: &str, bundle_id: &str| InstalledAppSummary {
            name: name.to_string(),
            path: format!("/Applications/{name}.app"),
            bundle_id: bundle_id.to_string(),
            vendor: vendor_key(bundle_id),
            embedded_ids: Vec::new(),
        };

        let installed = vec![
            summary("TeamViewer", "com.teamviewer.TeamViewer"),
            summary("Microsoft Teams", "com.microsoft.teams2"),
            summary("OneDrive", "com.microsoft.OneDrive-mac"),
            summary("Code", "com.microsoft.VSCode"),
        ];

        assert_eq!(
            system_component_owner("com.teamviewer.Helper", &installed)
                .map(|a| a.bundle_id.as_str()),
            Some("com.teamviewer.TeamViewer")
        );
        assert_eq!(
            system_component_owner("com.teamviewer.UninstallerHelper", &installed)
                .map(|a| a.bundle_id.as_str()),
            Some("com.teamviewer.TeamViewer")
        );
        assert_eq!(
            system_component_owner("com.teamviewer.remoteaudiodriver", &installed)
                .map(|a| a.bundle_id.as_str()),
            Some("com.teamviewer.TeamViewer")
        );

        assert_eq!(
            system_component_owner("com.microsoft.MSTeamsAudioDevice", &installed)
                .map(|a| a.bundle_id.as_str()),
            Some("com.microsoft.teams2")
        );
        assert_eq!(
            system_component_owner("com.microsoft.office.licensingV3.helper", &installed)
                .map(|a| a.bundle_id.as_str()),
            None
        );
        assert_eq!(
            system_component_owner("com.microsoft.autoupdate.helper", &installed)
                .map(|a| a.bundle_id.as_str()),
            None
        );

        assert_eq!(
            system_component_owner("com.docker.vmnetd", &installed).map(|a| a.bundle_id.as_str()),
            None
        );
        assert_eq!(
            system_component_owner("com.rogueamoeba.ARK.driver", &installed)
                .map(|a| a.bundle_id.as_str()),
            None
        );
    }
}
