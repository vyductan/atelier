use std::path::Path;
use std::process::{Command, Output};

use super::workspaces::SkillScope;

pub(super) fn run_pnpm_in(args: &[&str], cwd: Option<&Path>) -> std::io::Result<Output> {
    if cfg!(target_os = "windows") {
        let mut cmd = Command::new("cmd");
        cmd.arg("/C").arg("pnpm");
        for arg in args {
            cmd.arg(arg);
        }
        if let Some(dir) = cwd {
            cmd.current_dir(dir);
        }
        cmd.output()
    } else {
        // Ensure common bin directories (Homebrew, npm global, pnpm) are in PATH
        let mut cmd = Command::new("/bin/sh");
        cmd.arg("-c")
            .arg("export PATH=\"$PATH:$HOME/.local/share/pnpm:$HOME/.npm-global/bin:/usr/local/bin:/opt/homebrew/bin\"; exec pnpm \"$@\"")
            .arg("pnpm")
            .args(args);
        if let Some(dir) = cwd {
            cmd.current_dir(dir);
        }
        cmd.output()
    }
}

fn command_error(output: &Output) -> String {
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stdout = String::from_utf8_lossy(&output.stdout);
    let error_msg = if stderr.trim().is_empty() { stdout } else { stderr };
    error_msg.trim().to_string()
}

/// If a skill folder is a symlink into a Claude marketplace/cache plugin
/// (for instance `g-bots/.agents/skills/poteto-mode -> ~/.claude/plugins/marketplaces/cursor-plugins/pstack/skills/poteto-mode`),
/// attribute it cleanly to `<plugin>@<marketplace> (linked)`.
pub(super) fn infer_linked_plugin_source(path: &Path) -> Option<String> {
    let meta = path.symlink_metadata().ok()?;
    if !meta.file_type().is_symlink() {
        return None;
    }
    let canon = std::fs::canonicalize(path).ok()?;
    infer_plugin_source_from_canonical(&canon)
}

fn infer_plugin_source_from_canonical(canon: &Path) -> Option<String> {
    let parts: Vec<&str> = canon
        .components()
        .filter_map(|c| c.as_os_str().to_str())
        .collect();
    for i in 0..parts.len() {
        if parts[i] != ".claude" {
            continue;
        }
        let rest = &parts[i + 1..];
        if rest.first().copied() != Some("plugins") {
            continue;
        }
        // .claude/plugins/marketplaces/<marketplace>/<plugin>/skills/<name>
        if rest.get(1).copied() == Some("marketplaces")
            && rest.get(4).copied() == Some("skills")
            && rest.len() >= 6
        {
            return Some(format!("{}@{} (linked)", rest[3], rest[2]));
        }
        // .claude/plugins/cache/<marketplace>/<plugin>/<version>/skills/<name>
        if rest.get(1).copied() == Some("cache")
            && rest.get(5).copied() == Some("skills")
            && rest.len() >= 7
        {
            return Some(format!("{}@{} (linked)", rest[3], rest[2]));
        }
    }
    None
}

#[tauri::command]
pub async fn install_skill(
    skill_source: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    let output = match &scope {
        SkillScope::Global(_) => {
            run_pnpm_in(&["dlx", "skills", "add", &skill_source, "--global", "--yes"], None)
        }
        SkillScope::Workspace(ws) => run_pnpm_in(
            &[
                "dlx",
                "skills",
                "add",
                &skill_source,
                "--agent",
                "claude-code",
                "codex",
                "antigravity",
                "--yes",
            ],
            Some(ws),
        ),
    }
    .map_err(|error| format!("Failed to run pnpm dlx skills add: {}", error))?;

    if !output.status.success() {
        return Err(command_error(&output));
    }

    Ok(())
}

#[tauri::command]
pub async fn search_skills(query: String, limit: Option<u32>) -> Result<String, String> {
    let limit_val = limit.unwrap_or(20);
    let url = format!("https://skills.sh/api/search?q={}&limit={}", query, limit_val);

    let response = reqwest::get(&url)
        .await
        .map_err(|e| format!("Request failed: {}", e))?;

    let text = response
        .text()
        .await
        .map_err(|e| format!("Failed to read response body: {}", e))?;

    Ok(text)
}

#[tauri::command]
pub async fn get_installed_skills(workspace_path: Option<String>) -> Result<String, String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    let output = match &scope {
        SkillScope::Global(_) => {
            run_pnpm_in(&["dlx", "skills", "ls", "--global", "--json"], None)
        }
        SkillScope::Workspace(ws) => run_pnpm_in(&["dlx", "skills", "ls", "--json"], Some(ws)),
    }
    .map_err(|error| format!("Failed to run pnpm dlx skills ls: {}", error))?;

    if !output.status.success() {
        return Err(command_error(&output));
    }

    let raw_output = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let mut parsed_output = if raw_output.starts_with('[') {
        raw_output
    } else {
        "[]".to_string()
    };

    let lockfile_path = scope.lock_path();
    let lock_json = std::fs::read_to_string(&lockfile_path)
        .ok()
        .and_then(|c| serde_json::from_str::<serde_json::Value>(&c).ok());

    if let Ok(mut parsed_ls) = serde_json::from_str::<serde_json::Value>(&parsed_output) {
        let skills_lock = lock_json
            .as_ref()
            .and_then(|j| j.get("skills"))
            .and_then(|s| s.as_object());

        if let Some(ls_array) = parsed_ls.as_array_mut() {
            for item in ls_array.iter_mut() {
                let name = item
                    .get("name")
                    .and_then(|n| n.as_str())
                    .map(str::to_string);
                let item_path = item
                    .get("path")
                    .and_then(|p| p.as_str())
                    .map(str::to_string);

                if let (Some(name), Some(skills_lock)) = (name.as_deref(), skills_lock) {
                    if let Some(skill_lock_data) = skills_lock.get(name) {
                        if let Some(obj) = item.as_object_mut() {
                            if let Some(source) = skill_lock_data.get("source") {
                                obj.insert("source".to_string(), source.clone());
                            }
                            if let Some(installed_at) = skill_lock_data.get("installedAt") {
                                obj.insert("installedAt".to_string(), installed_at.clone());
                            }
                            if let Some(updated_at) = skill_lock_data.get("updatedAt") {
                                obj.insert("updatedAt".to_string(), updated_at.clone());
                            }
                        }
                    }
                }

                let has_source = item
                    .get("source")
                    .and_then(|s| s.as_str())
                    .is_some_and(|s| !s.is_empty());
                if !has_source {
                    if let Some(linked) = item_path
                        .as_deref()
                        .and_then(|p| infer_linked_plugin_source(Path::new(p)))
                    {
                        if let Some(obj) = item.as_object_mut() {
                            obj.insert(
                                "source".to_string(),
                                serde_json::Value::String(linked),
                            );
                        }
                    }
                }
            }
        }
        parsed_output = parsed_ls.to_string();
    }

    Ok(parsed_output)
}

fn finalize_store_uninstall(
    scope: &SkillScope,
    skill_name: &str,
    store_entry: &Path,
    disabled_entry: &Path,
    links: &[(std::path::PathBuf, std::path::PathBuf)],
) -> Result<(), String> {
    for (link_path, _) in links {
        let _ = std::fs::remove_file(link_path);
    }
    if store_entry.symlink_metadata().is_ok() {
        super::disable::remove_path(store_entry)?;
        super::disable::remove_from_lock(&scope.lock_path(), skill_name, scope.is_workspace())?;
    }
    if disabled_entry.symlink_metadata().is_ok() {
        super::disable::remove_disabled_skill(scope, skill_name)?;
    }
    super::disable::remove_parked_agent_links(scope, skill_name);
    super::disable::sweep_dangling_agent_links(scope, skill_name);
    Ok(())
}

fn uninstall_skill_in_scope(scope: &SkillScope, skill_name: &str) -> Result<(), String> {
    super::disable::check_name(skill_name)?;
    let store_entry = scope.skills_dir().join(skill_name);
    let disabled_entry = scope.disabled_dir().join(skill_name);

    if store_entry.symlink_metadata().is_err() && disabled_entry.symlink_metadata().is_ok() {
        return super::disable::remove_disabled_skill(scope, skill_name);
    }

    let links = super::disable::collect_scope_links_to(scope, &store_entry);

    let output = match scope {
        SkillScope::Global(_) => {
            run_pnpm_in(&["dlx", "skills", "rm", skill_name, "--global", "--yes"], None)
        }
        SkillScope::Workspace(ws) => {
            run_pnpm_in(&["dlx", "skills", "rm", skill_name, "--yes"], Some(ws))
        }
    }
    .map_err(|error| format!("Failed to run pnpm dlx skills rm: {}", error))?;

    if output.status.success() || store_entry.symlink_metadata().is_ok() {
        return finalize_store_uninstall(scope, skill_name, &store_entry, &disabled_entry, &links);
    }

    Err(command_error(&output))
}

#[tauri::command]
pub async fn uninstall_skill(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    uninstall_skill_in_scope(&scope, &skill_name)
}

#[tauri::command]
pub async fn enable_skill_for_agent(
    skill_source: String,
    skill_name: String,
    agent_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    let output = match &scope {
        SkillScope::Global(_) => run_pnpm_in(
            &[
                "dlx",
                "skills",
                "add",
                &skill_source,
                "--skill",
                &skill_name,
                "--agent",
                &agent_name,
                "--global",
                "--yes",
            ],
            None,
        ),
        SkillScope::Workspace(ws) => run_pnpm_in(
            &[
                "dlx",
                "skills",
                "add",
                &skill_source,
                "--skill",
                &skill_name,
                "--agent",
                &agent_name,
                "--yes",
            ],
            Some(ws),
        ),
    }
    .map_err(|error| format!("Failed to run pnpm dlx skills add: {}", error))?;

    if !output.status.success() {
        return Err(command_error(&output));
    }

    Ok(())
}

#[tauri::command]
pub async fn disable_skill_for_agent(
    skill_name: String,
    agent_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    let output = match &scope {
        SkillScope::Global(_) => run_pnpm_in(
            &[
                "dlx",
                "skills",
                "rm",
                &skill_name,
                "--agent",
                &agent_name,
                "--global",
                "--yes",
            ],
            None,
        ),
        SkillScope::Workspace(ws) => run_pnpm_in(
            &[
                "dlx",
                "skills",
                "rm",
                &skill_name,
                "--agent",
                &agent_name,
                "--yes",
            ],
            Some(ws),
        ),
    }
    .map_err(|error| format!("Failed to run pnpm dlx skills rm: {}", error))?;

    if !output.status.success() {
        return Err(command_error(&output));
    }

    Ok(())
}

#[tauri::command]
pub async fn get_detected_agents() -> Result<Vec<String>, String> {
    let mut agents = Vec::new();
    let home = std::env::var("HOME").unwrap_or_default();
    let home_path = Path::new(&home);

    if home_path.join(".claude").exists()
        || home_path.join(".claude.json").exists()
        || Path::new("/usr/local/bin/claude").exists()
    {
        agents.push("claude-code".to_string());
    }

    if home_path.join(".gemini").exists() || Path::new("/usr/local/bin/gemini").exists() {
        agents.push("gemini-cli".to_string());
    }

    if Path::new("/Applications/Cursor.app").exists()
        || home_path.join("AppData/Local/Programs/Cursor").exists()
    {
        agents.push("cursor".to_string());
    }

    if Path::new("/Applications/Windsurf.app").exists()
        || home_path.join("AppData/Local/Programs/Windsurf").exists()
    {
        agents.push("windsurf".to_string());
    }

    if home_path.join(".gemini/antigravity").exists() || home_path.join(".antigravity").exists() {
        agents.push("antigravity".to_string());
    }
    if home_path.join(".roo").exists()
        || home_path
            .join(".vscode/extensions")
            .read_dir()
            .is_ok_and(|mut i| {
                i.any(|e| {
                    e.unwrap()
                        .file_name()
                        .to_string_lossy()
                        .contains("rooveterinaryinc.roo-cline")
                })
            })
    {
        agents.push("roo-code".to_string());
    }
    if home_path.join(".cline").exists()
        || home_path
            .join(".vscode/extensions")
            .read_dir()
            .is_ok_and(|mut i| {
                i.any(|e| {
                    e.unwrap()
                        .file_name()
                        .to_string_lossy()
                        .contains("saoudrizwan.claude-dev")
                })
            })
    {
        agents.push("cline".to_string());
    }

    Ok(agents)
}

/// Per-skill usage counted from Claude Code transcripts and Antigravity
/// conversations. The first call scans everything (seconds); later calls only
/// read what changed.
#[tauri::command]
pub async fn get_skill_usage() -> Result<super::usage::SkillUsageReport, String> {
    tokio::task::spawn_blocking(super::usage::collect)
        .await
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn infers_linked_marketplace_and_cache_plugin_sources() {
        assert_eq!(
            infer_plugin_source_from_canonical(Path::new(
                "/Users/u/.claude/plugins/marketplaces/cursor-plugins/pstack/skills/poteto-mode"
            )),
            Some("pstack@cursor-plugins (linked)".to_string())
        );
        assert_eq!(
            infer_plugin_source_from_canonical(Path::new(
                "/Users/u/.claude/plugins/cache/cursor-plugins/pstack/0.15.51/skills/tdd"
            )),
            Some("pstack@cursor-plugins (linked)".to_string())
        );
        assert_eq!(
            infer_plugin_source_from_canonical(Path::new(
                "/Users/u/Developer/g-bots/bl3q/docs/agents/verify-bl3q"
            )),
            None
        );
    }

    #[test]
    fn uninstall_skill_in_scope_removes_disabled_skill_without_pnpm() {
        let base = std::env::temp_dir().join(format!("atelier-uninstall-dis-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let ws = base.join("ws");
        std::fs::create_dir_all(ws.join(".agents/skills-disabled/caveman")).unwrap();
        std::fs::write(
            ws.join(".agents/skills-disabled/caveman/SKILL.md"),
            "caveman",
        )
        .unwrap();
        std::fs::write(
            ws.join(".agents/skills-disabled/.skill-lock.json"),
            r#"{"version":3,"skills":{"caveman":{"source":"JuliusBrussee/caveman"}},"links":{}}"#,
        )
        .unwrap();

        let canon_ws = std::fs::canonicalize(&ws).unwrap();
        let scope = SkillScope::Workspace(canon_ws.clone());
        uninstall_skill_in_scope(&scope, "caveman").unwrap();

        assert!(canon_ws
            .join(".agents/skills-disabled/caveman")
            .symlink_metadata()
            .is_err());

        let _ = std::fs::remove_dir_all(&base);
    }
}
