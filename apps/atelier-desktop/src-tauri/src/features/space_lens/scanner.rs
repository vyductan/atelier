use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs;
use std::path::Path;
use std::sync::Mutex;

#[cfg(unix)]
use std::os::unix::fs::MetadataExt;

#[derive(Serialize, Deserialize, Clone)]
pub struct FileNode {
    pub name: String,
    pub path: String,
    pub size: u64,
    pub is_dir: bool,
    pub children: Option<Vec<FileNode>>,
}

/// Scan a folder into a size tree. Each inode is counted once: hard-linked
/// files (cargo `target/`, pnpm `node_modules`, Time Machine-style copies)
/// used to be summed once per link, doubling some folders.
///
/// The first link the parallel walk reaches gets the bytes, later links get 0.
/// Totals at every ancestor of all links are exact; which sibling holds a
/// shared file may differ between scans. Pinning it would mean remembering
/// every path of every multi-link file (millions under pnpm), so we don't.
pub fn scan_directory(path: &Path) -> FileNode {
    let seen = Mutex::new(HashSet::new());
    scan(path, &seen)
}

fn scan(path: &Path, seen: &Mutex<HashSet<(u64, u64)>>) -> FileNode {
    let name = path.file_name().unwrap_or_else(|| path.as_os_str()).to_string_lossy().to_string();
    let path_str = path.to_string_lossy().to_string();

    let meta = fs::symlink_metadata(path);
    if meta.is_err() {
        return FileNode {
            name,
            path: path_str,
            size: 0,
            is_dir: false,
            children: None,
        };
    }
    let meta = meta.unwrap();

    if meta.is_dir() {
        let entries = fs::read_dir(path);
        let mut children = Vec::new();
        if let Ok(entries) = entries {
            let paths: Vec<std::path::PathBuf> = entries.filter_map(|e| e.ok().map(|e| e.path())).collect();
            // Spawn parallel tasks for children
            children = paths.into_par_iter().map(|p| scan(&p, seen)).collect();
        }
        
        let total_size: u64 = children.iter().map(|c| c.size).sum();
        
        // Sort children by size descending
        children.sort_by(|a, b| b.size.cmp(&a.size));
        
        // Truncate to top 50 to avoid sending massive JSON to JS
        if children.len() > 50 {
            let others_size: u64 = children[50..].iter().map(|c| c.size).sum();
            children.truncate(50);
            if others_size > 0 {
                children.push(FileNode {
                    name: "Others".to_string(),
                    path: format!("{}/__others__", path_str),
                    size: others_size,
                    is_dir: true,
                    children: None,
                });
            }
        }

        FileNode {
            name,
            path: path_str,
            size: total_size,
            is_dir: true,
            children: Some(children),
        }
    } else {
        #[cfg(unix)]
        let size = if meta.nlink() > 1 && !seen.lock().unwrap().insert((meta.dev(), meta.ino())) {
            0
        } else {
            meta.blocks() * 512
        };
        #[cfg(not(unix))]
        let size = meta.len();

        FileNode {
            name,
            path: path_str,
            size,
            is_dir: false,
            children: None,
        }
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    #[test]
    fn hard_link_in_two_branches_counts_once_in_parent() {
        let dir = std::env::temp_dir().join(format!("sl-scan-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("a")).unwrap();
        fs::create_dir_all(dir.join("b")).unwrap();
        fs::write(dir.join("a/f"), vec![1u8; 256 * 1024]).unwrap();
        fs::hard_link(dir.join("a/f"), dir.join("b/f")).unwrap();
        let one = fs::metadata(dir.join("a/f")).unwrap().blocks() * 512;

        let tree = scan_directory(&dir);
        assert_eq!(tree.size, one);
        let kids: Vec<u64> = tree.children.unwrap().iter().map(|c| c.size).collect();
        assert_eq!(kids.iter().sum::<u64>(), one);
        assert!(kids.contains(&one) && kids.contains(&0));
        fs::remove_dir_all(&dir).unwrap();
    }
}
