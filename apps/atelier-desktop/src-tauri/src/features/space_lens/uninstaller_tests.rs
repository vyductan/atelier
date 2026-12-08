use super::*;

struct TestFixture {
    tmp_root: PathBuf,
    roots: ScanRoots,
}

impl Drop for TestFixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.tmp_root);
    }
}

impl TestFixture {
    fn new(tag: &str) -> Self {
        let nanos = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp_root = std::env::temp_dir().join(format!("space_lens_{tag}_{nanos}"));
        let roots = ScanRoots::for_test(tmp_root.join("sys"), tmp_root.join("home"));
        Self { tmp_root, roots }
    }

    fn add_app(&self, rel_app: &str, bundle_id: &str, name: Option<&str>) -> PathBuf {
        let path = self.roots.system_root.join("Applications").join(rel_app);
        write_info_plist(&path, bundle_id, name);
        path
    }

    fn add_wrapped_app(
        &self,
        rel_app: &str,
        bundle_id: &str,
        display_name: &str,
        name: &str,
    ) -> PathBuf {
        let app_path = self.roots.system_root.join("Applications").join(rel_app);
        let wrapped = app_path.join("WrappedBundle");
        fs::create_dir_all(&wrapped).unwrap();
        let mut dict = plist::Dictionary::new();
        dict.insert("CFBundleIdentifier".into(), Value::String(bundle_id.into()));
        dict.insert(
            "CFBundleDisplayName".into(),
            Value::String(display_name.into()),
        );
        dict.insert("CFBundleName".into(), Value::String(name.into()));
        Value::Dictionary(dict)
            .to_file_xml(wrapped.join("Info.plist"))
            .unwrap();
        app_path
    }

    fn add_user_dir(&self, rel: &str) -> PathBuf {
        let path = self.roots.user_library(rel);
        fs::create_dir_all(&path).unwrap();
        path
    }

    fn add_system_file(&self, rel: &str, bytes: &[u8]) -> PathBuf {
        let path = self.roots.system_library(rel);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, bytes).unwrap();
        path
    }

    fn add_plist(&self, path: &Path, dict: plist::Dictionary) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        Value::Dictionary(dict).to_file_xml(path).unwrap();
    }
}

fn write_info_plist(bundle_root: &Path, bundle_id: &str, name: Option<&str>) {
    let contents = bundle_root.join("Contents");
    fs::create_dir_all(&contents).unwrap();
    let mut dict = plist::Dictionary::new();
    dict.insert("CFBundleIdentifier".into(), Value::String(bundle_id.into()));
    if let Some(n) = name {
        dict.insert("CFBundleName".into(), Value::String(n.into()));
    }
    Value::Dictionary(dict)
        .to_file_xml(contents.join("Info.plist"))
        .unwrap();
}

fn is_glued_helper_suffix(rest: &str) -> bool {
    const ROLES: [&str; 4] = ["helper", "launcher", "agent", "daemon"];
    let s = rest.strip_prefix('-').unwrap_or(rest);
    let matches_role_at_boundary = |tail: &str| {
        ROLES.iter().any(|role| {
            tail.strip_prefix(role).is_some_and(|after| {
                after
                    .chars()
                    .next()
                    .is_none_or(|c| !c.is_ascii_alphanumeric() && c != '_')
            })
        })
    };
    if matches_role_at_boundary(s) {
        return true;
    }
    for pfx in ["launch", "login"] {
        if let Some(after_pfx) = s.strip_prefix(pfx) {
            for (idx, _) in after_pfx.char_indices() {
                if !after_pfx[..idx]
                    .chars()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
                {
                    break;
                }
                if matches_role_at_boundary(&after_pfx[idx..]) {
                    return true;
                }
            }
        }
    }
    false
}

/// Mirrors `ownerOf()` in `src/features/space-lens/app-uninstaller/uninstaller-list.ts`.
fn nested_owner<'a>(
    bundle_id: &str,
    installed: &'a [InstalledAppSummary],
) -> Option<&'a InstalledAppSummary> {
    let id = bundle_id.to_ascii_lowercase();
    let mut best: Option<(&InstalledAppSummary, usize)> = None;
    for app in installed {
        let prefix = app.bundle_id.to_ascii_lowercase();
        if prefix.is_empty() || id == prefix || !id.starts_with(&prefix) {
            continue;
        }
        let rest = &id[prefix.len()..];
        let belongs = rest.starts_with('.') || rest.starts_with('~') || is_glued_helper_suffix(rest);
        if belongs && best.is_none_or(|(_, len)| prefix.len() > len) {
            best = Some((app, prefix.len()));
        }
    }
    best.map(|(app, _)| app)
}

#[test]
fn privileged_helper_and_hal_driver_detection() {
    assert_eq!(
        privileged_helper_bundle_id("com.daisydiskapp.DaisyDiskStandAlone.AdminHelper").as_deref(),
        Some("com.daisydiskapp.DaisyDiskStandAlone.AdminHelper")
    );
    assert_eq!(privileged_helper_bundle_id("com.apple.something"), None);
    assert_eq!(privileged_helper_bundle_id("random-binary"), None);

    let fx = TestFixture::new("hal_test");
    write_info_plist(&fx.tmp_root.join("ARK.driver"), "com.rogueamoeba.ARK.driver", None);
    assert_eq!(
        hal_driver_bundle_id(&fx.tmp_root.join("ARK.driver")).as_deref(),
        Some("com.rogueamoeba.ARK.driver")
    );

    write_info_plist(&fx.tmp_root.join("Parrot.driver"), "com.apple.audio.ParrotAudioPlugin", None);
    assert_eq!(hal_driver_bundle_id(&fx.tmp_root.join("Parrot.driver")), None);
}

#[test]
fn embedded_bundle_ids_reads_embedded_components_only() {
    let fx = TestFixture::new("embedded_test");
    let app_dir = fx.tmp_root.join("AltServer.app");

    let entries = [
        (
            "Contents/Library/LoginItems/LaunchAtLoginHelper.app",
            "com.rileytestut.AltServer-LaunchAtLoginHelper",
        ),
        (
            "Contents/PlugIns/Widget.appex",
            "com.rileytestut.AltServer.Widget",
        ),
        ("Contents/XPCServices/AltXPC.xpc", "com.rileytestut.AltXPC"),
        (
            "Contents/Frameworks/Sparkle.framework",
            "org.sparkle-project.Sparkle",
        ),
    ];

    for (rel_bundle, bid) in entries {
        write_info_plist(&app_dir.join(rel_bundle), bid, None);
    }

    let found = embedded_bundle_ids(&app_dir);
    assert_eq!(
        found,
        vec![
            "com.rileytestut.AltServer-LaunchAtLoginHelper",
            "com.rileytestut.AltServer.Widget",
            "com.rileytestut.AltXPC",
        ]
    );
}

#[test]
fn scan_leftovers_and_app_files_symmetry() {
    let fx = TestFixture::new("symmetry_test");

    // 1. AltServer + embedded LaunchAtLoginHelper
    let altserver = fx.add_app("AltServer.app", "com.rileytestut.AltServer", Some("AltServer"));
    write_info_plist(
        &altserver.join("Contents/Library/LoginItems/LaunchAtLoginHelper.app"),
        "com.rileytestut.AltServer-LaunchAtLoginHelper",
        None,
    );
    let alt_container = fx.add_user_dir("Containers/com.rileytestut.AltServer-LaunchAtLoginHelper");
    let alt_scripts = fx.add_user_dir("Application Scripts/com.rileytestut.AltServer-LaunchAtLoginHelper");

    // 2. TeamViewer (sole vendor app) + system helper/daemon/HAL driver
    let teamviewer = fx.add_app("TeamViewer.app", "com.teamviewer.TeamViewer", Some("TeamViewer"));
    let tv_helper = fx.add_system_file("PrivilegedHelperTools/com.teamviewer.Helper", b"helper");
    let tv_daemon = fx.roots.system_library("LaunchDaemons/com.teamviewer.Helper.plist");
    fx.add_plist(&tv_daemon, plist::Dictionary::new());
    let tv_driver = fx.roots.system_library("Audio/Plug-Ins/HAL/TVRemoteAudio.driver");
    write_info_plist(&tv_driver, "com.teamviewer.remoteaudiodriver", None);

    // 3. Microsoft Teams + OneDrive (multi-app vendor) + Teams HAL driver + Office helper + Classic Teams leftover
    let teams = fx.add_app("Microsoft Teams.app", "com.microsoft.teams2", Some("Microsoft Teams"));
    fx.add_app("OneDrive.app", "com.microsoft.OneDrive-mac", Some("OneDrive"));
    let teams_driver = fx.roots.system_library("Audio/Plug-Ins/HAL/MSTeamsAudioDevice.driver");
    write_info_plist(&teams_driver, "com.microsoft.MSTeamsAudioDevice", None);
    let office_helper = fx.add_system_file("PrivilegedHelperTools/com.microsoft.office.licensingV3.helper", b"office");
    let classic_teams = fx.add_user_dir("Application Scripts/UBF8T346G9.com.microsoft.teams");

    // 4. Atelier (sole dev.vyductan app) + personal user LaunchAgent voice-agent
    let atelier = fx.add_app("Atelier.app", "dev.vyductan.atelier", Some("Atelier"));
    let voice_agent = fx.roots.user_library("LaunchAgents/dev.vyductan.voice-agent.plist");
    let mut va_dict = plist::Dictionary::new();
    va_dict.insert("Program".into(), Value::String("/Users/test/bin/voice-agent".into()));
    fx.add_plist(&voice_agent, va_dict);

    // 5. Uninstalled leftovers: Docker helper & Rogue Amoeba HAL driver
    fx.add_system_file("PrivilegedHelperTools/com.docker.vmnetd", b"docker");
    let ark_driver = fx.roots.system_library("Audio/Plug-Ins/HAL/ARK.driver");
    write_info_plist(&ark_driver, "com.rogueamoeba.ARK.driver", None);

    let leftovers = scan_leftovers_in(&fx.roots);
    let leftover_ids: Vec<&str> = leftovers.iter().map(|g| g.bundle_id.as_str()).collect();

    // Owned items must NOT be reported as leftovers.
    for owned in [
        "com.rileytestut.AltServer-LaunchAtLoginHelper",
        "com.teamviewer.Helper",
        "com.teamviewer.remoteaudiodriver",
        "com.microsoft.MSTeamsAudioDevice",
    ] {
        assert!(!leftover_ids.contains(&owned), "unexpected leftover {owned}: {leftover_ids:?}");
    }

    // True leftovers and user LaunchAgents must remain in leftovers.
    for expected in [
        "com.microsoft.office.licensingV3.helper",
        "com.microsoft.teams",
        "dev.vyductan.voice-agent",
        "com.docker.vmnetd",
        "com.rogueamoeba.ARK.driver",
    ] {
        assert!(leftover_ids.contains(&expected), "missing leftover {expected}: {leftover_ids:?}");
    }

    // Owners must include their symmetric files in app_files_in.
    let alt_paths: Vec<String> = app_files_in(
        &fx.roots,
        "com.rileytestut.AltServer",
        "AltServer",
        Some(&altserver.to_string_lossy()),
    )
    .unwrap()
    .into_iter()
    .map(|f| f.path)
    .collect();
    assert!(alt_paths.contains(&alt_container.to_string_lossy().to_string()));
    assert!(alt_paths.contains(&alt_scripts.to_string_lossy().to_string()));

    let tv_paths: Vec<String> = app_files_in(
        &fx.roots,
        "com.teamviewer.TeamViewer",
        "TeamViewer",
        Some(&teamviewer.to_string_lossy()),
    )
    .unwrap()
    .into_iter()
    .map(|f| f.path)
    .collect();
    assert!(tv_paths.contains(&tv_helper.to_string_lossy().to_string()));
    assert!(tv_paths.contains(&tv_daemon.to_string_lossy().to_string()));
    assert!(tv_paths.contains(&tv_driver.to_string_lossy().to_string()));

    let teams_paths: Vec<String> = app_files_in(
        &fx.roots,
        "com.microsoft.teams2",
        "Microsoft Teams",
        Some(&teams.to_string_lossy()),
    )
    .unwrap()
    .into_iter()
    .map(|f| f.path)
    .collect();
    assert!(teams_paths.contains(&teams_driver.to_string_lossy().to_string()));
    assert!(!teams_paths.contains(&office_helper.to_string_lossy().to_string()));
    assert!(!teams_paths.contains(&classic_teams.to_string_lossy().to_string()));

    let atelier_paths: Vec<String> = app_files_in(
        &fx.roots,
        "dev.vyductan.atelier",
        "Atelier",
        Some(&atelier.to_string_lossy()),
    )
    .unwrap()
    .into_iter()
    .map(|f| f.path)
    .collect();
    assert!(!atelier_paths.contains(&voice_agent.to_string_lossy().to_string()));
}

#[test]
fn scan_leftovers_skips_installed_cli_and_keeps_uninstalled_cli() {
    use std::os::unix::fs::{symlink, PermissionsExt};

    let fx = TestFixture::new("cli_test");

    // 1. Installed executable CLI (`vercel`) -> skipped from leftovers
    let pnpm_bin = fx.roots.home_dir.join("Library/pnpm/bin");
    fs::create_dir_all(&pnpm_bin).unwrap();
    let vercel_bin = pnpm_bin.join("vercel");
    fs::write(&vercel_bin, b"#!/bin/sh\n").unwrap();
    fs::set_permissions(&vercel_bin, fs::Permissions::from_mode(0o755)).unwrap();
    fx.add_user_dir("Application Support/com.vercel.cli");
    fx.add_user_dir("Caches/com.vercel.cli");

    // 2. Uninstalled CLI -> kept in leftovers
    fx.add_user_dir("Application Support/com.oldtool.cli");

    // 3. Non-executable file matching CLI name -> kept in leftovers
    let local_bin = fx.roots.home_dir.join(".local/bin");
    fs::create_dir_all(&local_bin).unwrap();
    let nonexec_bin = local_bin.join("nonexec");
    fs::write(&nonexec_bin, b"not executable").unwrap();
    fs::set_permissions(&nonexec_bin, fs::Permissions::from_mode(0o644)).unwrap();
    fx.add_user_dir("Application Support/com.nonexec.cli");

    // 4. Broken symlink -> kept in leftovers
    symlink("/nonexistent/ghost", pnpm_bin.join("ghost")).unwrap();
    fx.add_user_dir("Application Support/com.ghost.cli");

    // 5. Normal uninstalled app leftover -> kept in leftovers
    fx.add_user_dir("HTTPStorages/com.setapp.DesktopClient");

    let leftovers = scan_leftovers_in(&fx.roots);
    let leftover_ids: Vec<&str> = leftovers.iter().map(|g| g.bundle_id.as_str()).collect();

    assert!(
        !leftover_ids.contains(&"com.vercel.cli"),
        "installed vercel cli should not be reported: {leftover_ids:?}"
    );
    for expected in [
        "com.oldtool.cli",
        "com.nonexec.cli",
        "com.ghost.cli",
        "com.setapp.DesktopClient",
    ] {
        assert!(
            leftover_ids.contains(&expected),
            "missing expected leftover {expected}: {leftover_ids:?}"
        );
    }
}

#[test]
fn scan_wrapped_ios_apps_and_group_containers_symmetry() {
    let fx = TestFixture::new("ios_group_test");

    // 1. Wrapped iOS app on Apple Silicon (`WrappedBundle/Info.plist`)
    fx.add_wrapped_app(
        "JBL Compact Connect.app",
        "com.harman.jbl.eoncompact",
        "JBL Compact Connect",
        "EonCompact",
    );
    fx.add_user_dir("Containers/com.harman.jbl.eoncompact");

    let summaries = scan_installed_app_summaries_in(&fx.roots);
    assert!(summaries.iter().any(|s| {
        s.bundle_id == "com.harman.jbl.eoncompact" && s.name == "JBL Compact Connect"
    }));

    // 2. Installed app owning a `Group Containers` folder
    let nicegram = fx.add_app("Nicegram.app", "app.nicegram", Some("Nicegram"));
    let nicegram_group = fx.add_user_dir("Group Containers/group.app.nicegram");

    // 3. Uninstalled Tailscale split across Application Scripts and Group Containers
    fx.add_user_dir("Application Scripts/group.W5364U7YZB.io.tailscale.shared");
    fx.add_user_dir("Group Containers/group.W5364U7YZB.io.tailscale.shared");

    // 4. Ignored Apple / SDK entries must not appear in leftovers
    fx.add_user_dir("Group Containers/243LU875E5.groups.com.apple.podcasts");
    fx.add_user_dir("Group Containers/group.is.workflow.shortcuts");
    fx.add_user_dir("Caches/org.swift.swiftpm");

    let leftovers = scan_leftovers_in(&fx.roots);
    let leftover_ids: Vec<&str> = leftovers.iter().map(|g| g.bundle_id.as_str()).collect();

    for absent in [
        "com.harman.jbl.eoncompact",
        "app.nicegram",
        "groups.com.apple.podcasts",
        "is.workflow.shortcuts",
        "org.swift.swiftpm",
    ] {
        assert!(
            !leftover_ids.contains(&absent),
            "unexpected leftover {absent}: {leftover_ids:?}"
        );
    }

    let ts_group_entry = leftovers
        .iter()
        .find(|g| g.bundle_id == "io.tailscale.shared")
        .expect("expected io.tailscale.shared leftover group");
    assert_eq!(ts_group_entry.files.len(), 2);

    let nicegram_paths: Vec<String> = app_files_in(
        &fx.roots,
        "app.nicegram",
        "Nicegram",
        Some(&nicegram.to_string_lossy()),
    )
    .unwrap()
    .into_iter()
    .map(|f| f.path)
    .collect();
    assert!(nicegram_paths.contains(&nicegram_group.to_string_lossy().to_string()));
}

#[test]
fn scan_leftovers_hides_shared_vendor_infra_only_while_vendor_installed() {
    let fx = TestFixture::new("shared_vendor_test");

    fx.add_app("Google Chrome.app", "com.google.Chrome", Some("Chrome"));
    fx.add_app("Gemini.app", "com.google.GeminiMacOS", Some("Gemini"));
    fx.add_app("Microsoft Teams.app", "com.microsoft.teams2", Some("Microsoft Teams"));
    fx.add_app("OneDrive.app", "com.microsoft.OneDrive-mac", Some("OneDrive"));
    fx.add_app("Adguard.app", "com.adguard.mac.adguard", Some("AdGuard"));

    fx.add_user_dir("Caches/com.google.GoogleUpdater");
    fx.add_plist(
        &fx.roots.user_library("LaunchAgents/com.google.GoogleUpdater.wake.plist"),
        plist::Dictionary::new(),
    );
    fx.add_plist(
        &fx.roots.system_library("LaunchDaemons/com.google.GoogleUpdater.wake.system.plist"),
        plist::Dictionary::new(),
    );
    fx.add_plist(
        &fx.roots.user_library("LaunchAgents/com.google.keystone.agent.plist"),
        plist::Dictionary::new(),
    );
    fx.add_user_dir("Group Containers/group.com.google.gemini");

    fx.add_system_file("PrivilegedHelperTools/com.microsoft.autoupdate.helper", b"helper");
    fx.add_plist(
        &fx.roots.system_library("LaunchDaemons/com.microsoft.autoupdate.helper.plist"),
        plist::Dictionary::new(),
    );
    fx.add_plist(
        &fx.roots.system_library("LaunchAgents/com.microsoft.update.agent.plist"),
        plist::Dictionary::new(),
    );
    fx.add_user_dir("Group Containers/UBF8T346G9.com.microsoft.oneauth");
    fx.add_user_dir("Group Containers/TC3Q7MAJXF.com.adguard.mac");

    fx.add_system_file("PrivilegedHelperTools/com.microsoft.office.licensingV3.helper", b"office");
    fx.add_user_dir("Group Containers/UBF8T346G9.com.microsoft.teams");

    // Case 1: vendors/apps installed -> shared infra hidden, real leftovers kept
    let leftovers = scan_leftovers_in(&fx.roots);
    let ids: Vec<&str> = leftovers.iter().map(|g| g.bundle_id.as_str()).collect();
    for hidden in [
        "com.google.GoogleUpdater",
        "com.google.GoogleUpdater.wake",
        "com.google.GoogleUpdater.wake.system",
        "com.google.keystone.agent",
        "com.google.gemini",
        "com.microsoft.autoupdate.helper",
        "com.microsoft.update.agent",
        "com.microsoft.oneauth",
        "com.adguard.mac",
    ] {
        assert!(!ids.contains(&hidden), "unexpected leftover {hidden}: {ids:?}");
    }
    assert!(ids.contains(&"com.microsoft.office.licensingV3.helper"));
    assert!(ids.contains(&"com.microsoft.teams"));

    // Case 2: uninstall all apps -> shared infra resurfaces as leftovers
    fs::remove_dir_all(fx.roots.system_root.join("Applications")).unwrap();
    let after = scan_leftovers_in(&fx.roots);
    let after_ids: Vec<&str> = after.iter().map(|g| g.bundle_id.as_str()).collect();
    for resurfaced in [
        "com.google.GoogleUpdater",
        "com.microsoft.autoupdate.helper",
        "com.microsoft.oneauth",
        "com.google.gemini",
        "com.adguard.mac",
    ] {
        assert!(
            after_ids.contains(&resurfaced),
            "expected {resurfaced} after uninstalling apps: {after_ids:?}"
        );
    }
}

#[test]
#[ignore]
fn inspect_live_leftovers() {
    let roots = ScanRoots::live();
    let fda = super::super::permissions::probe();
    if fda != super::super::permissions::Access::Granted {
        println!(
            "[WARN] Terminal lacks Full Disk Access ({fda:?}): Containers / Group Containers sizes may read as 0 B"
        );
    }
    if std::env::var("DUMP_VENDORS").is_ok() {
        use std::collections::BTreeMap;
        let mut by_vendor: BTreeMap<String, Vec<InstalledAppSummary>> = BTreeMap::new();
        for app in scan_installed_app_summaries_in(&roots) {
            by_vendor.entry(app.vendor.clone()).or_default().push(app);
        }
        println!("=== INSTALLED APPS BY VENDOR ({} vendors) ===", by_vendor.len());
        for (vendor, apps) in by_vendor {
            println!("vendor={vendor} ({} apps)", apps.len());
            for app in apps {
                println!("  - {} ({}) @ {}", app.name, app.bundle_id, app.path);
                for sub in app.embedded_ids {
                    println!("      [embedded] {sub}");
                }
            }
        }
        return;
    }

    let installed = scan_installed_app_summaries_in(&roots);
    let mut leftovers = scan_leftovers_in(&roots);
    if std::env::var("STANDALONE_ONLY").is_ok() {
        leftovers.retain(|g| nested_owner(&g.bundle_id, &installed).is_none());
    }

    if let Ok(filter) = std::env::var("LEFTOVER_FILTER") {
        let tokens: Vec<String> = filter
            .split(',')
            .map(|t| t.trim().to_ascii_lowercase())
            .filter(|t| !t.is_empty())
            .collect();
        println!("=== FILTERED LEFTOVERS ({filter}) ===");
        for g in leftovers.iter().filter(|g| {
            tokens.is_empty()
                || tokens.iter().any(|q| {
                    g.bundle_id.to_ascii_lowercase().contains(q)
                        || g.files
                            .iter()
                            .any(|f| f.path.to_ascii_lowercase().contains(q))
                })
        }) {
            println!("Bundle: {} (total {} bytes)", g.bundle_id, g.size);
            for f in &g.files {
                println!("  - [{}] {} ({} bytes)", f.kind, f.path, f.size);
            }
        }
    } else {
        println!("=== SYSTEM / LAUNCH LEFTOVERS ===");
        let target_kinds = [
            "Launch Agent",
            "System Launch Agent",
            "Launch Daemon",
            "Privileged Helper",
            "Audio Driver",
        ];
        for g in &leftovers {
            let matching: Vec<_> = g
                .files
                .iter()
                .filter(|f| target_kinds.contains(&f.kind.as_str()))
                .collect();
            if !matching.is_empty() {
                println!("Bundle: {}", g.bundle_id);
                for f in matching {
                    println!("  - [{}] {} ({} bytes)", f.kind, f.path, f.size);
                }
            }
        }
    }

    if let Ok(app_path) = std::env::var("APP_FILES_PATH") {
        let p = Path::new(&app_path);
        if p.exists() {
            let (bundle_id, app_name) = if let Some((dict, is_wrapped)) = read_app_bundle_info(p) {
                let bid = dict
                    .get("CFBundleIdentifier")
                    .and_then(|v| v.as_string())
                    .unwrap_or("")
                    .to_string();
                let name = app_display_name(&dict, p, is_wrapped);
                (bid, name)
            } else {
                let name = p
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("")
                    .to_string();
                (String::new(), name)
            };
            println!("=== APP FILES ({app_name} / {bundle_id}) ===");
            let files = app_files(&bundle_id, &app_name, Some(&app_path)).unwrap();
            for f in &files {
                println!("  - [{}] {} ({} bytes)", f.kind, f.path, f.size);
            }
        } else {
            println!("=== APP FILES: {app_path} does not exist ===");
        }
    }
}
