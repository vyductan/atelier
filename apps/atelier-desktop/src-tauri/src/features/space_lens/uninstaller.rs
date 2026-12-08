use std::fs;
use std::path::{Path, PathBuf};
use serde::Serialize;
use plist::Value;
use rayon::prelude::*;
use std::time::SystemTime;

use super::ownership::{
    cli_binary_candidates, is_active_vendor_shared_component, launch_plist_leftover_bundle_id,
    leftover_bundle_id, looks_like_bundle_id, matches_bundle_prefix, plist_associated_bundle_ids,
    plist_program_path, privileged_helper_bundle_id, system_component_owner, vendor_key,
    InstalledAppSummary,
};

struct ScanRoots {
    system_root: PathBuf,
    home_dir: PathBuf,
    extra_bin_dirs: Vec<PathBuf>,
}

impl ScanRoots {
    fn live() -> Self {
        let home = std::env::var("HOME").unwrap_or_else(|_| "/Users/vyductan".to_string());
        let extra_bin_dirs = std::env::var_os("PATH")
            .map(|p| std::env::split_paths(&p).collect())
            .unwrap_or_default();
        Self {
            system_root: PathBuf::from("/"),
            home_dir: PathBuf::from(home),
            extra_bin_dirs,
        }
    }

    #[cfg(test)]
    fn for_test(system_root: PathBuf, home_dir: PathBuf) -> Self {
        Self {
            system_root,
            home_dir,
            extra_bin_dirs: Vec::new(),
        }
    }

    fn applications_dirs(&self) -> [PathBuf; 2] {
        [
            self.system_root.join("Applications"),
            self.home_dir.join("Applications"),
        ]
    }

    fn user_library(&self, rel: &str) -> PathBuf {
        self.home_dir.join("Library").join(rel)
    }

    fn system_library(&self, rel: &str) -> PathBuf {
        self.system_root.join("Library").join(rel)
    }

    fn cli_bin_dirs(&self) -> Vec<PathBuf> {
        let mut seen = std::collections::HashSet::new();
        let mut dirs = Vec::new();
        let mut push_dir = |dir: PathBuf| {
            if dir.is_dir() && seen.insert(dir.clone()) {
                dirs.push(dir);
            }
        };

        for dir in &self.extra_bin_dirs {
            push_dir(dir.clone());
        }
        for rel in [
            "opt/homebrew/bin",
            "opt/homebrew/sbin",
            "usr/local/bin",
            "usr/local/sbin",
            "usr/bin",
        ] {
            push_dir(self.system_root.join(rel));
        }
        for rel in [
            "Library/pnpm/bin",
            "Library/pnpm",
            ".local/bin",
            "bin",
            ".cargo/bin",
            ".bun/bin",
            ".volta/bin",
            ".npm-global/bin",
            ".yarn/bin",
            ".asdf/shims",
            ".mise/shims",
            ".local/share/mise/shims",
            ".nodenv/shims",
            ".pyenv/shims",
            ".rbenv/shims",
            "go/bin",
            ".dotnet/tools",
        ] {
            push_dir(self.home_dir.join(rel));
        }

        if let Ok(entries) = fs::read_dir(self.home_dir.join(".nvm/versions/node")) {
            for entry in entries.flatten() {
                push_dir(entry.path().join("bin"));
            }
        }
        for rel in [
            "Library/Application Support/fnm/node-versions",
            ".local/share/fnm/node-versions",
        ] {
            if let Ok(entries) = fs::read_dir(self.home_dir.join(rel)) {
                for entry in entries.flatten() {
                    push_dir(entry.path().join("installation/bin"));
                }
            }
        }

        dirs
    }
}

fn has_installed_cli_binary(bundle_id: &str, bin_dirs: &[PathBuf]) -> bool {
    let candidates = cli_binary_candidates(bundle_id);
    if candidates.is_empty() {
        return false;
    }
    for dir in bin_dirs {
        for name in &candidates {
            let Ok(meta) = fs::metadata(dir.join(name)) else {
                continue;
            };
            if !meta.is_file() {
                continue;
            }
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                if (meta.permissions().mode() & 0o111) == 0 {
                    continue;
                }
            }
            return true;
        }
    }
    false
}

#[derive(Serialize)]
pub struct AppInfo {
    pub name: String,
    pub path: String,
    pub bundle_id: String,
    pub size: u64,
    pub kind: String,
    pub last_accessed: u64,
}

// Sync commands run on Tauri's main thread and freeze the window while they
// work (sizing every app took 1-2 s, so the tab stalled before painting).
// The commands are async and do the work on a blocking pool instead.
#[tauri::command]
pub async fn get_installed_apps() -> Result<Vec<AppInfo>, String> {
    tauri::async_runtime::spawn_blocking(installed_apps)
        .await
        .map_err(|e| e.to_string())?
}

fn installed_apps() -> Result<Vec<AppInfo>, String> {
    let mut apps = Vec::new();
    let apps_dir = Path::new("/Applications");

    if let Ok(entries) = fs::read_dir(apps_dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() && path.extension().is_some_and(|ext| ext == "app") {
                if let Some((dict, is_wrapped)) = read_app_bundle_info(&path) {
                    let bundle_id = dict
                        .get("CFBundleIdentifier")
                        .and_then(|v| v.as_string())
                        .unwrap_or("");

                    if !bundle_id.is_empty() {
                        let name = app_display_name(&dict, &path, is_wrapped);
                        let last_accessed = fs::metadata(&path)
                            .and_then(|m| m.accessed())
                            .unwrap_or_else(|_| SystemTime::now())
                            .duration_since(SystemTime::UNIX_EPOCH)
                            .unwrap_or_default()
                            .as_secs();

                        apps.push(AppInfo {
                            name,
                            path: path.to_string_lossy().to_string(),
                            bundle_id: bundle_id.to_string(),
                            size: 0,
                            kind: "Application".to_string(),
                            last_accessed,
                        });
                    }
                }
            }
        }
    }
    
    apps.sort_by(|a, b| a.name.cmp(&b.name));
    
    // Calculate sizes in parallel
    apps.par_iter_mut().for_each(|app| {
        let p = Path::new(&app.path);
        app.size = super::scanner::scan_directory(p).size;
    });

    Ok(apps)
}

#[derive(Serialize, Clone)]
pub struct LibraryFile {
    pub name: String,
    pub path: String,
    pub size: u64,
    pub kind: String,
    pub last_accessed: u64,
}

#[derive(Serialize)]
pub struct LeftoverApp {
    pub bundle_id: String,
    pub size: u64,
    pub files: Vec<LibraryFile>,
}

#[tauri::command]
pub async fn find_app_files(
    bundle_id: String,
    app_name: String,
    app_path: Option<String>,
) -> Result<Vec<LibraryFile>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        app_files(&bundle_id, &app_name, app_path.as_deref())
    })
    .await
    .map_err(|e| e.to_string())?
}

fn push_library_file(
    files: &mut Vec<LibraryFile>,
    path: &Path,
    kind_override: Option<&str>,
) {
    let p_str = path.to_string_lossy().to_string();
    if files.iter().any(|f| f.path == p_str) {
        return;
    }

    // Gone between exists() and here (or unreadable): skip, don't panic.
    let Ok(meta) = fs::metadata(path) else {
        return;
    };
    let size = super::scanner::scan_directory(path).size;
    let name = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let last_accessed = meta
        .accessed()
        .unwrap_or_else(|_| SystemTime::now())
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();

    let kind = if let Some(k) = kind_override {
        k.to_string()
    } else if meta.is_dir() {
        "Folder".to_string()
    } else {
        path.extension()
            .unwrap_or_default()
            .to_string_lossy()
            .to_uppercase()
            + " File"
    };

    files.push(LibraryFile {
        name,
        path: p_str,
        size,
        kind,
        last_accessed,
    });
}

fn app_files(
    bundle_id: &str,
    app_name: &str,
    app_path: Option<&str>,
) -> Result<Vec<LibraryFile>, String> {
    app_files_in(&ScanRoots::live(), bundle_id, app_name, app_path)
}

fn app_files_in(
    roots: &ScanRoots,
    bundle_id: &str,
    app_name: &str,
    app_path: Option<&str>,
) -> Result<Vec<LibraryFile>, String> {
    let mut files = Vec::new();

    let mut bundle_ids: Vec<String> = Vec::new();
    if !bundle_id.is_empty() {
        bundle_ids.push(bundle_id.to_string());
    }
    if let Some(ap) = app_path {
        for sub_id in embedded_bundle_ids(Path::new(ap)) {
            if !bundle_ids.contains(&sub_id) {
                bundle_ids.push(sub_id);
            }
        }
    }

    let mut paths_to_check = vec![
        roots.user_library(&format!("Application Support/{app_name}")),
        roots.user_library(&format!("Logs/{app_name}")),
    ];
    for bid in &bundle_ids {
        paths_to_check.extend([
            roots.user_library(&format!("Application Support/{bid}")),
            roots.user_library(&format!("Caches/{bid}")),
            roots.user_library(&format!("Preferences/{bid}.plist")),
            roots.user_library(&format!("Logs/{bid}")),
            roots.user_library(&format!("Containers/{bid}")),
            roots.user_library(&format!("Saved Application State/{bid}.savedState")),
            roots.user_library(&format!("WebKit/{bid}")),
            roots.user_library(&format!("HTTPStorages/{bid}")),
            roots.user_library(&format!("HTTPStorages/{bid}.binarycookies")),
            roots.user_library(&format!("Application Scripts/{bid}")),
        ]);
    }

    for path in paths_to_check {
        if path.exists() {
            push_library_file(&mut files, &path, None);
        }
    }

    for dir_path in [
        roots.user_library("Group Containers"),
        roots.user_library("Application Scripts"),
    ] {
        if let Ok(entries) = fs::read_dir(&dir_path) {
            for entry in entries.flatten() {
                let path = entry.path();
                let file_name = path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string();
                let Some(entry_bid) = leftover_bundle_id(&file_name, path.is_dir()) else {
                    continue;
                };
                if bundle_ids
                    .iter()
                    .any(|bid| entry_bid.eq_ignore_ascii_case(bid))
                {
                    push_library_file(&mut files, &path, None);
                }
            }
        }
    }

    let app_prefix = app_path.map(|ap| format!("{}/", ap.trim_end_matches('/')));
    let installed_apps = scan_installed_app_summaries_in(roots);
    let owned_by_this_app = |candidate: &str| {
        system_component_owner(candidate, &installed_apps)
            .is_some_and(|owner| owner.bundle_id.eq_ignore_ascii_case(bundle_id))
    };
    let launch_dirs = [
        (roots.user_library("LaunchAgents"), "Launch Agent", false),
        (roots.system_library("LaunchAgents"), "System Launch Agent", true),
        (roots.system_library("LaunchDaemons"), "Launch Daemon", true),
    ];

    for (dir_path, kind_label, is_system_dir) in launch_dirs {
        if let Ok(entries) = fs::read_dir(&dir_path) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.extension().and_then(|e| e.to_str()) != Some("plist") {
                    continue;
                }
                let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
                    continue;
                };
                let mut matched = bundle_ids
                    .iter()
                    .any(|bid| matches_bundle_prefix(stem, bid))
                    || stem.eq_ignore_ascii_case(app_name);
                if !matched {
                    if let Some(dict) = read_plist_dict(&path) {
                        if plist_associated_bundle_ids(&dict)
                            .iter()
                            .any(|id| bundle_ids.iter().any(|bid| matches_bundle_prefix(id, bid)))
                        {
                            matched = true;
                        } else if let (Some(ap_pfx), Some(prog)) =
                            (&app_prefix, plist_program_path(&dict))
                        {
                            if prog.starts_with(ap_pfx) {
                                matched = true;
                            }
                        }
                    }
                }
                if !matched && is_system_dir && owned_by_this_app(stem) {
                    matched = true;
                }
                if matched {
                    push_library_file(&mut files, &path, Some(kind_label));
                }
            }
        }
    }

    if let Ok(entries) = fs::read_dir(roots.system_library("PrivilegedHelperTools")) {
        for entry in entries.flatten() {
            let path = entry.path();
            let file_name = path.file_name().unwrap_or_default().to_string_lossy();
            if bundle_ids
                .iter()
                .any(|bid| matches_bundle_prefix(&file_name, bid))
                || owned_by_this_app(&file_name)
            {
                push_library_file(&mut files, &path, Some("Privileged Helper"));
            }
        }
    }

    if let Ok(entries) = fs::read_dir(roots.system_library("Audio/Plug-Ins/HAL")) {
        for entry in entries.flatten() {
            let path = entry.path();
            if let Some(driver_bid) = hal_driver_bundle_id(&path) {
                if bundle_ids
                    .iter()
                    .any(|bid| matches_bundle_prefix(&driver_bid, bid))
                    || owned_by_this_app(&driver_bid)
                {
                    push_library_file(&mut files, &path, Some("Audio Driver"));
                }
            }
        }
    }

    Ok(files)
}

#[tauri::command]
pub async fn get_leftovers() -> Result<Vec<LeftoverApp>, String> {
    tauri::async_runtime::spawn_blocking(scan_leftovers)
        .await
        .map_err(|e| e.to_string())
}

pub(crate) fn scan_leftovers() -> Vec<LeftoverApp> {
    scan_leftovers_in(&ScanRoots::live())
}

fn scan_leftovers_in(roots: &ScanRoots) -> Vec<LeftoverApp> {
    let installed_apps = scan_installed_app_summaries_in(roots);
    let installed_vendors: std::collections::HashSet<String> =
        installed_apps.iter().map(|a| a.vendor.clone()).collect();
    let mut installed_bundles = std::collections::HashSet::new();
    let mut installed_app_paths = std::collections::HashSet::new();
    for app in &installed_apps {
        installed_app_paths.insert(app.path.clone());
        installed_bundles.insert(app.bundle_id.clone());
        for sub_id in &app.embedded_ids {
            installed_bundles.insert(sub_id.clone());
        }
    }

    let paths_to_check = [
        roots.user_library("Application Support"),
        roots.user_library("Caches"),
        roots.user_library("Containers"),
        roots.user_library("Logs"),
        roots.user_library("WebKit"),
        roots.user_library("Saved Application State"),
        roots.user_library("Preferences"),
        // Network cache + cookies; Electron apps leave these behind.
        roots.user_library("HTTPStorages"),
        // Script folders of sandboxed apps and their extensions.
        roots.user_library("Application Scripts"),
        // App Group shared containers (Team ID / `group.` prefixes).
        roots.user_library("Group Containers"),
    ];

    let cli_bin_dirs = roots.cli_bin_dirs();
    let mut cli_installed_cache: std::collections::HashMap<String, bool> =
        std::collections::HashMap::new();
    let mut all_leftover_files: Vec<(String, LibraryFile)> = Vec::new();

    for dir_path in &paths_to_check {
        if let Ok(entries) = fs::read_dir(dir_path) {
            for entry in entries.flatten() {
                let path = entry.path();
                let file_name = path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string();

                let Some(bundle_id) = leftover_bundle_id(&file_name, path.is_dir()) else {
                    continue;
                };

                let is_installed_cli = *cli_installed_cache
                    .entry(bundle_id.clone())
                    .or_insert_with(|| has_installed_cli_binary(&bundle_id, &cli_bin_dirs));
                let is_shared_vendor = is_active_vendor_shared_component(
                    &bundle_id,
                    &installed_vendors,
                    &installed_bundles,
                );

                // Verification of unused bundles
                if !installed_bundles.contains(&bundle_id)
                    && !is_installed_cli
                    && !is_shared_vendor
                {
                    // Vanished or unreadable since read_dir: skip, don't panic.
                    let Ok(meta) = fs::metadata(&path) else {
                        continue;
                    };
                    let last_accessed = meta
                        .accessed()
                        .unwrap_or_else(|_| SystemTime::now())
                        .duration_since(SystemTime::UNIX_EPOCH)
                        .unwrap_or_default()
                        .as_secs();

                    let kind = if meta.is_dir() {
                        "Folder".to_string()
                    } else {
                        path.extension()
                            .unwrap_or_default()
                            .to_string_lossy()
                            .to_uppercase()
                            + " File"
                    };

                    all_leftover_files.push((
                        bundle_id,
                        LibraryFile {
                            name: file_name,
                            path: path.to_string_lossy().to_string(),
                            size: 0,
                            kind,
                            last_accessed,
                        },
                    ));
                }
            }
        }
    }

    let launch_dirs = [
        (roots.user_library("LaunchAgents"), "Launch Agent", false),
        (roots.system_library("LaunchAgents"), "System Launch Agent", true),
        (roots.system_library("LaunchDaemons"), "Launch Daemon", true),
    ];

    for (dir_path, kind_label, is_system_dir) in launch_dirs {
        if let Ok(entries) = fs::read_dir(&dir_path) {
            for entry in entries.flatten() {
                let path = entry.path();
                let file_name = path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string();
                let dict = read_plist_dict(&path);
                let Some(bundle_id) = launch_plist_leftover_bundle_id(
                    &file_name,
                    dict.as_ref(),
                    &installed_bundles,
                    &installed_app_paths,
                ) else {
                    continue;
                };
                if (is_system_dir && system_component_owner(&bundle_id, &installed_apps).is_some())
                    || is_active_vendor_shared_component(
                        &bundle_id,
                        &installed_vendors,
                        &installed_bundles,
                    )
                {
                    continue;
                }
                let Ok(meta) = fs::metadata(&path) else {
                    continue;
                };
                let last_accessed = meta
                    .accessed()
                    .unwrap_or_else(|_| SystemTime::now())
                    .duration_since(SystemTime::UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_secs();
                all_leftover_files.push((
                    bundle_id,
                    LibraryFile {
                        name: file_name,
                        path: path.to_string_lossy().to_string(),
                        size: 0,
                        kind: kind_label.to_string(),
                        last_accessed,
                    },
                ));
            }
        }
    }

    if let Ok(entries) = fs::read_dir(roots.system_library("PrivilegedHelperTools")) {
        for entry in entries.flatten() {
            let path = entry.path();
            let file_name = path
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_string();
            let Some(bundle_id) = privileged_helper_bundle_id(&file_name) else {
                continue;
            };
            if installed_bundles.contains(&bundle_id)
                || system_component_owner(&bundle_id, &installed_apps).is_some()
                || is_active_vendor_shared_component(
                    &bundle_id,
                    &installed_vendors,
                    &installed_bundles,
                )
            {
                continue;
            }
            let Ok(meta) = fs::metadata(&path) else {
                continue;
            };
            let last_accessed = meta
                .accessed()
                .unwrap_or_else(|_| SystemTime::now())
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs();
            all_leftover_files.push((
                bundle_id,
                LibraryFile {
                    name: file_name,
                    path: path.to_string_lossy().to_string(),
                    size: 0,
                    kind: "Privileged Helper".to_string(),
                    last_accessed,
                },
            ));
        }
    }

    if let Ok(entries) = fs::read_dir(roots.system_library("Audio/Plug-Ins/HAL")) {
        for entry in entries.flatten() {
            let path = entry.path();
            let Some(bundle_id) = hal_driver_bundle_id(&path) else {
                continue;
            };
            if installed_bundles.contains(&bundle_id)
                || system_component_owner(&bundle_id, &installed_apps).is_some()
                || is_active_vendor_shared_component(
                    &bundle_id,
                    &installed_vendors,
                    &installed_bundles,
                )
            {
                continue;
            }
            let Ok(meta) = fs::metadata(&path) else {
                continue;
            };
            let file_name = path
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_string();
            let last_accessed = meta
                .accessed()
                .unwrap_or_else(|_| SystemTime::now())
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs();
            all_leftover_files.push((
                bundle_id,
                LibraryFile {
                    name: file_name,
                    path: path.to_string_lossy().to_string(),
                    size: 0,
                    kind: "Audio Driver".to_string(),
                    last_accessed,
                },
            ));
        }
    }

    // Parallel compute sizes
    all_leftover_files.par_iter_mut().for_each(|(_, f)| {
        f.size = super::scanner::scan_directory(Path::new(&f.path)).size;
    });

    // Group by discovered bundle_id
    use std::collections::HashMap;
    let mut groups: HashMap<String, Vec<LibraryFile>> = HashMap::new();

    for (bundle_id, f) in all_leftover_files {
        groups.entry(bundle_id).or_default().push(f);
    }

    let mut leftover_apps = Vec::new();
    for (bid, files) in groups {
        let total_size = files.iter().map(|f| f.size).sum();
        leftover_apps.push(LeftoverApp {
            bundle_id: bid,
            size: total_size,
            files,
        });
    }

    leftover_apps.sort_by(|a, b| b.size.cmp(&a.size));
    leftover_apps
}

#[tauri::command]
pub async fn get_app_icon_base64(app_path: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let path = Path::new(&app_path);
        let info_plist = path.join("Contents/Info.plist");
        if !info_plist.exists() {
            return Err("Info.plist not found".to_string());
        }

        let dict = if let Ok(Value::Dictionary(dict)) = plist::from_file(&info_plist) {
            dict
        } else {
            return Err("Invalid Info.plist".to_string());
        };

        let mut icon_file = dict.get("CFBundleIconFile")
            .and_then(|v| v.as_string())
            .unwrap_or("AppIcon")
            .to_string();

        if !icon_file.ends_with(".icns") {
            icon_file.push_str(".icns");
        }

        let icon_path = path.join("Contents/Resources").join(&icon_file);
        
        if !icon_path.exists() {
            return Err("Icon file not found".to_string());
        }

        let file = std::fs::File::open(&icon_path).map_err(|e| e.to_string())?;
        let reader = std::io::BufReader::new(file);
        let icon_family = icns::IconFamily::read(reader).map_err(|e| e.to_string())?;

        let available = icon_family.available_icons();
        if available.is_empty() {
             return Err("No icons found in icns".to_string());
        }
        
        // We take the last available which might be the largest or smallest, we just need one that works.
        // Or better, let's find one that is 128x128 if available, or just first.
        // Since we can't easily check dimensions without the types, we just pick the first.
        let target_type = available[0];
        
        let image = icon_family.get_icon_with_type(target_type).map_err(|e| e.to_string())?;
        let mut png_data = Vec::new();
        image.write_png(&mut png_data).map_err(|e| e.to_string())?;

        use base64::{Engine as _, engine::general_purpose::STANDARD};
        let b64 = STANDARD.encode(&png_data);
        Ok(format!("data:image/png;base64,{}", b64))
    }).await.map_err(|e| e.to_string())?
}


fn read_app_bundle_info(app_path: &Path) -> Option<(plist::Dictionary, bool)> {
    if let Some(dict) = read_plist_dict(&app_path.join("Contents/Info.plist")) {
        return Some((dict, false));
    }
    read_plist_dict(&app_path.join("WrappedBundle/Info.plist")).map(|dict| (dict, true))
}

fn app_display_name(dict: &plist::Dictionary, app_path: &Path, is_wrapped: bool) -> String {
    let fallback_name = || {
        app_path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("Unknown")
            .to_string()
    };
    if is_wrapped {
        for key in ["CFBundleDisplayName", "CFBundleName"] {
            if let Some(name) = dict
                .get(key)
                .and_then(|v| v.as_string())
                .filter(|s| !s.is_empty())
            {
                return name.to_string();
            }
        }
        return fallback_name();
    }
    dict.get("CFBundleName")
        .and_then(|v| v.as_string())
        .map(str::to_string)
        .unwrap_or_else(fallback_name)
}

fn scan_installed_app_summaries_in(roots: &ScanRoots) -> Vec<InstalledAppSummary> {
    let mut apps = Vec::new();
    for apps_dir in roots.applications_dirs() {
        let Ok(entries) = fs::read_dir(apps_dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if !path.is_dir() || path.extension().and_then(|e| e.to_str()) != Some("app") {
                continue;
            }
            let Some((dict, is_wrapped)) = read_app_bundle_info(&path) else {
                continue;
            };
            let Some(bundle_id) = dict.get("CFBundleIdentifier").and_then(|v| v.as_string()) else {
                continue;
            };
            if bundle_id.is_empty() {
                continue;
            }
            let name = app_display_name(&dict, &path, is_wrapped);
            apps.push(InstalledAppSummary {
                name,
                path: path.to_string_lossy().trim_end_matches('/').to_string(),
                bundle_id: bundle_id.to_string(),
                vendor: vendor_key(bundle_id),
                embedded_ids: embedded_bundle_ids(&path),
            });
        }
    }
    apps
}

fn embedded_bundle_ids(app_path: &Path) -> Vec<String> {
    const SUBDIRS: [&str; 5] = [
        "Contents/Library/LoginItems",
        "Contents/PlugIns",
        "Contents/XPCServices",
        "Contents/Library/SystemExtensions",
        "WrappedBundle/PlugIns",
    ];
    let mut ids = Vec::new();
    for subdir in SUBDIRS {
        let Ok(entries) = fs::read_dir(app_path.join(subdir)) else {
            continue;
        };
        for entry in entries.flatten() {
            let entry_path = entry.path();
            if !entry_path.is_dir() {
                continue;
            }
            let dict = read_plist_dict(&entry_path.join("Contents/Info.plist"))
                .or_else(|| read_plist_dict(&entry_path.join("Info.plist")));
            if let Some(dict) = dict {
                if let Some(bid) = dict.get("CFBundleIdentifier").and_then(|v| v.as_string()) {
                    if !bid.is_empty() && !ids.iter().any(|existing| existing == bid) {
                        ids.push(bid.to_string());
                    }
                }
            }
        }
    }
    ids
}

fn read_plist_dict(path: &Path) -> Option<plist::Dictionary> {
    match plist::from_file(path) {
        Ok(Value::Dictionary(dict)) => Some(dict),
        _ => None,
    }
}

fn hal_driver_bundle_id(bundle_path: &Path) -> Option<String> {
    if !bundle_path.is_dir()
        || bundle_path.extension().and_then(|e| e.to_str()) != Some("driver")
    {
        return None;
    }
    let dict = read_plist_dict(&bundle_path.join("Contents/Info.plist"))?;
    let id = dict.get("CFBundleIdentifier")?.as_string()?;
    if id.is_empty() || id.starts_with("com.apple.") {
        return None;
    }
    if looks_like_bundle_id(id) {
        Some(id.to_string())
    } else {
        None
    }
}

#[cfg(test)]
#[path = "uninstaller_tests.rs"]
mod tests;
