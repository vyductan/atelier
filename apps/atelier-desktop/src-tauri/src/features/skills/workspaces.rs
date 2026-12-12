//! Multi-workspace (Home Repo) scope resolution, workspace registry, and
//! moving skills between Global (~) and registered project workspaces.

use std::collections::HashSet;
use std::fs;
use std::path::{Component, Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

const REGISTRY_FILE: &str = "skill-workspaces.json";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SkillScope {
    Global(PathBuf),
    Workspace(PathBuf),
}

impl SkillScope {
    pub fn home_dir() -> Result<PathBuf, String> {
        std::env::var("HOME")
            .map(PathBuf::from)
            .map_err(|_| "HOME is not set".to_string())
    }

    pub fn resolve(workspace_path: Option<&str>) -> Result<Self, String> {
        let home = Self::home_dir()?;
        Self::resolve_with_home(workspace_path, home)
    }

    pub fn resolve_with_home(workspace_path: Option<&str>, home: PathBuf) -> Result<Self, String> {
        let Some(raw) = workspace_path.map(str::trim).filter(|s| !s.is_empty()) else {
            return Ok(Self::Global(home));
        };
        let candidate = Path::new(raw);
        if candidate
            .components()
            .any(|c| matches!(c, Component::ParentDir))
        {
            return Err(format!("Invalid workspace path: {raw:?}"));
        }
        if !candidate.is_dir() {
            return Err(format!("Workspace directory does not exist: {raw}"));
        }
        let canon = fs::canonicalize(candidate)
            .map_err(|e| format!("Cannot resolve workspace {raw}: {e}"))?;
        let canon_home = fs::canonicalize(&home).unwrap_or_else(|_| home.clone());
        if canon == canon_home {
            Ok(Self::Global(home))
        } else {
            Ok(Self::Workspace(canon))
        }
    }

    pub fn root(&self) -> &Path {
        match self {
            Self::Global(home) | Self::Workspace(home) => home,
        }
    }

    pub fn is_workspace(&self) -> bool {
        matches!(self, Self::Workspace(_))
    }

    pub fn agents_dir(&self) -> PathBuf {
        self.root().join(".agents")
    }

    pub fn skills_dir(&self) -> PathBuf {
        self.agents_dir().join("skills")
    }

    pub fn disabled_dir(&self) -> PathBuf {
        self.agents_dir().join("skills-disabled")
    }

    pub fn lock_path(&self) -> PathBuf {
        match self {
            Self::Global(home) => home.join(".agents/.skill-lock.json"),
            Self::Workspace(ws) => ws.join("skills-lock.json"),
        }
    }

    pub fn disabled_lock_path(&self) -> PathBuf {
        self.disabled_dir().join(".skill-lock.json")
    }

    pub fn changes_store_dir(&self, home: &Path) -> PathBuf {
        match self {
            Self::Global(_) => home.join(".atelier/skills"),
            Self::Workspace(ws) => home
                .join(".atelier/skills/workspaces")
                .join(workspace_slug(ws)),
        }
    }

    pub fn as_workspace_path(&self) -> Option<&Path> {
        match self {
            Self::Global(_) => None,
            Self::Workspace(ws) => Some(ws),
        }
    }
}

pub fn workspace_slug(path: &Path) -> String {
    let base = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("workspace");
    let sanitized: String = base
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '-' | '_') {
                c.to_ascii_lowercase()
            } else {
                '-'
            }
        })
        .collect();
    let sanitized = sanitized.trim_matches('-');
    let prefix = if sanitized.is_empty() {
        "workspace"
    } else {
        sanitized
    };
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in path.to_string_lossy().as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x100000001b3);
    }
    let short = (hash ^ (hash >> 32)) as u32;
    format!("{prefix}-{short:08x}")
}

pub fn shorten_home(path: &Path, home: &Path) -> String {
    let canonical_home = fs::canonicalize(home).ok();
    let rel = path
        .strip_prefix(home)
        .ok()
        .or_else(|| canonical_home.as_ref().and_then(|ch| path.strip_prefix(ch).ok()));
    match rel {
        Some(r) if r.as_os_str().is_empty() => "~".to_string(),
        Some(r) => format!("~/{}", r.display()),
        None => path.display().to_string(),
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct StoredWorkspace {
    id: String,
    name: String,
    path: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct RegistryFile {
    version: u32,
    workspaces: Vec<StoredWorkspace>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SkillWorkspace {
    pub id: String,
    pub name: String,
    pub path: String,
    pub display_path: String,
    pub exists: bool,
}

fn registry_path(home: &Path) -> PathBuf {
    home.join(".atelier").join(REGISTRY_FILE)
}

fn read_registry(home: &Path) -> Result<Option<RegistryFile>, String> {
    let path = registry_path(home);
    match fs::read_to_string(&path) {
        Ok(text) => {
            let parsed: RegistryFile = serde_json::from_str(&text)
                .map_err(|e| format!("Failed to parse {}: {e}", path.display()))?;
            Ok(Some(parsed))
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("Failed to read {}: {e}", path.display())),
    }
}

fn write_registry(home: &Path, registry: &RegistryFile) -> Result<(), String> {
    let path = registry_path(home);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(registry).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.atelier-tmp");
    fs::write(&tmp, text + "\n")
        .and_then(|()| fs::rename(&tmp, &path))
        .map_err(|e| format!("Failed to write {}: {e}", path.display()))
}

fn has_non_hidden_skill_entries(dir: &Path) -> bool {
    let Ok(entries) = fs::read_dir(dir) else {
        return false;
    };
    entries.flatten().any(|entry| {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            return false;
        };
        !name.starts_with('.')
    })
}

fn has_non_empty_skills_lock(dir: &Path) -> bool {
    let Ok(text) = fs::read_to_string(dir.join("skills-lock.json")) else {
        return false;
    };
    let Ok(json) = serde_json::from_str::<Value>(&text) else {
        return false;
    };
    json.get("skills")
        .and_then(Value::as_object)
        .is_some_and(|skills| !skills.is_empty())
}

fn qualifies_as_workspace(dir: &Path) -> bool {
    has_non_hidden_skill_entries(&dir.join(".agents/skills")) || has_non_empty_skills_lock(dir)
}

const SKIP_DISCOVERY_DIRS: &[&str] = &[
    "node_modules",
    ".git",
    ".worktrees",
    "apps",
    "packages",
    "database",
    "deprecated",
    "refs",
    "dist",
    "build",
];

fn scan_developer_dir(dir: &Path, depth: usize, out: &mut Vec<StoredWorkspace>) {
    if depth > 2 {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut children: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    children.sort();

    for child in children {
        let Some(name) = child.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if name.starts_with('.') || SKIP_DISCOVERY_DIRS.contains(&name) {
            continue;
        }
        let Ok(meta) = child.symlink_metadata() else {
            continue;
        };
        if meta.file_type().is_symlink() || !meta.is_dir() {
            continue;
        }
        if qualifies_as_workspace(&child) {
            let canon = fs::canonicalize(&child).unwrap_or_else(|_| child.clone());
            out.push(StoredWorkspace {
                id: workspace_slug(&canon),
                name: name.to_string(),
                path: canon.display().to_string(),
            });
        } else if depth < 2 {
            scan_developer_dir(&child, depth + 1, out);
        }
    }
}

fn discover_default_workspaces(home: &Path) -> Vec<StoredWorkspace> {
    let dev = home.join("Developer");
    if !dev.is_dir() {
        return Vec::new();
    }
    let mut found = Vec::new();
    scan_developer_dir(&dev, 1, &mut found);
    let mut seen = HashSet::new();
    found.retain(|w| seen.insert(w.path.clone()));
    found.sort_by(|a, b| a.name.cmp(&b.name).then_with(|| a.path.cmp(&b.path)));
    found
}

fn to_dto(stored: &StoredWorkspace, home: &Path) -> SkillWorkspace {
    let p = Path::new(&stored.path);
    SkillWorkspace {
        id: stored.id.clone(),
        name: stored.name.clone(),
        path: stored.path.clone(),
        display_path: shorten_home(p, home),
        exists: p.is_dir(),
    }
}

fn load_or_init_registry(home: &Path) -> Result<RegistryFile, String> {
    if let Some(existing) = read_registry(home)? {
        return Ok(existing);
    }
    let discovered = discover_default_workspaces(home);
    let registry = RegistryFile {
        version: 1,
        workspaces: discovered,
    };
    write_registry(home, &registry)?;
    Ok(registry)
}

pub fn list_skill_workspaces_in(home: &Path) -> Result<Vec<SkillWorkspace>, String> {
    let registry = load_or_init_registry(home)?;
    Ok(registry
        .workspaces
        .iter()
        .map(|w| to_dto(w, home))
        .collect())
}

pub fn add_skill_workspace_in(
    home: &Path,
    path: &str,
    name: Option<&str>,
) -> Result<SkillWorkspace, String> {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return Err("Workspace path cannot be empty".to_string());
    }
    let candidate = Path::new(trimmed);
    if candidate
        .components()
        .any(|c| matches!(c, Component::ParentDir))
    {
        return Err(format!("Invalid workspace path: {trimmed:?}"));
    }
    if !candidate.is_dir() {
        return Err(format!("Directory does not exist: {trimmed}"));
    }
    let canon = fs::canonicalize(candidate)
        .map_err(|e| format!("Cannot resolve workspace {trimmed}: {e}"))?;
    let canon_home = fs::canonicalize(home).unwrap_or_else(|_| home.to_path_buf());
    if canon == canon_home {
        return Err("Home directory is already managed as Global scope".to_string());
    }

    let mut registry = load_or_init_registry(home)?;
    let custom_name = name.map(str::trim).filter(|s| !s.is_empty());

    if let Some(existing) = registry.workspaces.iter_mut().find(|w| {
        fs::canonicalize(&w.path).ok().as_deref() == Some(canon.as_path())
            || Path::new(&w.path) == canon
    }) {
        if let Some(new_name) = custom_name {
            existing.name = new_name.to_string();
            let dto = to_dto(existing, home);
            write_registry(home, &registry)?;
            return Ok(dto);
        }
        return Ok(to_dto(existing, home));
    }

    let default_name = canon
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("workspace")
        .to_string();
    let stored = StoredWorkspace {
        id: workspace_slug(&canon),
        name: custom_name.map(str::to_string).unwrap_or(default_name),
        path: canon.display().to_string(),
    };
    let dto = to_dto(&stored, home);
    registry.workspaces.push(stored);
    write_registry(home, &registry)?;
    Ok(dto)
}

pub fn remove_skill_workspace_in(home: &Path, path: &str) -> Result<(), String> {
    let Some(mut registry) = read_registry(home)? else {
        return Ok(());
    };
    let target_canon = fs::canonicalize(path).ok();
    let before = registry.workspaces.len();
    registry.workspaces.retain(|w| {
        if w.path == path {
            return false;
        }
        if let Some(ref tc) = target_canon {
            if fs::canonicalize(&w.path).ok().as_ref() == Some(tc) {
                return false;
            }
        }
        true
    });
    if registry.workspaces.len() != before {
        write_registry(home, &registry)?;
    }
    Ok(())
}

/// Canonical paths of currently existing registered workspaces, without writing
/// or auto-discovering the registry file.
pub fn registered_workspace_paths(home: &Path) -> Vec<PathBuf> {
    let Ok(Some(registry)) = read_registry(home) else {
        return Vec::new();
    };
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for entry in registry.workspaces {
        if let Ok(canon) = fs::canonicalize(&entry.path) {
            if canon.is_dir() && seen.insert(canon.clone()) {
                out.push(canon);
            }
        }
    }
    out
}

#[tauri::command]
pub async fn list_skill_workspaces() -> Result<Vec<SkillWorkspace>, String> {
    let home = SkillScope::home_dir()?;
    tokio::task::spawn_blocking(move || list_skill_workspaces_in(&home))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn add_skill_workspace(
    path: String,
    name: Option<String>,
) -> Result<SkillWorkspace, String> {
    let home = SkillScope::home_dir()?;
    tokio::task::spawn_blocking(move || add_skill_workspace_in(&home, &path, name.as_deref()))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn remove_skill_workspace(path: String) -> Result<(), String> {
    let home = SkillScope::home_dir()?;
    tokio::task::spawn_blocking(move || remove_skill_workspace_in(&home, &path))
        .await
        .map_err(|e| e.to_string())?
}

fn lock_skill_source(lock_path: &Path, skill_name: &str) -> Option<String> {
    let text = fs::read_to_string(lock_path).ok()?;
    let json: Value = serde_json::from_str(&text).ok()?;
    json.get("skills")?
        .get(skill_name)?
        .get("source")?
        .as_str()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

fn copy_dir_recursive(src: &Path, dst: &Path) -> Result<(), String> {
    fs::create_dir_all(dst).map_err(|e| e.to_string())?;
    for entry in fs::read_dir(src).map_err(|e| e.to_string())?.flatten() {
        let entry_path = entry.path();
        let meta = entry_path.symlink_metadata().map_err(|e| e.to_string())?;
        let target = dst.join(entry.file_name());
        if meta.file_type().is_symlink() {
            let raw = fs::read_link(&entry_path).map_err(|e| e.to_string())?;
            std::os::unix::fs::symlink(raw, &target).map_err(|e| e.to_string())?;
        } else if meta.is_dir() {
            copy_dir_recursive(&entry_path, &target)?;
        } else if meta.is_file() {
            fs::copy(&entry_path, &target).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

fn copy_skill_entry(from_path: &Path, to_path: &Path) -> Result<(), String> {
    if let Some(parent) = to_path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let meta = from_path
        .symlink_metadata()
        .map_err(|e| format!("Cannot inspect {}: {e}", from_path.display()))?;
    if meta.file_type().is_symlink() {
        let raw = fs::read_link(from_path).map_err(|e| e.to_string())?;
        let resolved = if raw.is_relative() {
            from_path.parent().map_or_else(|| raw.clone(), |p| p.join(&raw))
        } else {
            raw
        };
        let target = fs::canonicalize(&resolved).unwrap_or(resolved);
        std::os::unix::fs::symlink(target, to_path)
            .map_err(|e| format!("Failed to link {}: {e}", to_path.display()))
    } else if meta.is_dir() {
        copy_dir_recursive(from_path, to_path)
    } else {
        Err(format!("{} is not a skill folder or symlink", from_path.display()))
    }
}

fn create_agent_symlink_if_absent(link_path: &Path, target: &str) {
    if link_path.symlink_metadata().is_ok() {
        return;
    }
    if let Some(parent) = link_path.parent() {
        if fs::create_dir_all(parent).is_err() {
            return;
        }
    }
    let _ = std::os::unix::fs::symlink(target, link_path);
}

fn link_untracked_agents(scope: &SkillScope, skill_name: &str) {
    let root = scope.root();
    if scope.is_workspace() {
        create_agent_symlink_if_absent(
            &root.join(".claude/skills").join(skill_name),
            &format!("../../.agents/skills/{skill_name}"),
        );
        return;
    }
    if root.join(".claude").is_dir() {
        create_agent_symlink_if_absent(
            &root.join(".claude/skills").join(skill_name),
            &format!("../../.agents/skills/{skill_name}"),
        );
    }
    if root.join(".gemini/config/skills").is_dir() {
        create_agent_symlink_if_absent(
            &root.join(".gemini/config/skills").join(skill_name),
            &format!("../../../.agents/skills/{skill_name}"),
        );
    }
    if root.join(".codex/skills").is_dir() {
        create_agent_symlink_if_absent(
            &root.join(".codex/skills").join(skill_name),
            &format!("../../.agents/skills/{skill_name}"),
        );
    }
}

fn remove_skill_entry(path: &Path) -> Result<(), String> {
    let Ok(meta) = path.symlink_metadata() else {
        return Ok(());
    };
    if meta.file_type().is_symlink() || meta.is_file() {
        fs::remove_file(path).map_err(|e| format!("Failed to remove {}: {e}", path.display()))
    } else if meta.is_dir() {
        fs::remove_dir_all(path).map_err(|e| format!("Failed to remove {}: {e}", path.display()))
    } else {
        Ok(())
    }
}

fn command_error(output: &std::process::Output) -> String {
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stdout = String::from_utf8_lossy(&output.stdout);
    let msg = if stderr.trim().is_empty() {
        stdout
    } else {
        stderr
    };
    msg.trim().to_string()
}

pub fn move_skill_between_scopes(
    skill_name: &str,
    from_scope: &SkillScope,
    to_scope: &SkillScope,
) -> Result<(), String> {
    super::disable::check_name(skill_name)?;
    if from_scope == to_scope {
        return Err("Source and destination scopes are the same".to_string());
    }
    let from_path = from_scope.skills_dir().join(skill_name);
    let to_path = to_scope.skills_dir().join(skill_name);

    if from_path.symlink_metadata().is_err() {
        return Err(format!(
            "{skill_name} is not in {}",
            from_scope.skills_dir().display()
        ));
    }
    if to_path.symlink_metadata().is_ok() {
        return Err(format!(
            "{skill_name} already exists in {}",
            to_scope.skills_dir().display()
        ));
    }

    let tracked_source = lock_skill_source(&from_scope.lock_path(), skill_name);
    if let Some(source) = tracked_source {
        let mut add_args = vec!["dlx", "skills", "add", &source, "--skill", skill_name];
        let add_cwd = match to_scope {
            SkillScope::Global(_) => {
                add_args.extend(["--global", "--yes"]);
                None
            }
            SkillScope::Workspace(ws) => {
                add_args.extend([
                    "--agent",
                    "claude-code",
                    "codex",
                    "antigravity",
                    "--yes",
                ]);
                Some(ws.as_path())
            }
        };
        let add_output = super::commands::run_pnpm_in(&add_args, add_cwd)
            .map_err(|e| format!("Failed to run pnpm dlx skills add: {e}"))?;
        if !add_output.status.success() {
            return Err(command_error(&add_output));
        }
        if to_path.symlink_metadata().is_err() {
            return Err(format!(
                "Installed {skill_name}, but {} was not created",
                to_path.display()
            ));
        }

        // Snapshot matching agent symlinks before `skills rm` removes `from_path`
        // (canonicalize stops working once `from_path` is deleted).
        let links = super::disable::collect_scope_links_to(from_scope, &from_path);
        let mut rm_args = vec!["dlx", "skills", "rm", skill_name];
        let rm_cwd = match from_scope {
            SkillScope::Global(_) => {
                rm_args.extend(["--global", "--yes"]);
                None
            }
            SkillScope::Workspace(ws) => {
                rm_args.push("--yes");
                Some(ws.as_path())
            }
        };
        let rm_output = super::commands::run_pnpm_in(&rm_args, rm_cwd)
            .map_err(|e| format!("Failed to run pnpm dlx skills rm: {e}"))?;
        if !rm_output.status.success() {
            return Err(format!(
                "Installed {skill_name} in destination, but failed to remove from source: {}",
                command_error(&rm_output)
            ));
        }
        for (link_path, _) in links {
            let _ = fs::remove_file(link_path);
        }
        super::disable::sweep_dangling_agent_links(from_scope, skill_name);
        return Ok(());
    }

    // Untracked skill: copy folder or symlink first, link destination agents,
    // then remove source symlinks + folder.
    let links = super::disable::collect_scope_links_to(from_scope, &from_path);
    copy_skill_entry(&from_path, &to_path)?;
    link_untracked_agents(to_scope, skill_name);
    for (link_path, _) in links {
        let _ = fs::remove_file(link_path);
    }
    super::disable::sweep_dangling_agent_links(from_scope, skill_name);
    remove_skill_entry(&from_path)?;
    Ok(())
}

#[tauri::command]
pub async fn move_skill_scope(
    skill_name: String,
    from_workspace: Option<String>,
    to_workspace: Option<String>,
) -> Result<(), String> {
    let from_scope = SkillScope::resolve(from_workspace.as_deref())?;
    let to_scope = SkillScope::resolve(to_workspace.as_deref())?;
    tokio::task::spawn_blocking(move || move_skill_between_scopes(&skill_name, &from_scope, &to_scope))
        .await
        .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("atelier-ws-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn resolves_scope_paths_and_shortens_home() {
        let base = temp_dir("scope");
        let home = base.join("home");
        let ws = home.join("Developer/my-repo");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(&ws).unwrap();
        let canon_home = fs::canonicalize(&home).unwrap();
        let canon_ws = fs::canonicalize(&ws).unwrap();

        let g = SkillScope::resolve_with_home(None, home.clone()).unwrap();
        assert_eq!(g, SkillScope::Global(home.clone()));
        assert_eq!(g.lock_path(), home.join(".agents/.skill-lock.json"));
        assert_eq!(g.changes_store_dir(&home), home.join(".atelier/skills"));

        // Passing HOME itself collapses back to Global.
        let g_via_path =
            SkillScope::resolve_with_home(Some(home.to_str().unwrap()), home.clone()).unwrap();
        assert_eq!(g_via_path, SkillScope::Global(home.clone()));

        let w = SkillScope::resolve_with_home(Some(ws.to_str().unwrap()), home.clone()).unwrap();
        assert_eq!(w, SkillScope::Workspace(canon_ws.clone()));
        assert_eq!(w.lock_path(), canon_ws.join("skills-lock.json"));
        assert_eq!(w.skills_dir(), canon_ws.join(".agents/skills"));
        let store = w.changes_store_dir(&home);
        assert_eq!(store.parent(), Some(home.join(".atelier/skills/workspaces").as_path()));
        assert!(store
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n.starts_with("my-repo-")));

        assert_eq!(shorten_home(&canon_ws, &home), "~/Developer/my-repo");
        assert_eq!(shorten_home(&canon_home, &home), "~");
        assert!(SkillScope::resolve_with_home(Some("../escape"), home).is_err());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn discovers_workspaces_only_on_first_run_and_skips_nested_children() {
        let base = temp_dir("discover");
        let home = base.join("home");
        // Depth 1 qualifying repo + nested child that must NOT be descended into
        let gbots = home.join("Developer/g-bots");
        fs::create_dir_all(gbots.join(".agents/skills/pstack")).unwrap();
        fs::create_dir_all(gbots.join("bl3q/.agents/skills/verify")).unwrap();
        // Depth 2 qualifying repo inside non-qualifying parent
        fs::create_dir_all(home.join("Developer/QBase/nlabs/.agents/skills/tdd")).unwrap();
        // Empty .agents/skills + empty skills-lock.json should be ignored
        let empty = home.join("Developer/empty-repo");
        fs::create_dir_all(empty.join(".agents/skills")).unwrap();
        fs::write(empty.join("skills-lock.json"), r#"{"version":1,"skills":{}}"#).unwrap();
        // Ignored folders
        fs::create_dir_all(home.join("Developer/apps/nested/.agents/skills/x")).unwrap();
        fs::create_dir_all(home.join("Developer/node_modules/pkg/.agents/skills/x")).unwrap();

        let listed = list_skill_workspaces_in(&home).unwrap();
        let names: Vec<_> = listed.iter().map(|w| w.name.as_str()).collect();
        assert_eq!(names, ["g-bots", "nlabs"]);
        assert!(registry_path(&home).is_file());

        // Removing one persists across subsequent calls (no re-discovery).
        remove_skill_workspace_in(&home, &listed[0].path).unwrap();
        let after = list_skill_workspaces_in(&home).unwrap();
        assert_eq!(after.iter().map(|w| w.name.as_str()).collect::<Vec<_>>(), ["nlabs"]);

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn adds_dedups_and_removes_workspaces() {
        let base = temp_dir("registry");
        let home = base.join("home");
        let extra = base.join("extra-repo");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(&extra).unwrap();

        assert!(add_skill_workspace_in(&home, home.to_str().unwrap(), None).is_err());
        let added = add_skill_workspace_in(&home, extra.to_str().unwrap(), None).unwrap();
        assert_eq!(added.name, "extra-repo");
        assert!(added.exists);

        // Adding the same canonical path again deduplicates instead of duplicating.
        let again = add_skill_workspace_in(&home, extra.to_str().unwrap(), None).unwrap();
        assert_eq!(again.path, added.path);
        assert_eq!(list_skill_workspaces_in(&home).unwrap().len(), 1);
        assert_eq!(registered_workspace_paths(&home).len(), 1);

        remove_skill_workspace_in(&home, &added.path).unwrap();
        assert!(list_skill_workspaces_in(&home).unwrap().is_empty());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn moves_untracked_folder_and_symlink_between_scopes() {
        let base = temp_dir("move");
        let home = base.join("home");
        let ws = base.join("ws");
        fs::create_dir_all(home.join(".agents/skills/custom")).unwrap();
        fs::write(home.join(".agents/skills/custom/SKILL.md"), "---\nname: custom\n---\n").unwrap();
        fs::create_dir_all(home.join(".claude/skills")).unwrap();
        fs::create_dir_all(home.join(".codex/skills")).unwrap();
        symlink("../../.agents/skills/custom", home.join(".claude/skills/custom")).unwrap();
        symlink("../../.agents/skills/custom", home.join(".codex/skills/custom")).unwrap();

        let ext = base.join("external/linked-skill");
        fs::create_dir_all(&ext).unwrap();
        fs::write(ext.join("SKILL.md"), "---\nname: linked\n---\n").unwrap();
        symlink(&ext, home.join(".agents/skills/linked")).unwrap();

        fs::create_dir_all(&ws).unwrap();
        let canon_ws = fs::canonicalize(&ws).unwrap();
        let g = SkillScope::Global(home.clone());
        let w = SkillScope::Workspace(canon_ws.clone());

        move_skill_between_scopes("custom", &g, &w).unwrap();
        assert!(home.join(".agents/skills/custom").symlink_metadata().is_err());
        assert!(home.join(".claude/skills/custom").symlink_metadata().is_err());
        assert!(home.join(".codex/skills/custom").symlink_metadata().is_err());
        assert!(canon_ws.join(".agents/skills/custom/SKILL.md").is_file());
        assert!(canon_ws.join(".claude/skills/custom/SKILL.md").is_file());

        // Refuses overwrite when destination already has the skill.
        fs::create_dir_all(home.join(".agents/skills/custom")).unwrap();
        assert!(move_skill_between_scopes("custom", &w, &g).is_err());
        fs::remove_dir_all(home.join(".agents/skills/custom")).unwrap();

        // Symlink entry moves back and forth keeping symlink semantics.
        move_skill_between_scopes("linked", &g, &w).unwrap();
        assert!(canon_ws
            .join(".agents/skills/linked")
            .symlink_metadata()
            .unwrap()
            .file_type()
            .is_symlink());
        assert!(canon_ws.join(".agents/skills/linked/SKILL.md").is_file());

        move_skill_between_scopes("linked", &w, &g).unwrap();
        assert!(home.join(".agents/skills/linked/SKILL.md").is_file());
        assert!(home.join(".claude/skills/linked/SKILL.md").is_file());

        let _ = fs::remove_dir_all(&base);
    }
}
