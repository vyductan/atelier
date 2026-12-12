//! Disable a skill for every agent at once, without uninstalling it.
//!
//! skills.sh has no disable: each skill is one real folder in
//! `<scope>/.agents/skills/<name>` and every agent sees it through a symlink into
//! that folder. Disabling therefore moves three things aside, and enabling
//! puts them back:
//!
//! - the folder → `<scope>/.agents/skills-disabled/<name>`
//! - its lock entry (`.agents/.skill-lock.json` globally, `skills-lock.json`
//!   in a workspace) → `<scope>/.agents/skills-disabled/.skill-lock.json`.
//!   Left in place, `skills update` re-downloads the skill into
//!   `.agents/skills` the next time upstream changes.
//! - the agents' symlinks to it (removed, recorded, recreated on enable), so no
//!   agent is left holding a dangling link.

use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::{json, Map, Value};

use super::workspaces::SkillScope;

const LOCK_FILE: &str = ".skill-lock.json";

/// The name becomes a path segment, so it must be exactly one.
pub(super) fn check_name(name: &str) -> Result<(), String> {
    if name.is_empty()
        || name.starts_with('.')
        || name.contains('/')
        || name.contains('\\')
    {
        return Err(format!("Invalid skill name: {name:?}"));
    }
    Ok(())
}

fn read_lock(path: &Path, is_workspace: bool) -> Result<Value, String> {
    let default_version = if is_workspace { 1 } else { 3 };
    match fs::read_to_string(path) {
        Ok(text) => serde_json::from_str(&text)
            .map_err(|e| format!("Failed to parse {}: {e}", path.display())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            Ok(json!({ "version": default_version, "skills": {} }))
        }
        Err(e) => Err(format!("Failed to read {}: {e}", path.display())),
    }
}

/// Write to a sibling temp file and rename, so a crash never leaves the
/// skills CLI a half-written lock file.
fn write_lock(path: &Path, lock: &Value) -> Result<(), String> {
    let text = serde_json::to_string_pretty(lock).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.atelier-tmp");
    fs::write(&tmp, text + "\n")
        .and_then(|()| fs::rename(&tmp, path))
        .map_err(|e| format!("Failed to write {}: {e}", path.display()))
}

fn skills_map(lock: &mut Value) -> Result<&mut Map<String, Value>, String> {
    if !lock.get("skills").is_some_and(Value::is_object) {
        lock["skills"] = json!({});
    }
    lock["skills"]
        .as_object_mut()
        .ok_or_else(|| "Lock file has no skills object".to_string())
}

/// Agent folders matching `suffix` (`"skills"` or `"skills-disabled"`):
/// `<root>/.<agent>/<suffix>` and `<root>/.<agent>/<sub>/<suffix>`
/// (e.g. `~/.gemini/config/skills`). Deduped by real path, since some are
/// themselves symlinks to another (`~/.gemini/antigravity/skills`).
fn agent_dirs_with_suffix(root: &Path, suffix: &str) -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    let Ok(entries) = fs::read_dir(root) else {
        return candidates;
    };
    for entry in entries.flatten() {
        let dir = entry.path();
        let is_hidden = entry.file_name().to_string_lossy().starts_with('.');
        // .agents/skills is the store itself, not an agent's view of it.
        if !is_hidden || !dir.is_dir() || entry.file_name() == ".agents" {
            continue;
        }
        candidates.push(dir.join(suffix));
        if let Ok(subs) = fs::read_dir(&dir) {
            for sub in subs.flatten() {
                if sub.path().is_dir() {
                    candidates.push(sub.path().join(suffix));
                }
            }
        }
    }
    let mut seen = std::collections::HashSet::new();
    candidates
        .into_iter()
        .filter(|dir| dir.is_dir())
        .filter(|dir| fs::canonicalize(dir).is_ok_and(|real| seen.insert(real)))
        .collect()
}

fn agent_skill_dirs(root: &Path) -> Vec<PathBuf> {
    agent_dirs_with_suffix(root, "skills")
}

fn agent_disabled_skill_dirs(root: &Path) -> Vec<PathBuf> {
    agent_dirs_with_suffix(root, "skills-disabled")
}

/// Every symlink in an agent folder under `root` that resolves to `target`,
/// with its raw link text so it can be recreated byte for byte.
fn links_to(root: &Path, target: &Path) -> Vec<(PathBuf, PathBuf)> {
    let mut links = Vec::new();
    for dir in agent_skill_dirs(root) {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Ok(raw) = fs::read_link(&path) else {
                continue;
            };
            if fs::canonicalize(&path).is_ok_and(|real| real == target) {
                links.push((path, raw));
            }
        }
    }
    links
}

pub(super) fn collect_scope_links_to(
    scope: &SkillScope,
    target: &Path,
) -> Vec<(PathBuf, PathBuf)> {
    let Ok(real) = fs::canonicalize(target) else {
        return Vec::new();
    };
    links_to(scope.root(), &real)
}

/// Removes a file, symlink, or directory cleanly; checks `is_symlink()` first
/// so symlinked skills never delete their external target directory.
pub(super) fn remove_path(path: &Path) -> Result<(), String> {
    let meta = match path.symlink_metadata() {
        Ok(meta) => meta,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(format!("Failed to inspect {}: {e}", path.display())),
    };
    if meta.file_type().is_symlink() || meta.is_file() {
        fs::remove_file(path).map_err(|e| format!("Failed to remove {}: {e}", path.display()))
    } else if meta.is_dir() {
        fs::remove_dir_all(path).map_err(|e| format!("Failed to remove {}: {e}", path.display()))
    } else {
        Ok(())
    }
}

/// Removes `skill_name` from `skills` and `links` maps inside a lock file if present.
pub(super) fn remove_from_lock(
    lock_path: &Path,
    skill_name: &str,
    is_workspace: bool,
) -> Result<(), String> {
    if !lock_path.exists() {
        return Ok(());
    }
    let mut lock = read_lock(lock_path, is_workspace)?;
    let mut changed = false;
    if let Some(skills) = lock.get_mut("skills").and_then(Value::as_object_mut) {
        if skills.remove(skill_name).is_some() {
            changed = true;
        }
    }
    if let Some(links) = lock.get_mut("links").and_then(Value::as_object_mut) {
        if links.remove(skill_name).is_some() {
            changed = true;
        }
    }
    if changed {
        write_lock(lock_path, &lock)?;
    }
    Ok(())
}

/// Removes symlinks named `skill_name` inside `<agent>/skills-disabled` that
/// pointed to this scope's `.agents/skills/<name>` or `.agents/skills-disabled/<name>`.
/// Non-store real folders parked per-agent are left untouched.
pub(super) fn remove_parked_agent_links(scope: &SkillScope, skill_name: &str) {
    let active_suffix = Path::new(".agents/skills").join(skill_name);
    let disabled_suffix = Path::new(".agents/skills-disabled").join(skill_name);
    let active_real = fs::canonicalize(scope.skills_dir().join(skill_name)).ok();
    let disabled_real = fs::canonicalize(scope.disabled_dir().join(skill_name)).ok();

    for dir in agent_disabled_skill_dirs(scope.root()) {
        let path = dir.join(skill_name);
        let Ok(meta) = path.symlink_metadata() else {
            continue;
        };
        if !meta.file_type().is_symlink() {
            continue;
        }
        let points_to_store = fs::read_link(&path).is_ok_and(|raw| {
            raw.ends_with(&active_suffix) || raw.ends_with(&disabled_suffix)
        }) || fs::canonicalize(&path).is_ok_and(|real| {
            active_real.as_ref() == Some(&real) || disabled_real.as_ref() == Some(&real)
        });
        if points_to_store {
            let _ = fs::remove_file(&path);
        }
    }
}

/// Permanently removes a disabled store skill from `<scope>/.agents/skills-disabled`,
/// cleans lock entries (`skills` & `links`), and removes agent symlinks pointing to it.
pub(super) fn remove_disabled_skill(scope: &SkillScope, skill_name: &str) -> Result<(), String> {
    let disabled_entry = scope.disabled_dir().join(skill_name);
    if disabled_entry.symlink_metadata().is_err() {
        return Err(format!(
            "{skill_name} is not in {}",
            scope.disabled_dir().display()
        ));
    }
    remove_path(&disabled_entry)?;
    remove_from_lock(&scope.disabled_lock_path(), skill_name, false)?;
    remove_from_lock(&scope.lock_path(), skill_name, scope.is_workspace())?;
    remove_parked_agent_links(scope, skill_name);
    sweep_dangling_agent_links(scope, skill_name);
    Ok(())
}

/// Removes dangling symlinks named `skill_name` inside `scope`'s agent dirs
/// whose target pointed into `.agents/skills/<skill_name>`.
pub(super) fn sweep_dangling_agent_links(scope: &SkillScope, skill_name: &str) {
    let suffix = format!(".agents/skills/{skill_name}");
    for dir in agent_skill_dirs(scope.root()) {
        let path = dir.join(skill_name);
        let Ok(meta) = path.symlink_metadata() else {
            continue;
        };
        if !meta.file_type().is_symlink() || path.exists() {
            continue;
        }
        if let Ok(raw) = fs::read_link(&path) {
            let raw_str = raw.to_string_lossy();
            if raw_str.ends_with(&suffix) {
                let _ = fs::remove_file(&path);
            }
        }
    }
}

#[tauri::command]
pub async fn disable_skill(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    check_name(&skill_name)?;
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    disable_skill_in_scope(&scope, &skill_name)
}

fn disable_skill_in_scope(scope: &SkillScope, skill_name: &str) -> Result<(), String> {
    let src = scope.skills_dir().join(skill_name);
    let disabled_dir = scope.disabled_dir();
    let dst = disabled_dir.join(skill_name);

    let real = fs::canonicalize(&src)
        .map_err(|e| format!("{skill_name} is not in {}: {e}", src.display()))?;
    if dst.symlink_metadata().is_ok() {
        return Err(format!("{} already exists", dst.display()));
    }
    let links = links_to(scope.root(), &real);

    fs::create_dir_all(&disabled_dir).map_err(|e| e.to_string())?;
    fs::rename(&src, &dst).map_err(|e| format!("Failed to move {skill_name}: {e}"))?;

    // The folder is already aside; from here on a failure is reported but
    // `enable_skill` can still put everything back.
    let lock_path = scope.lock_path();
    let disabled_lock_path = scope.disabled_lock_path();
    let mut lock = read_lock(&lock_path, scope.is_workspace())?;
    let mut disabled_lock = read_lock(&disabled_lock_path, false)?;
    if let Some(entry) = skills_map(&mut lock)?.remove(skill_name) {
        skills_map(&mut disabled_lock)?.insert(skill_name.to_string(), entry);
        write_lock(&disabled_lock_path, &disabled_lock)?;
        write_lock(&lock_path, &lock)?;
    }

    let mut recorded = Vec::new();
    for (path, raw) in links {
        if fs::remove_file(&path).is_ok() {
            recorded.push(json!({ "path": path, "target": raw }));
        }
    }
    if !recorded.is_empty() {
        if !disabled_lock.get("links").is_some_and(Value::is_object) {
            disabled_lock["links"] = json!({});
        }
        disabled_lock["links"][skill_name] = Value::Array(recorded);
        write_lock(&disabled_lock_path, &disabled_lock)?;
    }
    Ok(())
}

#[tauri::command]
pub async fn enable_skill(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    check_name(&skill_name)?;
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    enable_skill_in_scope(&scope, &skill_name)
}

fn enable_skill_in_scope(scope: &SkillScope, skill_name: &str) -> Result<(), String> {
    let disabled_dir = scope.disabled_dir();
    let src = disabled_dir.join(skill_name);
    let dst = scope.skills_dir().join(skill_name);

    let was_disabled = src.symlink_metadata().is_ok();
    let mut failed = Vec::new();
    if was_disabled {
        if dst.symlink_metadata().is_ok() {
            return Err(format!(
                "{} already exists (reinstalled while disabled?)",
                dst.display()
            ));
        }
        fs::create_dir_all(scope.skills_dir()).map_err(|e| e.to_string())?;
        fs::rename(&src, &dst).map_err(|e| format!("Failed to move {skill_name}: {e}"))?;

        let lock_path = scope.lock_path();
        let disabled_lock_path = scope.disabled_lock_path();
        let mut lock = read_lock(&lock_path, scope.is_workspace())?;
        let mut disabled_lock = read_lock(&disabled_lock_path, false)?;
        let links = disabled_lock
            .get_mut("links")
            .and_then(Value::as_object_mut)
            .and_then(|links| links.remove(skill_name));
        if let Some(entry) = skills_map(&mut disabled_lock)?.remove(skill_name) {
            skills_map(&mut lock)?.insert(skill_name.to_string(), entry);
            write_lock(&lock_path, &lock)?;
        }
        write_lock(&disabled_lock_path, &disabled_lock)?;

        for link in links.as_ref().and_then(Value::as_array).into_iter().flatten() {
            let (Some(path), Some(target)) = (
                link.get("path").and_then(Value::as_str),
                link.get("target").and_then(Value::as_str),
            ) else {
                continue;
            };
            let path = Path::new(path);
            if path.symlink_metadata().is_ok() {
                continue; // something already sits there; leave it alone
            }
            if std::os::unix::fs::symlink(target, path).is_err() {
                failed.push(path.display().to_string());
            }
        }
    }

    let unparked = super::agent_toggle::unpark_all_agents(scope, skill_name)?;
    if !was_disabled && unparked == 0 {
        return Err(format!("{skill_name} is not disabled"));
    }
    if failed.is_empty() {
        Ok(())
    } else {
        Err(format!("Enabled, but could not relink: {}", failed.join(", ")))
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DisabledSkill {
    name: String,
    path: String,
    source: Option<String>,
    installed_at: Option<String>,
    updated_at: Option<String>,
}

#[tauri::command]
pub async fn list_disabled_skills(
    workspace_path: Option<String>,
) -> Result<Vec<DisabledSkill>, String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    list_disabled_skills_in_scope(&scope)
}

fn list_disabled_skills_in_scope(scope: &SkillScope) -> Result<Vec<DisabledSkill>, String> {
    let disabled_dir = scope.disabled_dir();
    let Ok(entries) = fs::read_dir(&disabled_dir) else {
        return Ok(Vec::new());
    };
    let lock = read_lock(&disabled_dir.join(LOCK_FILE), false)?;
    let field = |name: &str, key: &str| {
        lock.get("skills")
            .and_then(|skills| skills.get(name))
            .and_then(|entry| entry.get(key))
            .and_then(Value::as_str)
            .map(str::to_string)
    };
    let mut skills: Vec<DisabledSkill> = entries
        .flatten()
        .filter(|entry| entry.path().is_dir())
        .filter_map(|entry| {
            let name = entry.file_name().to_str()?.to_string();
            if name.starts_with('.') {
                return None;
            }
            Some(DisabledSkill {
                source: field(&name, "source"),
                installed_at: field(&name, "installedAt"),
                updated_at: field(&name, "updatedAt"),
                path: entry.path().display().to_string(),
                name,
            })
        })
        .collect();
    skills.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(skills)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_names_that_are_not_one_segment() {
        for bad in ["", ".", "..", "../x", "a/b", ".skill-lock.json"] {
            assert!(check_name(bad).is_err(), "{bad:?} should be rejected");
        }
        assert!(check_name("grill-with-docs").is_ok());
    }

    #[test]
    fn disable_then_enable_round_trips_folder_lock_and_links() {
        let _home_guard = crate::features::skills::TEST_HOME.lock().unwrap();
        use std::os::unix::fs::symlink;
        let home = std::env::temp_dir().join(format!("atelier-disable-{}", std::process::id()));
        let _ = fs::remove_dir_all(&home);
        let agents = home.join(".agents");
        fs::create_dir_all(agents.join("skills/alpha")).unwrap();
        fs::write(agents.join("skills/alpha/SKILL.md"), "x").unwrap();
        fs::write(
            agents.join(LOCK_FILE),
            r#"{"version":3,"skills":{"zeta":{"source":"z"},"alpha":{"source":"me/skills"}}}"#,
        )
        .unwrap();
        fs::create_dir_all(home.join(".claude/skills")).unwrap();
        fs::create_dir_all(home.join(".gemini/config/skills")).unwrap();
        symlink("../../.agents/skills/alpha", home.join(".claude/skills/alpha")).unwrap();
        symlink("../../../.agents/skills/alpha", home.join(".gemini/config/skills/alpha")).unwrap();
        // A folder that is itself a link to another must not be visited twice.
        symlink(home.join(".gemini/config/skills"), home.join(".gemini/antigravity")).unwrap();
        std::env::set_var("HOME", &home);
        use tauri::async_runtime::block_on as run;

        run(disable_skill("alpha".into(), None)).unwrap();
        assert!(!agents.join("skills/alpha").exists());
        assert!(agents.join("skills-disabled/alpha/SKILL.md").exists());
        assert!(home.join(".claude/skills/alpha").symlink_metadata().is_err());
        assert!(home.join(".gemini/config/skills/alpha").symlink_metadata().is_err());
        let lock = read_lock(&agents.join(LOCK_FILE), false).unwrap();
        assert!(lock["skills"].get("alpha").is_none());
        assert_eq!(lock["skills"]["zeta"]["source"], "z");
        let listed = run(list_disabled_skills(None)).unwrap();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].source.as_deref(), Some("me/skills"));
        assert!(run(disable_skill("alpha".into(), None)).is_err());

        run(enable_skill("alpha".into(), None)).unwrap();
        assert!(agents.join("skills/alpha/SKILL.md").exists());
        assert!(home.join(".claude/skills/alpha/SKILL.md").exists());
        assert!(home.join(".gemini/config/skills/alpha/SKILL.md").exists());
        let lock = read_lock(&agents.join(LOCK_FILE), false).unwrap();
        assert_eq!(lock["skills"]["alpha"]["source"], "me/skills");
        // Key order survives, so the skills CLI's file does not churn.
        let keys: Vec<_> = lock["skills"].as_object().unwrap().keys().cloned().collect();
        assert_eq!(keys, ["zeta", "alpha"]);
        assert!(run(list_disabled_skills(None)).unwrap().is_empty());

        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn enable_skill_also_unparks_per_agent_disabled_entries() {
        let _home_guard = crate::features::skills::TEST_HOME.lock().unwrap();
        use std::os::unix::fs::symlink;
        use tauri::async_runtime::block_on as run;
        let home = std::env::temp_dir().join(format!("atelier-unpark-{}", std::process::id()));
        let _ = fs::remove_dir_all(&home);
        let agents = home.join(".agents");
        fs::create_dir_all(agents.join("skills")).unwrap();
        fs::create_dir_all(agents.join("skills-disabled/alpha")).unwrap();
        fs::write(agents.join("skills-disabled/alpha/SKILL.md"), "alpha").unwrap();
        fs::write(
            agents.join("skills-disabled").join(LOCK_FILE),
            r#"{"version":3,"skills":{"alpha":{"source":"me/skills"}},"links":{}}"#,
        )
        .unwrap();
        fs::create_dir_all(home.join(".claude/skills")).unwrap();
        fs::create_dir_all(home.join(".claude/skills-disabled/alpha")).unwrap();
        fs::create_dir_all(home.join(".gemini/config/skills")).unwrap();
        fs::create_dir_all(home.join(".gemini/config/skills-disabled/alpha")).unwrap();
        fs::create_dir_all(home.join(".gemini/antigravity")).unwrap();
        symlink(
            home.join(".gemini/config/skills"),
            home.join(".gemini/antigravity/skills"),
        )
        .unwrap();

        fs::create_dir_all(agents.join("skills/beta")).unwrap();
        fs::write(agents.join("skills/beta/SKILL.md"), "beta").unwrap();
        fs::create_dir_all(home.join(".claude/skills-disabled/beta")).unwrap();
        symlink("../../../.agents/skills/beta", home.join(".gemini/config/skills/beta")).unwrap();
        std::env::set_var("HOME", &home);

        run(enable_skill("alpha".into(), None)).unwrap();
        assert!(agents.join("skills/alpha/SKILL.md").exists());
        assert!(home.join(".claude/skills/alpha").is_dir());
        assert!(home.join(".gemini/config/skills/alpha").is_dir());
        assert!(home.join(".claude/skills-disabled/alpha").symlink_metadata().is_err());
        assert!(home.join(".gemini/config/skills-disabled/alpha").symlink_metadata().is_err());

        run(enable_skill("beta".into(), None)).unwrap();
        assert!(home.join(".claude/skills/beta").is_dir());
        assert!(home.join(".claude/skills-disabled/beta").symlink_metadata().is_err());
        assert!(home.join(".gemini/config/skills/beta").symlink_metadata().is_ok());

        assert!(run(enable_skill("beta".into(), None)).is_err());

        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn workspace_disable_then_enable_uses_project_lock_and_links() {
        use std::os::unix::fs::symlink;
        let base = std::env::temp_dir().join(format!("atelier-ws-disable-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let home = base.join("home");
        let ws = base.join("ws");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(ws.join(".agents/skills/tdd")).unwrap();
        fs::write(ws.join(".agents/skills/tdd/SKILL.md"), "tdd").unwrap();
        fs::write(
            ws.join("skills-lock.json"),
            r#"{"version":1,"skills":{"tdd":{"source":"mattpocock/skills","computedHash":"abc"}}}"#,
        )
        .unwrap();
        fs::create_dir_all(ws.join(".claude/skills")).unwrap();
        symlink("../../.agents/skills/tdd", ws.join(".claude/skills/tdd")).unwrap();
        let canon_ws = fs::canonicalize(&ws).unwrap();
        let scope = SkillScope::Workspace(canon_ws.clone());

        disable_skill_in_scope(&scope, "tdd").unwrap();
        assert!(!canon_ws.join(".agents/skills/tdd").exists());
        assert!(canon_ws.join(".agents/skills-disabled/tdd/SKILL.md").exists());
        assert!(canon_ws.join(".claude/skills/tdd").symlink_metadata().is_err());
        let lock = read_lock(&canon_ws.join("skills-lock.json"), true).unwrap();
        assert!(lock["skills"].get("tdd").is_none());
        let disabled = list_disabled_skills_in_scope(&scope).unwrap();
        assert_eq!(disabled.len(), 1);
        assert_eq!(disabled[0].name, "tdd");
        assert_eq!(disabled[0].source.as_deref(), Some("mattpocock/skills"));

        enable_skill_in_scope(&scope, "tdd").unwrap();
        assert!(canon_ws.join(".agents/skills/tdd/SKILL.md").exists());
        assert!(canon_ws.join(".claude/skills/tdd/SKILL.md").exists());
        let lock = read_lock(&canon_ws.join("skills-lock.json"), true).unwrap();
        assert_eq!(lock["skills"]["tdd"]["computedHash"], "abc");
        assert!(list_disabled_skills_in_scope(&scope).unwrap().is_empty());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn remove_disabled_skill_cleans_folder_locks_and_parked_agent_links() {
        use std::os::unix::fs::symlink;
        let base = std::env::temp_dir().join(format!("atelier-rm-disabled-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let ws = base.join("ws");
        fs::create_dir_all(ws.join(".agents/skills-disabled/caveman")).unwrap();
        fs::write(ws.join(".agents/skills-disabled/caveman/SKILL.md"), "caveman").unwrap();
        fs::create_dir_all(ws.join(".agents/skills-disabled/other")).unwrap();
        fs::write(ws.join(".agents/skills-disabled/other/SKILL.md"), "other").unwrap();
        fs::write(
            ws.join(".agents/skills-disabled").join(LOCK_FILE),
            serde_json::to_string_pretty(&json!({
                "version": 3,
                "skills": {
                    "caveman": { "source": "JuliusBrussee/caveman" },
                    "other": { "source": "someone/other" }
                },
                "links": {
                    "caveman": [{ "path": ws.join(".claude/skills/caveman"), "target": "../../.agents/skills/caveman" }],
                    "other": [{ "path": ws.join(".claude/skills/other"), "target": "../../.agents/skills/other" }]
                }
            }))
            .unwrap(),
        )
        .unwrap();
        fs::create_dir_all(ws.join(".claude/skills-disabled")).unwrap();
        symlink(
            "../../.agents/skills/caveman",
            ws.join(".claude/skills-disabled/caveman"),
        )
        .unwrap();
        // A non-store real folder parked in .claude/skills-disabled must not be removed.
        fs::create_dir_all(ws.join(".claude/skills-disabled/caveman-real")).unwrap();

        let canon_ws = fs::canonicalize(&ws).unwrap();
        let scope = SkillScope::Workspace(canon_ws.clone());
        remove_disabled_skill(&scope, "caveman").unwrap();

        assert!(canon_ws.join(".agents/skills-disabled/caveman").symlink_metadata().is_err());
        assert!(canon_ws.join(".agents/skills-disabled/other/SKILL.md").exists());
        assert!(canon_ws.join(".claude/skills-disabled/caveman").symlink_metadata().is_err());
        assert!(canon_ws.join(".claude/skills-disabled/caveman-real").is_dir());
        let lock = read_lock(&canon_ws.join(".agents/skills-disabled").join(LOCK_FILE), false).unwrap();
        assert!(lock["skills"].get("caveman").is_none());
        assert!(lock["links"].get("caveman").is_none());
        assert!(lock["skills"].get("other").is_some());
        assert!(lock["links"].get("other").is_some());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn remove_disabled_skill_on_symlink_keeps_external_target() {
        use std::os::unix::fs::symlink;
        let base = std::env::temp_dir().join(format!("atelier-rm-link-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let ws = base.join("ws");
        let ext = base.join("external/pstack-skill");
        fs::create_dir_all(&ext).unwrap();
        fs::write(ext.join("SKILL.md"), "keep me").unwrap();
        fs::create_dir_all(ws.join(".agents/skills-disabled")).unwrap();
        symlink(&ext, ws.join(".agents/skills-disabled/pstack-skill")).unwrap();

        let canon_ws = fs::canonicalize(&ws).unwrap();
        let scope = SkillScope::Workspace(canon_ws.clone());
        remove_disabled_skill(&scope, "pstack-skill").unwrap();

        assert!(canon_ws.join(".agents/skills-disabled/pstack-skill").symlink_metadata().is_err());
        assert!(ext.join("SKILL.md").exists());

        let _ = fs::remove_dir_all(&base);
    }
}
