//! Discover and inspect every agent symlink pointing to a skill.
//!
//! Skills live canonically in `~/.agents/skills/<name>` (or
//! `~/.agents/skills-disabled/<name>` when globally disabled), while each
//! agent exposes them via symlinks inside `~/.<agent>/skills/` or
//! `~/.<agent>/<sub>/skills/` (and parked per-agent links inside sibling
//! `skills-disabled/` folders). Parent directories can themselves be symlinks
//! (e.g. `~/.gemini/antigravity/skills -> ~/.gemini/config/skills`); those
//! are deduplicated and surfaced as `aliases` on the canonical folder's links.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Component, Path, PathBuf};

use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SkillSymlink {
    pub path: String,
    pub display_path: String,
    pub target: String,
    /// `"active"` | `"parked"` | `"saved"`
    pub status: String,
    pub aliases: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SkillSymlinks {
    pub canonical_path: String,
    pub display_canonical_path: String,
    pub links: Vec<SkillSymlink>,
}

#[derive(Debug, Clone)]
struct SkillDir {
    primary: PathBuf,
    canonical: PathBuf,
    is_disabled: bool,
    aliases: Vec<String>,
}

fn home_dir() -> Result<PathBuf, String> {
    std::env::var("HOME")
        .map(PathBuf::from)
        .map_err(|_| "HOME is not set".to_string())
}

fn shorten_home(path: &Path, home: &Path, canonical_home: Option<&Path>) -> String {
    let rel = path
        .strip_prefix(home)
        .ok()
        .or_else(|| canonical_home.and_then(|ch| path.strip_prefix(ch).ok()));
    match rel {
        Some(r) if r.as_os_str().is_empty() => "~".to_string(),
        Some(r) => format!("~/{}", r.display()),
        None => path.display().to_string(),
    }
}

fn discover_skill_dirs(scan_root: &Path, home: &Path, canonical_home: Option<&Path>) -> Vec<SkillDir> {
    let mut candidates: Vec<(PathBuf, bool)> = Vec::new();

    let Ok(entries) = fs::read_dir(scan_root) else {
        return Vec::new();
    };
    for entry in entries.flatten() {
        let dir = entry.path();
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if !name_str.starts_with('.') || name_str == ".Trash" || !dir.is_dir() {
            continue;
        }
        candidates.push((dir.join("skills"), false));
        candidates.push((dir.join("skills-disabled"), true));

        if let Ok(subs) = fs::read_dir(&dir) {
            for sub in subs.flatten() {
                let sub_path = sub.path();
                let sub_name = sub.file_name();
                let Some(sub_str) = sub_name.to_str() else {
                    continue;
                };
                if matches!(
                    sub_str,
                    ".git" | "node_modules" | ".Trash" | "Cache" | "cache"
                ) || !sub_path.is_dir()
                {
                    continue;
                }
                candidates.push((sub_path.join("skills"), false));
                candidates.push((sub_path.join("skills-disabled"), true));
            }
        }
    }

    let mut groups: BTreeMap<(PathBuf, bool), Vec<PathBuf>> = BTreeMap::new();
    for (candidate, is_disabled) in candidates {
        if !candidate.is_dir() {
            continue;
        }
        if let Ok(canonical) = fs::canonicalize(&candidate) {
            groups
                .entry((canonical, is_disabled))
                .or_default()
                .push(candidate);
        }
    }

    groups
        .into_iter()
        .map(|((canonical, is_disabled), mut paths)| {
            paths.sort();
            paths.dedup();
            let primary_idx = paths
                .iter()
                .position(|p| {
                    p.symlink_metadata()
                        .is_ok_and(|m| !m.file_type().is_symlink())
                })
                .unwrap_or(0);
            let primary = paths.remove(primary_idx);
            let aliases = paths
                .iter()
                .map(|p| shorten_home(p, home, canonical_home))
                .collect();
            SkillDir {
                primary,
                canonical,
                is_disabled,
                aliases,
            }
        })
        .collect()
}

fn status_rank(status: &str) -> u8 {
    match status {
        "active" => 0,
        "parked" => 1,
        "saved" => 2,
        _ => 3,
    }
}

#[cfg(test)]
pub fn collect_symlinks(path: &Path, home: &Path) -> Result<SkillSymlinks, String> {
    collect_symlinks_for_scope(path, home, None)
}

pub fn collect_symlinks_for_scope(
    path: &Path,
    home: &Path,
    workspace: Option<&Path>,
) -> Result<SkillSymlinks, String> {
    let canonical_home = fs::canonicalize(home).ok();
    let real = fs::canonicalize(path)
        .map_err(|e| format!("Cannot resolve {}: {e}", path.display()))?;
    let scan_root = workspace.unwrap_or(home);

    let dirs = discover_skill_dirs(scan_root, home, canonical_home.as_deref());
    let mut links = Vec::new();
    let mut seen_paths: HashSet<String> = HashSet::new();

    for dir in &dirs {
        let Ok(entries) = fs::read_dir(&dir.primary) else {
            continue;
        };
        for entry in entries.flatten() {
            let entry_path = entry.path();
            let Ok(raw_target) = fs::read_link(&entry_path) else {
                continue;
            };
            if fs::canonicalize(&entry_path).is_ok_and(|resolved| resolved == real) {
                let path_str = entry_path.display().to_string();
                let display_path = shorten_home(&entry_path, home, canonical_home.as_deref());
                let status = if dir.is_disabled { "parked" } else { "active" };
                seen_paths.insert(path_str.clone());
                links.push(SkillSymlink {
                    path: path_str,
                    display_path,
                    target: raw_target.display().to_string(),
                    status: status.to_string(),
                    aliases: dir.aliases.clone(),
                });
            }
        }
    }

    // Disabled skills store their removed symlinks in
    // `<scan_root>/.agents/skills-disabled/.skill-lock.json` under `links[skill_name]`.
    if let (Ok(disabled_root), Some(parent)) = (
        fs::canonicalize(scan_root.join(".agents").join("skills-disabled")),
        path.parent(),
    ) {
        if fs::canonicalize(parent).is_ok_and(|p| p == disabled_root) {
            if let Some(skill_name) = path.file_name().and_then(|n| n.to_str()) {
                let lock_path = scan_root
                    .join(".agents")
                    .join("skills-disabled")
                    .join(".skill-lock.json");
                if let Ok(text) = fs::read_to_string(lock_path) {
                    if let Ok(lock) = serde_json::from_str::<Value>(&text) {
                        if let Some(saved) = lock
                            .get("links")
                            .and_then(|l| l.get(skill_name))
                            .and_then(Value::as_array)
                        {
                            for item in saved {
                                let (Some(p), Some(t)) = (
                                    item.get("path").and_then(Value::as_str),
                                    item.get("target").and_then(Value::as_str),
                                ) else {
                                    continue;
                                };
                                if seen_paths.contains(p) {
                                    continue;
                                }
                                seen_paths.insert(p.to_string());
                                links.push(SkillSymlink {
                                    path: p.to_string(),
                                    display_path: shorten_home(
                                        Path::new(p),
                                        home,
                                        canonical_home.as_deref(),
                                    ),
                                    target: t.to_string(),
                                    status: "saved".to_string(),
                                    aliases: Vec::new(),
                                });
                            }
                        }
                    }
                }
            }
        }
    }

    links.sort_by(|a, b| {
        status_rank(&a.status)
            .cmp(&status_rank(&b.status))
            .then_with(|| a.display_path.cmp(&b.display_path))
    });

    Ok(SkillSymlinks {
        canonical_path: real.display().to_string(),
        display_canonical_path: shorten_home(&real, home, canonical_home.as_deref()),
        links,
    })
}

#[cfg(test)]
pub fn validate_symlink_path(path: &Path, home: &Path) -> Result<PathBuf, String> {
    validate_symlink_path_in_scope(path, home, None)
}

pub fn validate_symlink_path_in_scope(
    path: &Path,
    home: &Path,
    workspace: Option<&Path>,
) -> Result<PathBuf, String> {
    if path.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err("Path cannot contain parent directory segments".to_string());
    }
    let meta = path
        .symlink_metadata()
        .map_err(|e| format!("Cannot inspect {}: {e}", path.display()))?;
    if !meta.file_type().is_symlink() {
        return Err("Path is not a symlink".to_string());
    }
    let parent = path
        .parent()
        .ok_or_else(|| "Symlink has no parent folder".to_string())?;
    let canonical_parent = fs::canonicalize(parent)
        .map_err(|e| format!("Cannot resolve parent of {}: {e}", path.display()))?;
    let canonical_home = fs::canonicalize(home).ok();
    let mut dirs = discover_skill_dirs(home, home, canonical_home.as_deref());
    for ws in super::workspaces::registered_workspace_paths(home) {
        dirs.extend(discover_skill_dirs(&ws, home, canonical_home.as_deref()));
    }
    if let Some(ws) = workspace {
        dirs.extend(discover_skill_dirs(ws, home, canonical_home.as_deref()));
    }
    if !dirs.iter().any(|d| d.canonical == canonical_parent) {
        return Err("Symlink is outside agent skill folders".to_string());
    }
    Ok(path.to_path_buf())
}

#[tauri::command]
pub async fn get_skill_symlinks(
    path: String,
    workspace_path: Option<String>,
) -> Result<SkillSymlinks, String> {
    let home = home_dir()?;
    let scope =
        super::workspaces::SkillScope::resolve_with_home(workspace_path.as_deref(), home.clone())?;
    tokio::task::spawn_blocking(move || {
        collect_symlinks_for_scope(Path::new(&path), &home, scope.as_workspace_path())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn reveal_skill_symlink(
    path: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    let home = home_dir()?;
    let scope =
        super::workspaces::SkillScope::resolve_with_home(workspace_path.as_deref(), home.clone())?;
    let validated = tokio::task::spawn_blocking(move || {
        validate_symlink_path_in_scope(Path::new(&path), &home, scope.as_workspace_path())
    })
    .await
    .map_err(|e| e.to_string())??;

    // Do NOT canonicalize `validated`: `open -R` on the symlink reveals the
    // link itself instead of jumping to `~/.agents/skills/<name>`.
    std::process::Command::new("/usr/bin/open")
        .arg("-R")
        .arg(&validated)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("Failed to reveal {}: {e}", validated.display()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    fn temp_home(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("atelier-symlinks-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn collects_active_parked_and_alias_symlinks_without_duplicates() {
        let home = temp_home("collect");
        let skill_dir = home.join(".agents/skills/code-review");
        let other_skill_dir = home.join(".agents/skills/other");
        fs::create_dir_all(&skill_dir).unwrap();
        fs::create_dir_all(&other_skill_dir).unwrap();
        fs::write(skill_dir.join("SKILL.md"), "ok").unwrap();

        // Depth-1 agent folder + parked sibling
        fs::create_dir_all(home.join(".claude/skills")).unwrap();
        fs::create_dir_all(home.join(".claude/skills-disabled")).unwrap();
        symlink("../../.agents/skills/code-review", home.join(".claude/skills/code-review")).unwrap();
        symlink("../../.agents/skills/other", home.join(".claude/skills/other")).unwrap();

        // Depth-2 agent folders
        fs::create_dir_all(home.join(".gemini/config/skills")).unwrap();
        fs::create_dir_all(home.join(".gemini/antigravity")).unwrap();
        // Directory-level symlink alias: ~/.gemini/antigravity/skills -> ~/.gemini/config/skills
        symlink(home.join(".gemini/config/skills"), home.join(".gemini/antigravity/skills")).unwrap();
        symlink(
            "../../../.agents/skills/code-review",
            home.join(".gemini/config/skills/code-review"),
        )
        .unwrap();

        fs::create_dir_all(home.join(".codeium/windsurf/skills-disabled")).unwrap();
        symlink(
            "../../../.agents/skills/code-review",
            home.join(".codeium/windsurf/skills-disabled/code-review"),
        )
        .unwrap();

        // Real folder (not a symlink) in an agent dir must be ignored
        fs::create_dir_all(home.join(".codex/skills/code-review")).unwrap();

        let result = collect_symlinks(&skill_dir, &home).unwrap();
        assert_eq!(result.display_canonical_path, "~/.agents/skills/code-review");
        assert_eq!(result.links.len(), 3);

        assert_eq!(result.links[0].display_path, "~/.claude/skills/code-review");
        assert_eq!(result.links[0].status, "active");
        assert_eq!(result.links[0].target, "../../.agents/skills/code-review");
        assert!(result.links[0].aliases.is_empty());

        assert_eq!(
            result.links[1].display_path,
            "~/.gemini/config/skills/code-review"
        );
        assert_eq!(result.links[1].status, "active");
        assert_eq!(result.links[1].aliases, vec!["~/.gemini/antigravity/skills"]);

        assert_eq!(
            result.links[2].display_path,
            "~/.codeium/windsurf/skills-disabled/code-review"
        );
        assert_eq!(result.links[2].status, "parked");

        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn reads_saved_links_for_globally_disabled_skill() {
        let home = temp_home("saved");
        let disabled_skill = home.join(".agents/skills-disabled/graphify");
        fs::create_dir_all(&disabled_skill).unwrap();
        fs::write(disabled_skill.join("SKILL.md"), "disabled").unwrap();

        let lock_json = serde_json::json!({
            "version": 3,
            "skills": {},
            "links": {
                "graphify": [
                    {
                        "path": home.join(".codex/skills/graphify").display().to_string(),
                        "target": "../../.agents/skills/graphify"
                    },
                    {
                        "path": home.join(".claude/skills/graphify").display().to_string(),
                        "target": "../../.agents/skills/graphify"
                    }
                ]
            }
        });
        fs::write(
            home.join(".agents/skills-disabled/.skill-lock.json"),
            serde_json::to_string_pretty(&lock_json).unwrap(),
        )
        .unwrap();

        let result = collect_symlinks(&disabled_skill, &home).unwrap();
        assert_eq!(result.display_canonical_path, "~/.agents/skills-disabled/graphify");
        assert_eq!(result.links.len(), 2);
        assert_eq!(result.links[0].display_path, "~/.claude/skills/graphify");
        assert_eq!(result.links[0].status, "saved");
        assert_eq!(result.links[0].target, "../../.agents/skills/graphify");
        assert_eq!(result.links[1].display_path, "~/.codex/skills/graphify");
        assert_eq!(result.links[1].status, "saved");

        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn validate_symlink_path_checks_symlink_and_allowed_parent_dirs() {
        let home = temp_home("validate");
        let skill_dir = home.join(".agents/skills/demo");
        fs::create_dir_all(&skill_dir).unwrap();
        fs::create_dir_all(home.join(".gemini/config/skills")).unwrap();
        fs::create_dir_all(home.join(".gemini/antigravity")).unwrap();
        symlink(
            home.join(".gemini/config/skills"),
            home.join(".gemini/antigravity/skills"),
        )
        .unwrap();
        let primary_link = home.join(".gemini/config/skills/demo");
        symlink("../../../.agents/skills/demo", &primary_link).unwrap();

        // Both primary path and alias path resolve parent to canonical agent skill dir
        assert!(validate_symlink_path(&primary_link, &home).is_ok());
        assert!(
            validate_symlink_path(&home.join(".gemini/antigravity/skills/demo"), &home).is_ok()
        );

        // Real directory is rejected
        assert!(validate_symlink_path(&skill_dir, &home).is_err());

        // Traversal is rejected
        let traversal = home.join(".gemini/config/skills/../skills/demo");
        assert!(validate_symlink_path(&traversal, &home).is_err());

        // Symlink outside agent skill folders is rejected
        fs::create_dir_all(home.join("random")).unwrap();
        let outside_link = home.join("random/demo");
        symlink(&skill_dir, &outside_link).unwrap();
        assert!(validate_symlink_path(&outside_link, &home).is_err());

        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn collects_and_validates_workspace_symlinks() {
        let base = temp_home("ws-links");
        let home = base.join("home");
        let ws = base.join("ws");
        let ws_skill = ws.join(".agents/skills/ask-matt");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(&ws_skill).unwrap();
        fs::create_dir_all(ws.join(".claude/skills")).unwrap();
        let claude_link = ws.join(".claude/skills/ask-matt");
        symlink("../../.agents/skills/ask-matt", &claude_link).unwrap();

        let ext = home.join(".claude/plugins/marketplaces/cursor-plugins/pstack/skills/poteto-mode");
        fs::create_dir_all(&ext).unwrap();
        let pstack_link = ws.join(".agents/skills/poteto-mode");
        symlink(&ext, &pstack_link).unwrap();

        let collected = collect_symlinks_for_scope(&ws_skill, &home, Some(&ws)).unwrap();
        assert_eq!(collected.links.len(), 1);
        assert!(collected.links[0].path.ends_with(".claude/skills/ask-matt"));
        assert!(validate_symlink_path_in_scope(&claude_link, &home, Some(&ws)).is_ok());

        let linked_pstack = collect_symlinks_for_scope(&pstack_link, &home, Some(&ws)).unwrap();
        assert_eq!(linked_pstack.links.len(), 1);
        assert!(linked_pstack.links[0].path.ends_with(".agents/skills/poteto-mode"));
        assert!(validate_symlink_path_in_scope(&pstack_link, &home, Some(&ws)).is_ok());

        let _ = fs::remove_dir_all(&base);
    }
}
