use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::fs;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

#[cfg(unix)]
use std::os::unix::fs::MetadataExt;

#[derive(Serialize, Deserialize, Clone)]
pub struct ProjectGarbage {
    pub path: String,
    pub name: String,
    pub size: u64,
    pub project_type: String,
    /// Nearest ancestor that is a git repo (dir or worktree file `.git`),
    /// falling back to the garbage folder's parent. Used to group by app.
    pub project_root: String,
}

/// Group key for a garbage folder, never climbing past the scan root:
/// 1. the OUTERMOST git repo above it — a repo holding other repos
///    (QBase/nlabs, one repo per app) becomes one group;
/// 2. else the OUTERMOST pnpm workspace (non-git monorepos like space-lens,
///    so its root node_modules and src-tauri/target land together);
/// 3. else the garbage folder's parent.
fn find_project_root(garbage: &Path, scan_root: &Path) -> String {
    let parent = garbage.parent().unwrap_or(garbage);
    let mut git: Option<&Path> = None;
    let mut workspace: Option<&Path> = None;
    let mut cur = Some(parent);
    while let Some(dir) = cur {
        if !dir.starts_with(scan_root) {
            break;
        }
        if dir.join(".git").exists() {
            git = Some(dir);
        }
        if dir.join("pnpm-workspace.yaml").exists() {
            workspace = Some(dir);
        }
        cur = dir.parent();
    }
    git.or(workspace).unwrap_or(parent).to_string_lossy().to_string()
}

/// On-disk size of a folder, counting each inode once. Cargo hard-links build
/// outputs (target/debug/x and target/debug/deps/x-<hash> are one file), and a
/// plain sum counted those twice: 17 GB shown for an 8.6 GB atelier target.
fn get_dir_size(path: &Path) -> u64 {
    let seen = Mutex::new(HashSet::new());
    dir_size_dedup(path, &seen)
}

fn dir_size_dedup(path: &Path, seen: &Mutex<HashSet<(u64, u64)>>) -> u64 {
    let Ok(entries) = fs::read_dir(path) else { return 0 };
    let paths: Vec<PathBuf> = entries.filter_map(|e| e.ok().map(|e| e.path())).collect();
    paths
        .into_par_iter()
        .map(|p| {
            let Ok(meta) = fs::symlink_metadata(&p) else { return 0 };
            if meta.is_dir() {
                return dir_size_dedup(&p, seen);
            }
            #[cfg(unix)]
            {
                // Only multi-link files can repeat; skip the lock for the rest.
                if meta.nlink() > 1 && !seen.lock().unwrap().insert((meta.dev(), meta.ino())) {
                    return 0;
                }
                meta.blocks() * 512
            }
            #[cfg(not(unix))]
            {
                meta.len()
            }
        })
        .sum()
}

pub fn scan_project_garbage_recursive(path: &Path) -> Vec<ProjectGarbage> {
    scan_inner(path, path)
}

fn scan_inner(path: &Path, scan_root: &Path) -> Vec<ProjectGarbage> {
    let mut results = Vec::new();
    let name = path
        .file_name()
        .unwrap_or_else(|| path.as_os_str())
        .to_string_lossy()
        .to_string();

    // Skip hidden folders unless they are specific ones we want
    if name.starts_with('.') && name != ".next" && name != ".svelte-kit" && name != ".expo" && name != ".turbo" {
        return results;
    }

    let mut is_garbage = false;
    let mut proj_type = String::new();

    match name.as_str() {
        "node_modules" => {
            is_garbage = true;
            proj_type = "Node.js".to_string();
        }
        "target" => {
            if let Some(parent) = path.parent() {
                if parent.join("Cargo.toml").exists() {
                    is_garbage = true;
                    proj_type = "Rust".to_string();
                }
            }
        }
        ".next" => {
            is_garbage = true;
            proj_type = "Next.js".to_string();
        }
        ".svelte-kit" => {
            is_garbage = true;
            proj_type = "SvelteKit".to_string();
        }
        ".expo" => {
            is_garbage = true;
            proj_type = "Expo".to_string();
        }
        ".turbo" => {
            is_garbage = true;
            proj_type = "TurboRepo".to_string();
        }
        "dist" | "build" | "out" => {
            // Broad build outputs, only flag if package.json exists to avoid false positives
            if let Some(parent) = path.parent() {
                if parent.join("package.json").exists() || parent.join("Cargo.toml").exists() {
                    is_garbage = true;
                    proj_type = "Build Output".to_string();
                }
            }
        }
        "DerivedData" => {
            is_garbage = true;
            proj_type = "Xcode".to_string();
        }
        "Pods" => {
            if let Some(parent) = path.parent() {
                if parent.join("Podfile").exists() {
                    is_garbage = true;
                    proj_type = "CocoaPods".to_string();
                }
            }
        }
        _ => {}
    }

    if is_garbage {
        let size = get_dir_size(path);
        results.push(ProjectGarbage {
            path: path.to_string_lossy().to_string(),
            name,
            size,
            project_type: proj_type,
            project_root: find_project_root(path, scan_root),
        });
        return results; // Do not traverse children of garbage folders
    }

    // Continue traversing
    if let Ok(entries) = fs::read_dir(path) {
        let paths: Vec<PathBuf> = entries
            .filter_map(|e| e.ok().map(|e| e.path()))
            .collect();
            
        let child_results: Vec<Vec<ProjectGarbage>> = paths
            .into_par_iter()
            .filter(|p| {
                p.is_dir() && !p.symlink_metadata().map(|m| m.file_type().is_symlink()).unwrap_or(false)
            })
            .map(|p| scan_inner(&p, scan_root))
            .collect();

        for mut res in child_results {
            results.append(&mut res);
        }
    }

    results
}

#[cfg(all(test, unix))]
mod size_tests {
    use super::*;

    #[test]
    fn hard_links_count_once() {
        let dir = std::env::temp_dir().join(format!("sl-size-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("deps")).unwrap();
        fs::write(dir.join("deps/bin-abc"), vec![7u8; 256 * 1024]).unwrap();
        fs::hard_link(dir.join("deps/bin-abc"), dir.join("bin")).unwrap();
        let one = fs::metadata(dir.join("bin")).unwrap().blocks() * 512;
        assert_eq!(get_dir_size(&dir), one);
        fs::remove_dir_all(&dir).unwrap();
    }
}
