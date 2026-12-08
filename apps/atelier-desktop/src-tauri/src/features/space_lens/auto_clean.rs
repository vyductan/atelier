//! Automatic removal of regenerable build folders (`.next`, `.turbo`, …) in
//! projects that have not been worked on for a configurable number of days.
//!
//! "Worked on" means the newest modification time across the project's own
//! files, its git metadata, and the build folder itself (a running dev server
//! keeps writing into `.next`, so an active project never looks idle).

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use super::project_cleaner::{scan_project_garbage_recursive, ProjectGarbage};

const DAY_SECS: u64 = 86_400;
/// How deep to look for recent edits inside a project. Deep enough for
/// `apps/web/src/app/(group)/page.tsx`, shallow enough to stay fast.
const ACTIVITY_MAX_DEPTH: usize = 8;
/// Folder names never walked when measuring project activity: they are
/// either the garbage itself or vendored/generated trees.
const SKIP_FOR_ACTIVITY: &[&str] = &[
    "node_modules",
    ".next",
    ".turbo",
    ".svelte-kit",
    ".expo",
    "target",
    "dist",
    "build",
    "out",
    "DerivedData",
    "Pods",
    ".cache",
];

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct AutoCleanConfig {
    pub enabled: bool,
    pub roots: Vec<String>,
    pub stale_days: u32,
    /// Folder names that may be removed, e.g. ".next", "node_modules".
    pub kinds: Vec<String>,
    #[serde(default)]
    pub last_run: Option<u64>,
    #[serde(default)]
    pub last_report: Option<AutoCleanReport>,
}

impl Default for AutoCleanConfig {
    fn default() -> Self {
        let home = std::env::var("HOME").unwrap_or_default();
        Self {
            enabled: false,
            roots: vec![format!("{home}/Developer")],
            stale_days: 14,
            kinds: [".next", ".turbo", ".svelte-kit", ".expo", "target", "DerivedData"]
                .iter()
                .map(|s| s.to_string())
                .collect(),
            last_run: None,
            last_report: None,
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct CleanedItem {
    pub path: String,
    pub kind: String,
    pub project: String,
    pub size: u64,
    pub idle_days: u64,
}

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct AutoCleanReport {
    pub ran_at: u64,
    pub dry_run: bool,
    pub items: Vec<CleanedItem>,
    pub freed: u64,
    pub skipped_active: usize,
    pub errors: Vec<String>,
}

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn mtime_secs(path: &Path) -> u64 {
    fs::symlink_metadata(path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Newest mtime of any entry under `dir`, not descending into `skip` names,
/// hidden folders, or symlinks.
fn newest_mtime(dir: &Path, depth: usize, skip: &[&str]) -> u64 {
    let mut newest = mtime_secs(dir);
    if depth == 0 {
        return newest;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return newest;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let name = entry.file_name();
        let name = name.to_string_lossy();
        let Ok(meta) = entry.metadata() else { continue };
        if meta.is_dir() {
            if name.starts_with('.') || skip.contains(&name.as_ref()) {
                continue;
            }
            newest = newest.max(newest_mtime(&path, depth - 1, skip));
        } else if !meta.file_type().is_symlink() && name != ".DS_Store" {
            newest = newest.max(mtime_secs(&path));
        }
    }
    newest
}

/// The project a build folder belongs to: the nearest ancestor (inside
/// `root`) that is a git checkout, else the folder's parent. Using the git
/// root makes a whole monorepo count as active when any package changes.
fn project_root(garbage: &Path, root: &Path) -> PathBuf {
    let parent = garbage.parent().unwrap_or(garbage).to_path_buf();
    let mut cur = Some(parent.as_path());
    while let Some(dir) = cur {
        if dir.join(".git").exists() {
            return dir.to_path_buf();
        }
        if dir == root {
            break;
        }
        cur = dir.parent();
    }
    parent
}

/// Last time the project was worked on (seconds since epoch).
pub fn project_last_activity(project: &Path) -> u64 {
    let mut latest = newest_mtime(project, ACTIVITY_MAX_DEPTH, SKIP_FOR_ACTIVITY);
    let git = project.join(".git");
    for marker in ["index", "HEAD", "logs/HEAD"] {
        latest = latest.max(mtime_secs(&git.join(marker)));
    }
    latest
}

/// Recent writes into the build folder itself (a running `next dev`).
fn garbage_last_write(garbage: &Path) -> u64 {
    newest_mtime(garbage, 2, &[])
}

/// Build folders under `config.roots` whose project has been idle for at
/// least `stale_days`. With `dry_run` nothing is deleted.
pub fn run(config: &AutoCleanConfig, dry_run: bool) -> AutoCleanReport {
    let now = now_secs();
    let threshold = u64::from(config.stale_days.max(1)) * DAY_SECS;
    let mut report = AutoCleanReport {
        ran_at: now,
        dry_run,
        ..Default::default()
    };
    let mut activity_cache: HashMap<PathBuf, u64> = HashMap::new();

    for root_str in &config.roots {
        let root = Path::new(root_str);
        if !root.is_dir() {
            report.errors.push(format!("Folder not found: {root_str}"));
            continue;
        }
        let found: Vec<ProjectGarbage> = scan_project_garbage_recursive(root);
        for item in found {
            if !config.kinds.contains(&item.name) {
                continue;
            }
            let garbage = PathBuf::from(&item.path);
            // Never act on anything outside the configured root or on a symlink.
            if !garbage.starts_with(root)
                || fs::symlink_metadata(&garbage)
                    .map(|m| m.file_type().is_symlink())
                    .unwrap_or(true)
            {
                continue;
            }

            let project = project_root(&garbage, root);
            let project_activity = *activity_cache
                .entry(project.clone())
                .or_insert_with(|| project_last_activity(&project));
            let last = project_activity.max(garbage_last_write(&garbage));
            let idle = now.saturating_sub(last);
            if idle < threshold {
                report.skipped_active += 1;
                continue;
            }

            if !dry_run {
                if let Err(e) = fs::remove_dir_all(&garbage) {
                    report.errors.push(format!("{}: {e}", item.path));
                    continue;
                }
            }
            report.freed += item.size;
            report.items.push(CleanedItem {
                path: item.path,
                kind: item.name,
                project: project.to_string_lossy().to_string(),
                size: item.size,
                idle_days: idle / DAY_SECS,
            });
        }
    }
    report.items.sort_by(|a, b| b.size.cmp(&a.size));
    report
}

// --- Persistence --------------------------------------------------------

fn config_path(dir: &Path) -> PathBuf {
    dir.join("auto-clean.json")
}

pub fn load_config(dir: &Path) -> AutoCleanConfig {
    fs::read_to_string(config_path(dir))
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

pub fn save_config(dir: &Path, config: &AutoCleanConfig) -> Result<(), String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let json = serde_json::to_string_pretty(config).map_err(|e| e.to_string())?;
    fs::write(config_path(dir), json).map_err(|e| e.to_string())
}

/// Runs a real clean when enabled and at least a day has passed since the
/// last one. Returns the report when a run happened.
pub fn run_if_due(dir: &Path) -> Option<AutoCleanReport> {
    let mut config = load_config(dir);
    if !config.enabled {
        return None;
    }
    let due = config
        .last_run
        .map_or(true, |t| now_secs().saturating_sub(t) >= DAY_SECS);
    if !due {
        return None;
    }
    let report = run(&config, false);
    config.last_run = Some(report.ran_at);
    config.last_report = Some(report.clone());
    let _ = save_config(dir, &config);
    Some(report)
}

/// Where settings live. Matches Tauri's `app_config_dir()` for the bundle
/// identifier, but is computed without an `AppHandle` so the headless
/// launchd run (no Tauri runtime) reads the same file as the app.
pub fn config_dir() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_default())
        .join("Library/Application Support/com.vyductan.spacelens")
}

pub fn log_file() -> PathBuf {
    config_dir().join("auto-clean.log")
}

/// Entry point for `desktop --auto-clean`, invoked by the launchd agent.
/// Prints one summary line, which launchd appends to `log_file()`.
pub fn run_headless() {
    let started = now_secs();
    match run_if_due(&config_dir()) {
        None => println!("[{started}] auto-clean: not due or disabled"),
        Some(r) => {
            println!(
                "[{}] auto-clean: freed {} bytes from {} folders, kept {} active, {} errors",
                r.ran_at,
                r.freed,
                r.items.len(),
                r.skipped_active,
                r.errors.len()
            );
            for e in &r.errors {
                println!("  error: {e}");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use filetime::{set_file_mtime, FileTime};

    fn temp_root(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("space-lens-autoclean-{name}-{}", now_secs()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn age(path: &Path, days: u64) {
        let t = FileTime::from_unix_time((now_secs() - days * DAY_SECS) as i64, 0);
        set_file_mtime(path, t).unwrap();
    }

    /// Project with a `src/page.tsx` and a `.next/cache/x`, everything aged.
    fn make_project(root: &Path, name: &str, days: u64) -> PathBuf {
        let p = root.join(name);
        fs::create_dir_all(p.join("src")).unwrap();
        fs::create_dir_all(p.join(".next/cache")).unwrap();
        fs::write(p.join("package.json"), "{}").unwrap();
        fs::write(p.join("src/page.tsx"), "x").unwrap();
        fs::write(p.join(".next/cache/x"), "x").unwrap();
        for f in ["src/page.tsx", "src", "package.json", ".next/cache/x", ".next/cache", ".next", ""] {
            age(&p.join(f), days);
        }
        p
    }

    fn config(root: &Path) -> AutoCleanConfig {
        AutoCleanConfig {
            enabled: true,
            roots: vec![root.to_string_lossy().to_string()],
            stale_days: 14,
            ..Default::default()
        }
    }

    #[test]
    fn removes_build_folder_of_idle_project() {
        let root = temp_root("idle");
        let p = make_project(&root, "old", 30);
        let report = run(&config(&root), false);
        assert_eq!(report.items.len(), 1);
        assert_eq!(report.items[0].idle_days, 30);
        assert!(!p.join(".next").exists());
        assert!(p.join("src/page.tsx").exists());
    }

    #[test]
    fn keeps_project_with_recent_source_edit() {
        let root = temp_root("edited");
        let p = make_project(&root, "busy", 30);
        fs::write(p.join("src/page.tsx"), "edited today").unwrap();
        let report = run(&config(&root), false);
        assert!(report.items.is_empty());
        assert_eq!(report.skipped_active, 1);
        assert!(p.join(".next").exists());
    }

    #[test]
    fn keeps_project_whose_dev_server_writes_build_folder() {
        let root = temp_root("devserver");
        let p = make_project(&root, "running", 30);
        fs::write(p.join(".next/cache/x"), "fresh").unwrap();
        assert!(run(&config(&root), false).items.is_empty());
        assert!(p.join(".next").exists());
    }

    #[test]
    fn dry_run_and_unselected_kinds_delete_nothing() {
        let root = temp_root("dry");
        let p = make_project(&root, "old", 30);
        fs::create_dir_all(p.join("node_modules/a")).unwrap();
        age(&p, 30); // creating node_modules touched the project folder
        let report = run(&config(&root), true);
        assert_eq!(report.items.len(), 1, "node_modules is not a default kind");
        assert!(p.join(".next").exists());
        assert!(p.join("node_modules").exists());
    }
}
