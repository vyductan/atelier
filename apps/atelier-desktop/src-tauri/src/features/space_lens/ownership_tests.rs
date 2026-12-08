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
        ("group.W5364U7YZB.io.tailscale.shared", true, Some("io.tailscale.shared")),
        ("243LU875E5.groups.com.apple.podcasts", true, None),
        ("74J34U3R6X.com.apple.iWork", true, None),
        ("group.is.workflow.shortcuts", true, None),
        ("group.is.workflow.my.app", true, None),
        ("org.swift.swiftpm", true, None),
        ("org.sparkle-project.Sparkle.Autoupdate.plist", false, None),
        ("com.crashlytics.data", true, None),
        ("io.sentry", true, None),
        ("org.webkit.Playwright", true, None),
        ("com.google.chrome.for.testing.plist", false, None),
        ("com.github.Electron.plist", false, None),
        ("com.qtproject.plist", false, None),
        ("org.chromium.Chromium.plist", false, None),
        ("com.onevcat.Kingfisher.ImageCache.default", true, None),
        ("com.plausiblelabs.crashreporter.data", true, None),
        ("com.firebase.FIRInstallations.plist", false, None),
        ("UBF8T346G9.OneDriveSyncClientSuite", true, None),
        ("EQHXZ8M8AV.group.com.google.drivefs", true, Some("com.google.drivefs")),
        ("com.google.gmp.measurement.monitor.plist", false, None),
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

#[test]
fn cli_binary_candidates_extracts_tool_names() {
    assert_eq!(cli_binary_candidates("com.vercel.cli"), vec!["vercel", "vercel-cli"]);
    assert_eq!(cli_binary_candidates("com.supabase.cli"), vec!["supabase", "supabase-cli"]);
    assert_eq!(
        cli_binary_candidates("com.cloudflare.wrangler.cli"),
        vec!["wrangler", "wrangler-cli"]
    );
    assert_eq!(
        cli_binary_candidates("com.github.vercel.cli"),
        vec!["vercel", "vercel-cli"]
    );
    assert!(cli_binary_candidates("com.github.cli").is_empty());
    assert_eq!(
        cli_binary_candidates("com.foo.mytool-cli"),
        vec!["mytool-cli", "mytool"]
    );
    assert!(cli_binary_candidates("com.setapp.DesktopClient").is_empty());
    assert!(cli_binary_candidates("com.rileytestut.AltServer").is_empty());
    assert!(cli_binary_candidates("com.vercel.desktop").is_empty());
}

#[test]
fn active_vendor_shared_components_require_installed_vendor_or_app() {
    let mut installed_bundles: HashSet<String> = [
        "com.google.Chrome",
        "com.microsoft.teams2",
        "com.adguard.mac.adguard",
    ]
    .into_iter()
    .map(str::to_string)
    .collect();
    let installed_vendors: HashSet<String> = installed_bundles
        .iter()
        .map(|b| vendor_key(b))
        .collect();

    for active in [
        "com.google.GoogleUpdater",
        "com.google.GoogleUpdater.wake.system",
        "com.google.keystone.agent",
        "com.google.Keystone.Agent",
        "com.google.common",
        "com.microsoft.autoupdate.fba",
        "com.microsoft.autoupdate.helper",
        "com.microsoft.autoupdate2",
        "com.microsoft.update.agent",
        "com.microsoft.shared",
        "com.microsoft.oneauth",
        "com.microsoft.entrabroker",
        "com.adguard.mac",
    ] {
        assert!(
            is_active_vendor_shared_component(active, &installed_vendors, &installed_bundles),
            "expected active for {active}"
        );
    }

    for inactive in [
        "com.google.gemini",
        "com.microsoft.office.licensingV3.helper",
        "com.microsoft.teams",
        "com.openai.sky.CUAService",
    ] {
        assert!(
            !is_active_vendor_shared_component(inactive, &installed_vendors, &installed_bundles),
            "expected inactive for {inactive}"
        );
    }

    installed_bundles.insert("com.google.GeminiMacOS".to_string());
    assert!(is_active_vendor_shared_component(
        "com.google.gemini",
        &installed_vendors,
        &installed_bundles
    ));

    let empty: HashSet<String> = HashSet::new();
    for item in [
        "com.google.GoogleUpdater",
        "com.google.keystone.agent",
        "com.google.common",
        "com.google.gemini",
        "com.microsoft.autoupdate.helper",
        "com.microsoft.oneauth",
        "com.adguard.mac",
    ] {
        assert!(
            !is_active_vendor_shared_component(item, &empty, &empty),
            "expected false when nothing installed for {item}"
        );
    }
}
