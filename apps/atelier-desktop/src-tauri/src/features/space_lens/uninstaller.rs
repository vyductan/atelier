use std::fs;
use std::path::{Path, PathBuf};
use serde::Serialize;
use plist::Value;
use rayon::prelude::*;
use std::time::SystemTime;

use super::ownership::{
    launch_plist_leftover_bundle_id, leftover_bundle_id, looks_like_bundle_id,
    matches_bundle_prefix, plist_associated_bundle_ids, plist_program_path,
    privileged_helper_bundle_id, system_component_owner, vendor_key, InstalledAppSummary,
};

struct ScanRoots {
    system_root: PathBuf,
    home_dir: PathBuf,
}

impl ScanRoots {
    fn live() -> Self {
        let home = std::env::var("HOME").unwrap_or_else(|_| "/Users/vyductan".to_string());
        Self {
            system_root: PathBuf::from("/"),
            home_dir: PathBuf::from(home),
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
            if path.is_dir() && path.extension().map_or(false, |ext| ext == "app") {
                let info_plist = path.join("Contents/Info.plist");
                if info_plist.exists() {
                    if let Ok(Value::Dictionary(dict)) = plist::from_file(&info_plist) {
                        let bundle_id = dict.get("CFBundleIdentifier")
                            .and_then(|v| v.as_string())
                            .unwrap_or("");
                            
                        let name = dict.get("CFBundleName")
                            .and_then(|v| v.as_string())
                            .unwrap_or_else(|| {
                                path.file_stem()
                                    .and_then(|s| s.to_str())
                                    .unwrap_or("Unknown")
                            });
                            
                        if !bundle_id.is_empty() {
                            let last_accessed = fs::metadata(&path)
                                .and_then(|m| m.accessed())
                                .unwrap_or_else(|_| SystemTime::now())
                                .duration_since(SystemTime::UNIX_EPOCH)
                                .unwrap_or_default()
                                .as_secs();

                            apps.push(AppInfo {
                                name: name.to_string(),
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
    ];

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

                // Verification of unused bundles
                if !installed_bundles.contains(&bundle_id) {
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
                if is_system_dir && system_component_owner(&bundle_id, &installed_apps).is_some() {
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
            let Some(dict) = read_plist_dict(&path.join("Contents/Info.plist")) else {
                continue;
            };
            let Some(bundle_id) = dict.get("CFBundleIdentifier").and_then(|v| v.as_string()) else {
                continue;
            };
            if bundle_id.is_empty() {
                continue;
            }
            let fallback_name = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("Unknown")
                .to_string();
            let name = dict
                .get("CFBundleName")
                .and_then(|v| v.as_string())
                .map(str::to_string)
                .unwrap_or(fallback_name);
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
    const SUBDIRS: [&str; 4] = [
        "Contents/Library/LoginItems",
        "Contents/PlugIns",
        "Contents/XPCServices",
        "Contents/Library/SystemExtensions",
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
            if let Some(dict) = read_plist_dict(&entry_path.join("Contents/Info.plist")) {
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
mod tests {
    use super::*;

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

    #[test]
    fn privileged_helper_and_hal_driver_detection() {
        assert_eq!(
            privileged_helper_bundle_id("com.daisydiskapp.DaisyDiskStandAlone.AdminHelper").as_deref(),
            Some("com.daisydiskapp.DaisyDiskStandAlone.AdminHelper")
        );
        assert_eq!(privileged_helper_bundle_id("com.apple.something"), None);
        assert_eq!(privileged_helper_bundle_id("random-binary"), None);

        let nanos = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp_root = std::env::temp_dir().join(format!("space_lens_hal_test_{nanos}"));
        write_info_plist(&tmp_root.join("ARK.driver"), "com.rogueamoeba.ARK.driver", None);

        assert_eq!(
            hal_driver_bundle_id(&tmp_root.join("ARK.driver")).as_deref(),
            Some("com.rogueamoeba.ARK.driver")
        );

        // com.apple.* driver should be ignored
        write_info_plist(&tmp_root.join("Parrot.driver"), "com.apple.audio.ParrotAudioPlugin", None);
        assert_eq!(hal_driver_bundle_id(&tmp_root.join("Parrot.driver")), None);

        let _ = fs::remove_dir_all(&tmp_root);
    }

    #[test]
    fn embedded_bundle_ids_reads_embedded_components_only() {
        let nanos = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp_root = std::env::temp_dir().join(format!("space_lens_embedded_test_{nanos}"));
        let app_dir = tmp_root.join("AltServer.app");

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

        let _ = fs::remove_dir_all(&tmp_root);
    }

    #[test]
    fn scan_leftovers_and_app_files_symmetry() {
        let nanos = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp_root = std::env::temp_dir().join(format!("space_lens_symmetry_test_{nanos}"));
        let roots = ScanRoots {
            system_root: tmp_root.join("sys"),
            home_dir: tmp_root.join("home"),
        };

        // 1. AltServer + embedded LaunchAtLoginHelper
        let altserver = roots.system_root.join("Applications/AltServer.app");
        write_info_plist(&altserver, "com.rileytestut.AltServer", Some("AltServer"));
        write_info_plist(
            &altserver.join("Contents/Library/LoginItems/LaunchAtLoginHelper.app"),
            "com.rileytestut.AltServer-LaunchAtLoginHelper",
            None,
        );
        let alt_container = roots.user_library("Containers/com.rileytestut.AltServer-LaunchAtLoginHelper");
        let alt_scripts = roots.user_library("Application Scripts/com.rileytestut.AltServer-LaunchAtLoginHelper");
        fs::create_dir_all(&alt_container).unwrap();
        fs::create_dir_all(&alt_scripts).unwrap();

        // 2. TeamViewer (sole vendor app) + system helper/daemon/HAL driver
        let teamviewer = roots.system_root.join("Applications/TeamViewer.app");
        write_info_plist(&teamviewer, "com.teamviewer.TeamViewer", Some("TeamViewer"));
        let tv_helper = roots.system_library("PrivilegedHelperTools/com.teamviewer.Helper");
        let tv_daemon = roots.system_library("LaunchDaemons/com.teamviewer.Helper.plist");
        let tv_driver = roots.system_library("Audio/Plug-Ins/HAL/TVRemoteAudio.driver");
        fs::create_dir_all(tv_helper.parent().unwrap()).unwrap();
        fs::write(&tv_helper, b"helper").unwrap();
        fs::create_dir_all(tv_daemon.parent().unwrap()).unwrap();
        Value::Dictionary(plist::Dictionary::new()).to_file_xml(&tv_daemon).unwrap();
        write_info_plist(&tv_driver, "com.teamviewer.remoteaudiodriver", None);

        // 3. Microsoft Teams + OneDrive (multi-app vendor) + Teams HAL driver + Office helper + Classic Teams leftover
        let teams = roots.system_root.join("Applications/Microsoft Teams.app");
        write_info_plist(&teams, "com.microsoft.teams2", Some("Microsoft Teams"));
        let onedrive = roots.system_root.join("Applications/OneDrive.app");
        write_info_plist(&onedrive, "com.microsoft.OneDrive-mac", Some("OneDrive"));
        let teams_driver = roots.system_library("Audio/Plug-Ins/HAL/MSTeamsAudioDevice.driver");
        write_info_plist(&teams_driver, "com.microsoft.MSTeamsAudioDevice", None);
        let office_helper = roots.system_library("PrivilegedHelperTools/com.microsoft.office.licensingV3.helper");
        fs::write(&office_helper, b"office").unwrap();
        let classic_teams = roots.user_library("Application Scripts/UBF8T346G9.com.microsoft.teams");
        fs::create_dir_all(&classic_teams).unwrap();

        // 4. Atelier (sole dev.vyductan app) + personal user LaunchAgent voice-agent
        let atelier = roots.system_root.join("Applications/Atelier.app");
        write_info_plist(&atelier, "dev.vyductan.atelier", Some("Atelier"));
        let voice_agent = roots.user_library("LaunchAgents/dev.vyductan.voice-agent.plist");
        fs::create_dir_all(voice_agent.parent().unwrap()).unwrap();
        let mut va_dict = plist::Dictionary::new();
        va_dict.insert("Program".into(), Value::String("/Users/test/bin/voice-agent".into()));
        Value::Dictionary(va_dict).to_file_xml(&voice_agent).unwrap();

        // 5. Uninstalled leftovers: Docker helper & Rogue Amoeba HAL driver
        let docker_helper = roots.system_library("PrivilegedHelperTools/com.docker.vmnetd");
        fs::write(&docker_helper, b"docker").unwrap();
        let ark_driver = roots.system_library("Audio/Plug-Ins/HAL/ARK.driver");
        write_info_plist(&ark_driver, "com.rogueamoeba.ARK.driver", None);

        let leftovers = scan_leftovers_in(&roots);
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
            &roots,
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
            &roots,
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
            &roots,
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
            &roots,
            "dev.vyductan.atelier",
            "Atelier",
            Some(&atelier.to_string_lossy()),
        )
        .unwrap()
        .into_iter()
        .map(|f| f.path)
        .collect();
        assert!(!atelier_paths.contains(&voice_agent.to_string_lossy().to_string()));

        let _ = fs::remove_dir_all(&tmp_root);
    }

    #[test]
    #[ignore]
    fn inspect_live_leftovers() {
        let roots = ScanRoots::live();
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
        let leftovers = scan_leftovers_in(&roots);
        if let Ok(filter) = std::env::var("LEFTOVER_FILTER") {
            let q = filter.trim().to_ascii_lowercase();
            println!("=== FILTERED LEFTOVERS ({filter}) ===");
            for g in leftovers.iter().filter(|g| {
                g.bundle_id.to_ascii_lowercase().contains(&q)
                    || g.files
                        .iter()
                        .any(|f| f.path.to_ascii_lowercase().contains(&q))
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
                let dict = read_plist_dict(&p.join("Contents/Info.plist"));
                let bundle_id = dict
                    .as_ref()
                    .and_then(|d| d.get("CFBundleIdentifier"))
                    .and_then(|v| v.as_string())
                    .unwrap_or("")
                    .to_string();
                let fallback_name = p
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("")
                    .to_string();
                let app_name = dict
                    .as_ref()
                    .and_then(|d| d.get("CFBundleName"))
                    .and_then(|v| v.as_string())
                    .map(str::to_string)
                    .unwrap_or(fallback_name);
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
}
