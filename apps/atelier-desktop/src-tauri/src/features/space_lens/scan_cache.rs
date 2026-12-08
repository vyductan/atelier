//! Last scan results, kept on disk so reopening the app shows them again.
//!
//! Space Lens trees are huge (~6M entries for $HOME, ~700 MB as JSON), so the
//! cached copy keeps only entries of at least `PRUNE_BELOW` bytes. Sizes of the
//! kept folders are still the full, real sizes; only small children are gone.
//! The UI must say the data is cached and offer a rescan.

use serde::{Deserialize, Serialize};
use std::fs;
use std::io::{BufReader, BufWriter};
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use super::auto_clean::config_dir;
use super::project_cleaner::ProjectGarbage;
use super::scanner::FileNode;

pub const PRUNE_BELOW: u64 = 1024 * 1024;

#[derive(Serialize, Deserialize)]
pub struct Cached<T> {
    /// Unix milliseconds.
    pub scanned_at: u64,
    pub root: String,
    /// Entries smaller than this were dropped from the cached copy (0 = none).
    pub pruned_below: u64,
    pub data: T,
}

fn file(kind: &str) -> PathBuf {
    config_dir().join(format!("scan-cache-{kind}.json"))
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

fn write<T: Serialize>(kind: &str, value: &T) -> Result<(), String> {
    let dir = config_dir();
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    // Write then rename, so a crash mid-write never leaves a broken cache.
    let tmp = dir.join(format!(".scan-cache-{kind}.json.tmp"));
    let f = fs::File::create(&tmp).map_err(|e| e.to_string())?;
    serde_json::to_writer(BufWriter::new(f), value).map_err(|e| e.to_string())?;
    fs::rename(&tmp, file(kind)).map_err(|e| e.to_string())
}

fn read<T: for<'de> Deserialize<'de>>(kind: &str) -> Option<T> {
    let f = fs::File::open(file(kind)).ok()?;
    // A cache from an older app version that no longer parses is just ignored.
    serde_json::from_reader(BufReader::new(f)).ok()
}

// ---------- Space Lens ----------

fn prune(node: &FileNode) -> FileNode {
    FileNode {
        name: node.name.clone(),
        path: node.path.clone(),
        size: node.size,
        is_dir: node.is_dir,
        children: node.children.as_ref().map(|kids| {
            kids.iter()
                .filter(|c| c.size >= PRUNE_BELOW)
                .map(prune)
                .collect()
        }),
    }
}

pub fn save_space_lens(root: &str, tree: &FileNode) -> Result<(), String> {
    write(
        "space-lens",
        &Cached { scanned_at: now_ms(), root: root.to_string(), pruned_below: PRUNE_BELOW, data: prune(tree) },
    )
}

/// Drop `path` from the cached tree and shrink every ancestor by its size,
/// mirroring the optimistic UI update after a delete. Returns false when the
/// path was not in the cache (e.g. it was below the prune threshold).
fn remove_node(node: &mut FileNode, path: &str) -> Option<u64> {
    let kids = node.children.as_mut()?;
    if let Some(i) = kids.iter().position(|c| c.path == path) {
        let removed = kids.remove(i).size;
        node.size = node.size.saturating_sub(removed);
        return Some(removed);
    }
    let prefix = format!("{}/", node.path.trim_end_matches('/'));
    if !path.starts_with(&prefix) {
        return None;
    }
    for c in kids.iter_mut() {
        if path.starts_with(&format!("{}/", c.path.trim_end_matches('/'))) {
            if let Some(removed) = remove_node(c, path) {
                node.size = node.size.saturating_sub(removed);
                return Some(removed);
            }
        }
    }
    None
}

// All commands here touch files: async + blocking pool, never Tauri's main
// thread (a sync command there freezes the whole window while it runs).
async fn off_main<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn load_space_lens_cache() -> Result<Option<Cached<FileNode>>, String> {
    off_main(|| read("space-lens")).await
}

#[tauri::command]
pub async fn remove_from_space_lens_cache(path: String) -> Result<(), String> {
    off_main(move || {
        let Some(mut cached) = read::<Cached<FileNode>>("space-lens") else { return Ok(()) };
        if remove_node(&mut cached.data, &path).is_some() {
            write("space-lens", &cached)?;
        }
        Ok(())
    })
    .await?
}

// ---------- Dev Sweeper ----------

pub fn save_dev_sweeper(root: &str, items: &[ProjectGarbage]) -> Result<(), String> {
    write(
        "dev-sweeper",
        &Cached { scanned_at: now_ms(), root: root.to_string(), pruned_below: 0, data: items.to_vec() },
    )
}

#[tauri::command]
pub async fn load_dev_sweeper_cache() -> Result<Option<Cached<Vec<ProjectGarbage>>>, String> {
    off_main(|| read("dev-sweeper")).await
}

/// After a clean: keep the original scan time, drop the deleted paths.
#[tauri::command]
pub async fn remove_from_dev_sweeper_cache(paths: Vec<String>) -> Result<(), String> {
    off_main(move || {
        let Some(mut cached) = read::<Cached<Vec<ProjectGarbage>>>("dev-sweeper") else { return Ok(()) };
        cached.data.retain(|i| !paths.contains(&i.path));
        write("dev-sweeper", &cached)
    })
    .await?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn n(path: &str, size: u64, kids: Option<Vec<FileNode>>) -> FileNode {
        FileNode {
            name: path.rsplit('/').next().unwrap().to_string(),
            path: path.to_string(),
            size,
            is_dir: kids.is_some(),
            children: kids,
        }
    }

    fn tree() -> FileNode {
        n("/r", 10 * PRUNE_BELOW, Some(vec![
            n("/r/a", 6 * PRUNE_BELOW, Some(vec![
                n("/r/a/big", 5 * PRUNE_BELOW, None),
                n("/r/a/tiny", 10, None),
            ])),
            n("/r/ab", 4 * PRUNE_BELOW, None),
        ]))
    }

    #[test]
    fn remove_shrinks_every_ancestor() {
        let mut t = tree();
        assert_eq!(remove_node(&mut t, "/r/a/big"), Some(5 * PRUNE_BELOW));
        assert_eq!(t.size, 5 * PRUNE_BELOW);
        assert_eq!(t.children.as_ref().unwrap()[0].size, PRUNE_BELOW);
    }

    #[test]
    fn sibling_with_shared_prefix_is_not_matched() {
        // "/r/ab" starts with "/r/a" as a string but is not inside it.
        let mut t = tree();
        assert_eq!(remove_node(&mut t, "/r/ab"), Some(4 * PRUNE_BELOW));
        assert_eq!(t.children.as_ref().unwrap()[0].size, 6 * PRUNE_BELOW);
        assert_eq!(remove_node(&mut t, "/r/ab/x"), None);
    }

    #[test]
    fn prune_drops_small_entries_but_keeps_real_sizes() {
        let p = prune(&tree());
        let a = &p.children.as_ref().unwrap()[0];
        assert_eq!(a.size, 6 * PRUNE_BELOW);
        assert_eq!(a.children.as_ref().unwrap().len(), 1);
    }
}
