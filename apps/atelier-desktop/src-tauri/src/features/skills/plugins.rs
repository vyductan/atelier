//! Skills and slash commands that Claude Code and Antigravity plugins bring along.
//!
//! - Claude Code: a plugin lives in
//!   `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/`, recorded in
//!   `~/.claude/plugins/installed_plugins.json`, and is switched on or off as a
//!   whole by `enabledPlugins` in `~/.claude/settings.json`.
//! - Antigravity: a plugin lives in `~/.gemini/config/plugins/<plugin>/`,
//!   switched on or off by `plugins.<plugin>.enabled` in
//!   `~/.gemini/config/config.json`.
//!
//! Read-only except the whole-plugin switch, which delegates to the agent's CLI.

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PluginSkill {
    /// Which agent owns this plugin: `"claude-code"` or `"antigravity"`.
    pub agent: String,
    /// Bare name, as in the folder or file.
    pub name: String,
    /// `<plugin>:<name>` for Claude Code, bare `<name>` for Antigravity skills/commands.
    pub invoke_name: String,
    pub plugin: String,
    pub marketplace: String,
    /// "skill", "command", "agent", "mcp" or "hook".
    pub kind: String,
    pub path: String,
    /// Whether the plugin is currently enabled.
    pub enabled: bool,
    /// True for built-in skills shipped by the agent itself (cannot be toggled off).
    pub read_only: bool,
    /// One-line summary for kinds without a Markdown description:
    /// an MCP server's URL or command, a hook's commands.
    pub detail: Option<String>,
    pub installed_at: Option<String>,
    pub updated_at: Option<String>,
    pub global_enabled: Option<bool>,
    pub workspace_override: Option<bool>,
}

fn read_json(path: &Path) -> Option<Value> {
    serde_json::from_str(&fs::read_to_string(path).ok()?).ok()
}

/// Sorted entries of `dir` that `keep` accepts, mapped to (name, path).
fn entries(dir: &Path, keep: impl Fn(&Path) -> Option<(String, PathBuf)>) -> Vec<(String, PathBuf)> {
    let mut found: Vec<_> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|entry| keep(&entry.path()))
        .collect();
    found.sort();
    found
}

/// `${CLAUDE_PLUGIN_ROOT}/x` / `${PLUGIN_ROOT}/x` reads as `x`; the plugin is already named by the group.
fn short_command(command: &str) -> String {
    command
        .replace("\"${CLAUDE_PLUGIN_ROOT}/", "\"")
        .replace("${CLAUDE_PLUGIN_ROOT}/", "")
        .replace("\"${PLUGIN_ROOT}/", "\"")
        .replace("${PLUGIN_ROOT}/", "")
}

/// A manifest field that is either inline JSON or a path (relative to the
/// plugin root) to a JSON file; falls back to `default_file`.
fn inline_or_file(root: &Path, manifest: &Value, field: &str, default_file: &str) -> Option<(Value, PathBuf)> {
    match manifest.get(field) {
        Some(Value::String(rel)) => {
            let path = root.join(rel.trim_start_matches("./"));
            Some((read_json(&path)?, path))
        }
        Some(inline @ Value::Object(_)) => Some((inline.clone(), root.join(".claude-plugin/plugin.json"))),
        _ => {
            let path = root.join(default_file);
            Some((read_json(&path)?, path))
        }
    }
}

fn format_mcp_servers(json: &Value, path: &Path) -> Vec<(String, PathBuf, String)> {
    // `.mcp.json` / `mcp.json` may wrap its servers in `mcpServers` or list them bare.
    let servers = json.get("mcpServers").unwrap_or(json);
    let Some(servers) = servers.as_object() else { return Vec::new() };
    servers
        .iter()
        .filter_map(|(name, config)| {
            let config = config.as_object()?;
            let text = |key: &str| config.get(key).and_then(Value::as_str);
            let detail = if let Some(url) = text("url") {
                format!("{} · {url}", text("type").unwrap_or("http"))
            } else {
                let args: Vec<_> = config
                    .get("args")
                    .and_then(Value::as_array)
                    .map(|a| a.iter().filter_map(Value::as_str).collect())
                    .unwrap_or_default();
                let line = std::iter::once(text("command").unwrap_or("?"))
                    .chain(args)
                    .collect::<Vec<_>>()
                    .join(" ");
                format!("stdio · {}", short_command(&line))
            };
            Some((name.clone(), path.to_path_buf(), detail))
        })
        .collect()
}

/// (server name, "http · url" / "stdio · command args").
fn mcp_servers(root: &Path, manifest: &Value) -> Vec<(String, PathBuf, String)> {
    let Some((json, path)) = inline_or_file(root, manifest, "mcpServers", ".mcp.json") else {
        return Vec::new();
    };
    format_mcp_servers(&json, &path)
}

fn push_hook_group(group: &Value, out: &mut Vec<String>) {
    if let Some(cmd) = group.get("command").and_then(Value::as_str) {
        out.push(short_command(cmd));
        return;
    }
    let matcher = group
        .get("matcher")
        .and_then(Value::as_str)
        .filter(|m| !m.is_empty() && *m != "*");
    if let Some(items) = group.get("hooks").and_then(Value::as_array) {
        for hook in items {
            let Some(what) = hook
                .get("command")
                .and_then(Value::as_str)
                .map(short_command)
                .or_else(|| hook.get("type").and_then(Value::as_str).map(str::to_string))
            else {
                continue;
            };
            out.push(match matcher {
                Some(m) => format!("[{m}] {what}"),
                None => what,
            });
        }
    } else if let Some(kind) = group.get("type").and_then(Value::as_str) {
        out.push(kind.to_string());
    }
}

fn collect_hook_event_map(events: &serde_json::Map<String, Value>, by_event: &mut BTreeMap<String, Vec<String>>) {
    for (event, groups) in events {
        let Some(arr) = groups.as_array() else { continue };
        let entry = by_event.entry(event.clone()).or_default();
        for group in arr {
            push_hook_group(group, entry);
        }
    }
}

/// One entry per hook event, its commands joined (with the matcher, if any).
fn hook_events(root: &Path, manifest: &Value) -> Vec<(String, PathBuf, String)> {
    let Some((json, path)) = inline_or_file(root, manifest, "hooks", "hooks/hooks.json") else {
        return Vec::new();
    };
    // `hooks.json` wraps events in `hooks`; an inline manifest field is the map itself.
    let events = json.get("hooks").filter(|h| h.is_object()).unwrap_or(&json);
    let Some(events) = events.as_object() else { return Vec::new() };
    let mut by_event = BTreeMap::new();
    collect_hook_event_map(events, &mut by_event);
    by_event
        .into_iter()
        .filter_map(|(event, lines)| {
            (!lines.is_empty()).then(|| (event, path.clone(), lines.join(" · ")))
        })
        .collect()
}

fn scan_claude_with_scope(claude_dir: &Path, workspace_dir: Option<&Path>) -> Vec<PluginSkill> {
    let Some(installed) = read_json(&claude_dir.join("plugins/installed_plugins.json")) else {
        return Vec::new();
    };
    let global_enabled_map = read_json(&claude_dir.join("settings.json"))
        .and_then(|settings| settings.get("enabledPlugins").cloned())
        .unwrap_or(Value::Null);
    let ws_enabled_map = workspace_dir
        .and_then(|ws| read_json(&ws.join(".claude/settings.json")))
        .and_then(|settings| settings.get("enabledPlugins").cloned())
        .unwrap_or(Value::Null);

    let mut keys: Vec<_> = installed
        .get("plugins")
        .and_then(Value::as_object)
        .map(|plugins| plugins.iter().collect())
        .unwrap_or_default();
    keys.sort_by(|a, b| a.0.cmp(b.0));

    let mut skills = Vec::new();
    for (key, installs) in keys {
        let (plugin, marketplace) = key.split_once('@').unwrap_or((key.as_str(), ""));
        let installs = installs.as_array().map(Vec::as_slice).unwrap_or_default();
        let project_install = workspace_dir.and_then(|ws| {
            installs.iter().find(|i| {
                i.get("scope").and_then(Value::as_str) == Some("project")
                    && i.get("projectPath")
                        .and_then(Value::as_str)
                        .is_some_and(|p| Path::new(p) == ws)
            })
        });
        let Some(install) = project_install
            .or_else(|| {
                installs
                    .iter()
                    .find(|i| i.get("scope").and_then(Value::as_str) == Some("user"))
            })
            .or_else(|| installs.first())
        else {
            continue;
        };
        let Some(root) = install.get("installPath").and_then(Value::as_str).map(PathBuf::from) else {
            continue;
        };
        let text = |field: &str| install.get(field).and_then(Value::as_str).map(str::to_string);
        let global_flag = global_enabled_map
            .get(key)
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let ws_override = workspace_dir
            .and_then(|_| ws_enabled_map.get(key).and_then(Value::as_bool));
        let (is_enabled, global_enabled, workspace_override) = if workspace_dir.is_some() {
            (ws_override.unwrap_or(global_flag), Some(global_flag), ws_override)
        } else {
            (global_flag, None, None)
        };

        let found_skills = entries(&root.join("skills"), |path| {
            let manifest = path.join("SKILL.md");
            if !manifest.is_file() {
                return None;
            }
            Some((path.file_name()?.to_str()?.to_string(), manifest))
        });
        let found_commands = entries(&root.join("commands"), |path| {
            if path.extension()? != "md" {
                return None;
            }
            Some((path.file_stem()?.to_str()?.to_string(), path.to_path_buf()))
        });

        let found_agents = entries(&root.join("agents"), |path| {
            if path.extension()? != "md" {
                return None;
            }
            Some((path.file_stem()?.to_str()?.to_string(), path.to_path_buf()))
        });
        let manifest = read_json(&root.join(".claude-plugin/plugin.json")).unwrap_or(Value::Null);

        let mut push = |kind: &str, name: String, path: PathBuf, detail: Option<String>| {
            skills.push(PluginSkill {
                agent: "claude-code".to_string(),
                invoke_name: format!("{plugin}:{name}"),
                name,
                plugin: plugin.to_string(),
                marketplace: marketplace.to_string(),
                kind: kind.to_string(),
                path: path.to_string_lossy().into_owned(),
                enabled: is_enabled,
                read_only: false,
                detail,
                installed_at: text("installedAt"),
                updated_at: text("lastUpdated"),
                global_enabled,
                workspace_override,
            });
        };
        for (kind, found) in [("skill", found_skills), ("command", found_commands), ("agent", found_agents)] {
            for (name, path) in found {
                push(kind, name, path, None);
            }
        }
        for (name, path, detail) in mcp_servers(&root, &manifest) {
            push("mcp", name, path, Some(detail));
        }
        for (name, path, detail) in hook_events(&root, &manifest) {
            push("hook", name, path, Some(detail));
        }
    }
    skills
}

/// Plugin skills from a Claude home folder (`~/.claude`).
pub fn scan(claude_dir: &Path) -> Vec<PluginSkill> {
    scan_claude_with_scope(claude_dir, None)
}

/// Plugin skills evaluated for a workspace (`<ws>/.claude/settings.json` over `~/.claude/settings.json`).
pub fn scan_for_workspace(claude_dir: &Path, workspace_dir: &Path) -> Vec<PluginSkill> {
    scan_claude_with_scope(claude_dir, Some(workspace_dir))
}

fn skill_front_matter_name(manifest: &Path) -> Option<String> {
    let text = fs::read_to_string(manifest).ok()?;
    let text = text.trim_start_matches('\u{feff}');
    let rest = text.strip_prefix("---")?;
    let end = rest.find("\n---")?;
    let serde_yaml::Value::Mapping(map) = serde_yaml::from_str::<serde_yaml::Value>(&rest[..end]).ok()? else {
        return None;
    };
    map.get("name")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

/// Scans `<plugin>/skills/<entry>/SKILL.md` for Antigravity plugins, using the
/// front-matter `name` and deduplicating wrapper directories (e.g.
/// `vyductan-cmd-mop` vs `mop`) by preferring the folder whose name matches.
fn antigravity_skills(dir: &Path) -> Vec<(String, PathBuf)> {
    let Ok(read) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut dirs: Vec<PathBuf> = read
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_dir())
        .collect();
    dirs.sort();

    let mut chosen: BTreeMap<String, (bool, PathBuf)> = BTreeMap::new();
    for entry_dir in dirs {
        let manifest = entry_dir.join("SKILL.md");
        if !manifest.is_file() {
            continue;
        }
        let Some(folder_name) = entry_dir.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if folder_name.starts_with('.') {
            continue;
        }
        let name = skill_front_matter_name(&manifest).unwrap_or_else(|| folder_name.to_string());
        let exact = folder_name == name;
        match chosen.get(&name) {
            Some((prev_exact, _)) if *prev_exact || !exact => {}
            _ => {
                chosen.insert(name, (exact, manifest));
            }
        }
    }

    chosen
        .into_iter()
        .map(|(name, (_, path))| (name, path))
        .collect()
}

fn antigravity_mcp_servers(root: &Path) -> Vec<(String, PathBuf, String)> {
    for rel in ["mcp.json", "mcp_config.json", ".mcp.json"] {
        let path = root.join(rel);
        if let Some(json) = read_json(&path) {
            return format_mcp_servers(&json, &path);
        }
    }
    Vec::new()
}

fn antigravity_hook_events(root: &Path) -> Vec<(String, PathBuf, String)> {
    for rel in ["hooks.json", "hooks/hooks.json"] {
        let path = root.join(rel);
        let Some(json) = read_json(&path) else {
            continue;
        };
        let Some(root_obj) = json.as_object() else {
            return Vec::new();
        };
        let mut by_event = BTreeMap::new();
        if let Some(inner) = json.get("hooks").and_then(Value::as_object) {
            collect_hook_event_map(inner, &mut by_event);
        } else {
            for (key, value) in root_obj {
                if value.is_array() {
                    let mut single = serde_json::Map::new();
                    single.insert(key.clone(), value.clone());
                    collect_hook_event_map(&single, &mut by_event);
                } else if let Some(group_events) = value.as_object() {
                    // Antigravity named-group format: { "<group>": { "<Event>": [...] } }
                    collect_hook_event_map(group_events, &mut by_event);
                }
            }
        }
        return by_event
            .into_iter()
            .filter_map(|(event, lines)| {
                (!lines.is_empty()).then(|| (event, path.clone(), lines.join(" · ")))
            })
            .collect();
    }
    Vec::new()
}

/// Plugin skills from Antigravity's `~/.gemini/config` folder.
pub fn scan_antigravity(gemini_config_dir: &Path) -> Vec<PluginSkill> {
    let plugins_dir = gemini_config_dir.join("plugins");
    let Ok(read) = fs::read_dir(&plugins_dir) else {
        return Vec::new();
    };
    let config_plugins = read_json(&gemini_config_dir.join("config.json"))
        .and_then(|c| c.get("plugins").cloned())
        .unwrap_or(Value::Null);
    let import_dates: HashMap<String, String> = read_json(&gemini_config_dir.join("import_manifest.json"))
        .and_then(|m| m.get("imports").and_then(Value::as_array).cloned())
        .into_iter()
        .flatten()
        .filter_map(|entry| {
            let name = entry.get("name").and_then(Value::as_str)?;
            let at = entry.get("importedAt").and_then(Value::as_str)?;
            Some((name.to_string(), at.to_string()))
        })
        .collect();

    let mut plugin_dirs: Vec<PathBuf> = read
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_dir())
        .collect();
    plugin_dirs.sort();

    let mut skills = Vec::new();
    for root in plugin_dirs {
        let Some(plugin) = root.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if plugin.starts_with('.') {
            continue;
        }
        let entry_cfg = config_plugins.get(plugin);
        let is_enabled = entry_cfg
            .and_then(|e| e.get("enabled"))
            .and_then(Value::as_bool)
            .unwrap_or(true);
        let marketplace = entry_cfg
            .and_then(|e| e.pointer("/installedFrom/marketplace"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .unwrap_or("antigravity");
        let installed_at = entry_cfg
            .and_then(|e| e.pointer("/installProvenance/installedAt"))
            .and_then(Value::as_str)
            .map(str::to_string)
            .or_else(|| import_dates.get(plugin).cloned());

        let found_skills = antigravity_skills(&root.join("skills"));
        let found_commands = entries(&root.join("commands"), |path| {
            if path.extension()? != "md" {
                return None;
            }
            Some((path.file_stem()?.to_str()?.to_string(), path.to_path_buf()))
        });
        let found_agents = entries(&root.join("agents"), |path| {
            if path.extension()? != "md" {
                return None;
            }
            Some((path.file_stem()?.to_str()?.to_string(), path.to_path_buf()))
        });

        let mut push = |kind: &str, name: String, invoke_name: String, path: PathBuf, detail: Option<String>| {
            skills.push(PluginSkill {
                agent: "antigravity".to_string(),
                name,
                invoke_name,
                plugin: plugin.to_string(),
                marketplace: marketplace.to_string(),
                kind: kind.to_string(),
                path: path.to_string_lossy().into_owned(),
                enabled: is_enabled,
                read_only: false,
                detail,
                installed_at: installed_at.clone(),
                updated_at: None,
                global_enabled: None,
                workspace_override: None,
            });
        };

        for (name, path) in found_skills {
            let invoke_name = name.clone();
            push("skill", name, invoke_name, path, None);
        }
        for (name, path) in found_commands {
            let invoke_name = name.clone();
            push("command", name, invoke_name, path, None);
        }
        for (name, path) in found_agents {
            let invoke_name = format!("{plugin}:{name}");
            push("agent", name, invoke_name, path, None);
        }
        for (name, path, detail) in antigravity_mcp_servers(&root) {
            let invoke_name = format!("{plugin}:{name}");
            push("mcp", name, invoke_name, path, Some(detail));
        }
        for (name, path, detail) in antigravity_hook_events(&root) {
            let invoke_name = format!("{plugin}:{name}");
            push("hook", name, invoke_name, path, Some(detail));
        }
    }
    skills
}

/// Built-in skills shipped by Antigravity itself (`~/.gemini/antigravity/builtin/skills`).
pub fn scan_antigravity_builtin(builtin_dir: &Path) -> Vec<PluginSkill> {
    antigravity_skills(&builtin_dir.join("skills"))
        .into_iter()
        .map(|(name, path)| PluginSkill {
            agent: "antigravity".to_string(),
            invoke_name: name.clone(),
            name,
            plugin: "builtin".to_string(),
            marketplace: "antigravity".to_string(),
            kind: "skill".to_string(),
            path: path.to_string_lossy().into_owned(),
            enabled: true,
            read_only: true,
            detail: None,
            installed_at: None,
            updated_at: None,
            global_enabled: None,
            workspace_override: None,
        })
        .collect()
}

/// `<plugin>@<marketplace>`, nothing that the CLI could read as a flag.
fn check_plugin_id(id: &str) -> Result<(), String> {
    let ok = id.split_once('@').is_some_and(|(plugin, marketplace)| {
        [plugin, marketplace].iter().all(|part| {
            !part.is_empty()
                && !part.starts_with('-')
                && part.chars().all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c))
        })
    });
    ok.then_some(()).ok_or_else(|| format!("Invalid plugin id: {id:?}"))
}

/// Reads the `--json` result line of `claude plugin enable|disable`.
/// "Already in that state" counts as done: the switch only wants the end state.
pub fn interpret_toggle_output(stdout: &str, stderr: &str) -> Result<(), String> {
    let result = stdout
        .lines()
        .find_map(|line| serde_json::from_str::<Value>(line.trim()).ok());
    let Some(result) = result else {
        let detail = if stderr.trim().is_empty() { stdout } else { stderr };
        return Err(format!("claude plugin gave no result: {}", detail.trim()));
    };
    let failed = result.get("outcome").and_then(Value::as_str) == Some("failed");
    let settled = result.get("alreadyInGoalState").and_then(Value::as_bool) == Some(true);
    if failed && !settled {
        return Err(result
            .get("message")
            .and_then(Value::as_str)
            .unwrap_or("claude plugin failed")
            .to_string());
    }
    Ok(())
}

fn read_settings_for_edit(path: &Path) -> Result<Value, String> {
    match fs::read_to_string(path) {
        Ok(text) => serde_json::from_str(&text)
            .map_err(|e| format!("Failed to parse {}: {e}", path.display())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(serde_json::json!({})),
        Err(e) => Err(format!("Failed to read {}: {e}", path.display())),
    }
}

fn write_settings_atomic(path: &Path, settings: &Value) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.atelier-tmp");
    fs::write(&tmp, text + "\n")
        .and_then(|()| fs::rename(&tmp, path))
        .map_err(|e| format!("Failed to write {}: {e}", path.display()))
}

pub fn set_workspace_plugin_enabled(
    workspace_dir: &Path,
    plugin_id: &str,
    enabled: bool,
) -> Result<(), String> {
    let settings_path = workspace_dir.join(".claude/settings.json");
    let mut settings = read_settings_for_edit(&settings_path)?;
    let root = settings
        .as_object_mut()
        .ok_or_else(|| format!("{} is not a JSON object", settings_path.display()))?;
    if !root.get("enabledPlugins").is_some_and(Value::is_object) {
        root.insert("enabledPlugins".to_string(), serde_json::json!({}));
    }
    if let Some(plugins) = root.get_mut("enabledPlugins").and_then(Value::as_object_mut) {
        plugins.insert(plugin_id.to_string(), Value::Bool(enabled));
    }
    write_settings_atomic(&settings_path, &settings)
}

pub fn clear_workspace_plugin_override(
    workspace_dir: &Path,
    plugin_id: &str,
) -> Result<(), String> {
    let settings_path = workspace_dir.join(".claude/settings.json");
    if !settings_path.exists() {
        return Ok(());
    }
    let mut settings = read_settings_for_edit(&settings_path)?;
    let Some(plugins) = settings
        .as_object_mut()
        .and_then(|r| r.get_mut("enabledPlugins"))
        .and_then(Value::as_object_mut)
    else {
        return Ok(());
    };
    if plugins.remove(plugin_id).is_some() {
        write_settings_atomic(&settings_path, &settings)?;
    }
    Ok(())
}

/// Turns a whole plugin on or off, delegating to `claude plugin` / `agy plugin`
/// globally or writing `<workspace>/.claude/settings.json` for a workspace.
/// Sessions already running keep what they loaded until they reload.
#[tauri::command]
pub async fn set_plugin_enabled(
    plugin_id: String,
    enabled: bool,
    agent: Option<String>,
    workspace_path: Option<String>,
) -> Result<(), String> {
    check_plugin_id(&plugin_id)?;
    let scope = super::workspaces::SkillScope::resolve(workspace_path.as_deref())?;
    if let super::workspaces::SkillScope::Workspace(ws) = scope {
        if agent.as_deref() == Some("antigravity") {
            return Err("Antigravity plugins are managed globally".to_string());
        }
        return tokio::task::spawn_blocking(move || {
            set_workspace_plugin_enabled(&ws, &plugin_id, enabled)
        })
        .await
        .map_err(|e| e.to_string())?;
    }

    let verb = if enabled { "enable" } else { "disable" };
    let home = std::env::var("HOME").unwrap_or_default();

    if agent.as_deref() == Some("antigravity") {
        let plugin_name = plugin_id
            .split_once('@')
            .map(|(p, _)| p)
            .unwrap_or(&plugin_id);
        if plugin_name == "builtin" {
            return Err("Built-in Antigravity skills cannot be disabled".to_string());
        }
        let local = Path::new(&home).join(".local/bin/agy");
        let program = if local.is_file() {
            local
        } else {
            PathBuf::from("agy")
        };
        let output = tokio::process::Command::new(program)
            .args(["plugin", verb, plugin_name])
            .output()
            .await
            .map_err(|e| format!("Failed to run agy plugin {verb}: {e}"))?;
        if !output.status.success() {
            let stderr = String::from_utf8_lossy(&output.stderr);
            let stdout = String::from_utf8_lossy(&output.stdout);
            let detail = if stderr.trim().is_empty() {
                stdout.trim()
            } else {
                stderr.trim()
            };
            return Err(if detail.is_empty() {
                format!("agy plugin {verb} failed")
            } else {
                detail.to_string()
            });
        }
        return Ok(());
    }

    let local = Path::new(&home).join(".local/bin/claude");
    // The app's PATH comes from fix_path_env; fall back to the native installer's spot.
    let program = if local.is_file() { local } else { PathBuf::from("claude") };
    let output = tokio::process::Command::new(program)
        .args(["plugin", verb, &plugin_id, "--scope", "user", "--json"])
        .output()
        .await
        .map_err(|e| format!("Failed to run claude plugin {verb}: {e}"))?;
    interpret_toggle_output(
        &String::from_utf8_lossy(&output.stdout),
        &String::from_utf8_lossy(&output.stderr),
    )
}

#[tauri::command]
pub async fn clear_plugin_workspace_override(
    plugin_id: String,
    workspace_path: String,
) -> Result<(), String> {
    check_plugin_id(&plugin_id)?;
    let scope = super::workspaces::SkillScope::resolve(Some(&workspace_path))?;
    let super::workspaces::SkillScope::Workspace(ws) = scope else {
        return Err("Workspace path required to clear override".to_string());
    };
    tokio::task::spawn_blocking(move || clear_workspace_plugin_override(&ws, &plugin_id))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn get_plugin_skills(
    workspace_path: Option<String>,
) -> Result<Vec<PluginSkill>, String> {
    let home = std::env::var("HOME").map_err(|_| "HOME is not set".to_string())?;
    let home_path = PathBuf::from(&home);
    let scope = super::workspaces::SkillScope::resolve_with_home(
        workspace_path.as_deref(),
        home_path.clone(),
    )?;
    tokio::task::spawn_blocking(move || match scope {
        super::workspaces::SkillScope::Global(_) => {
            let mut all = scan(&home_path.join(".claude"));
            all.extend(scan_antigravity(&home_path.join(".gemini/config")));
            all.extend(scan_antigravity_builtin(
                &home_path.join(".gemini/antigravity/builtin"),
            ));
            all
        }
        super::workspaces::SkillScope::Workspace(ws) => {
            scan_for_workspace(&home_path.join(".claude"), &ws)
        }
    })
    .await
    .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    #[test]
    fn lists_skills_and_commands_of_installed_plugins() {
        let tmp = std::env::temp_dir().join(format!("atelier-plugins-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let review = tmp.join("plugins/cache/official/review/1.0");
        let caveman = tmp.join("plugins/cache/cave/caveman/abc");
        write(&review.join("commands/review-pr.md"), "---\n---\n");
        write(&review.join("commands/notes.txt"), "not a command");
        write(&caveman.join("skills/caveman-review/SKILL.md"), "---\n---\n");
        write(&caveman.join("agents/grunt.md"), "---\nname: grunt\n---\n");
        write(
            &caveman.join(".claude-plugin/plugin.json"),
            r#"{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"node \"${CLAUDE_PLUGIN_ROOT}/src/start.js\""}]}]}}"#,
        );
        write(&caveman.join(".mcp.json"), r#"{"tasks":{"type":"http","url":"https://x.dev/mcp"}}"#);
        write(
            &review.join("hooks/hooks.json"),
            r#"{"hooks":{"PostToolUse":[{"matcher":"Edit|Write","hooks":[{"type":"command","command":"bash ${CLAUDE_PLUGIN_ROOT}/hooks/check.sh"}]}]}}"#,
        );
        write(
            &review.join(".mcp.json"),
            r#"{"mcpServers":{"pw":{"command":"npx","args":["@playwright/mcp"]}}}"#,
        );
        fs::create_dir_all(caveman.join("skills/empty-folder")).unwrap();
        write(
            &tmp.join("plugins/installed_plugins.json"),
            &serde_json::json!({ "version": 2, "plugins": {
                "review@official": [
                    { "scope": "project", "installPath": "/nowhere" },
                    { "scope": "user", "installPath": review, "installedAt": "2026-01-01T00:00:00Z" }
                ],
                "caveman@cave": [{ "scope": "user", "installPath": caveman }],
                "gone@official": [{ "scope": "user", "installPath": tmp.join("missing") }]
            }})
            .to_string(),
        );
        write(&tmp.join("settings.json"), r#"{"enabledPlugins":{"caveman@cave":true,"review@official":false}}"#);

        let skills = scan(&tmp);
        let _ = fs::remove_dir_all(&tmp);

        let summary: Vec<_> = skills
            .iter()
            .map(|s| (s.invoke_name.as_str(), s.kind.as_str(), s.enabled))
            .collect();
        assert_eq!(
            summary,
            [
                ("caveman:caveman-review", "skill", true),
                ("caveman:grunt", "agent", true),
                ("caveman:tasks", "mcp", true),
                ("caveman:SessionStart", "hook", true),
                ("review:review-pr", "command", false),
                ("review:pw", "mcp", false),
                ("review:PostToolUse", "hook", false),
            ]
        );
        let detail = |i: usize| skills[i].detail.as_deref();
        assert_eq!(detail(2), Some("http · https://x.dev/mcp"));
        assert_eq!(detail(3), Some("node \"src/start.js\""));
        assert_eq!(detail(5), Some("stdio · npx @playwright/mcp"));
        assert_eq!(detail(6), Some("[Edit|Write] bash hooks/check.sh"));
        assert_eq!(skills[4].marketplace, "official");
        assert_eq!(skills[4].installed_at.as_deref(), Some("2026-01-01T00:00:00Z"));
    }

    #[test]
    fn toggle_output_counts_already_in_goal_state_as_done() {
        let done = r#"{"command":"enable","outcome":"success","plugin":"a@b"}"#;
        let settled = r#"{"command":"disable","outcome":"failed","message":"already disabled","failureCode":"already_in_goal_state","alreadyInGoalState":true}"#;
        let failed = r#"{"command":"enable","outcome":"failed","message":"Plugin \"x@y\" not found"}"#;
        assert_eq!(interpret_toggle_output(done, ""), Ok(()));
        assert_eq!(interpret_toggle_output(&format!("{settled}\n✘ human line"), ""), Ok(()));
        assert_eq!(interpret_toggle_output(failed, ""), Err("Plugin \"x@y\" not found".into()));
        assert!(interpret_toggle_output("", "boom").unwrap_err().contains("boom"));
    }

    #[test]
    fn plugin_ids_cannot_smuggle_flags() {
        assert!(check_plugin_id("pr-review-toolkit@claude-plugins-official").is_ok());
        for bad in ["--all", "-x@y", "a", "a@", "@b", "a b@c", "a@b;rm"] {
            assert!(check_plugin_id(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn no_manifest_means_no_plugin_skills() {
        assert!(scan(Path::new("/definitely/not/here")).is_empty());
        assert!(scan_antigravity(Path::new("/definitely/not/here")).is_empty());
    }

    #[test]
    fn lists_antigravity_plugins_deduping_wrapper_skills_and_reading_config() {
        let tmp = std::env::temp_dir().join(format!("atelier-agy-plugins-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);

        let vyductan = tmp.join("plugins/vyductan");
        write(
            &vyductan.join("skills/mop/SKILL.md"),
            "---\nname: mop\ndescription: Make it work\n---\n",
        );
        write(
            &vyductan.join("skills/vyductan-cmd-mop/SKILL.md"),
            "---\nname: mop\ndescription: Wrapper\n---\n",
        );
        write(
            &vyductan.join("skills/vyductan-cmd-sp-debug/SKILL.md"),
            "---\nname: sp-debug\ndescription: Debug\n---\n",
        );

        let dak = tmp.join("plugins/dak");
        write(&dak.join("skills/bq/SKILL.md"), "---\nname: bq\n---\n");
        write(
            &dak.join("mcp.json"),
            r#"{"mcpServers":{"dak-nb":{"command":"node","args":["${PLUGIN_ROOT}/mcp/index.js"]}}}"#,
        );
        write(
            &dak.join("hooks.json"),
            r#"{"dak-setup-sync":{"SessionStart":[{"type":"command","command":"node skills/dak-setup/run.js"}]}}"#,
        );

        let off = tmp.join("plugins/off-plugin");
        write(&off.join("skills/hidden/SKILL.md"), "---\nname: hidden\n---\n");

        write(
            &tmp.join("config.json"),
            r#"{"plugins":{"vyductan":{"enabled":true},"dak":{"enabled":true,"installedFrom":{"marketplace":"antigravity-plugins-official"}},"off-plugin":{"enabled":false}}}"#,
        );
        write(
            &tmp.join("import_manifest.json"),
            r#"{"imports":[{"name":"vyductan","importedAt":"2026-06-18T16:22:15Z"}]}"#,
        );

        let skills = scan_antigravity(&tmp);
        let _ = fs::remove_dir_all(&tmp);

        let summary: Vec<_> = skills
            .iter()
            .map(|s| {
                (
                    s.agent.as_str(),
                    s.plugin.as_str(),
                    s.marketplace.as_str(),
                    s.name.as_str(),
                    s.invoke_name.as_str(),
                    s.kind.as_str(),
                    s.enabled,
                )
            })
            .collect();
        assert_eq!(
            summary,
            [
                ("antigravity", "dak", "antigravity-plugins-official", "bq", "bq", "skill", true),
                ("antigravity", "dak", "antigravity-plugins-official", "dak-nb", "dak:dak-nb", "mcp", true),
                ("antigravity", "dak", "antigravity-plugins-official", "SessionStart", "dak:SessionStart", "hook", true),
                ("antigravity", "off-plugin", "antigravity", "hidden", "hidden", "skill", false),
                ("antigravity", "vyductan", "antigravity", "mop", "mop", "skill", true),
                ("antigravity", "vyductan", "antigravity", "sp-debug", "sp-debug", "skill", true),
            ]
        );
        assert!(skills[4].path.ends_with("skills/mop/SKILL.md"));
        assert!(skills[5].path.ends_with("skills/vyductan-cmd-sp-debug/SKILL.md"));
        assert_eq!(skills[4].installed_at.as_deref(), Some("2026-06-18T16:22:15Z"));
        assert_eq!(skills[1].detail.as_deref(), Some("stdio · node mcp/index.js"));
        assert_eq!(skills[2].detail.as_deref(), Some("node skills/dak-setup/run.js"));
    }

    #[test]
    fn lists_antigravity_builtin_skills_as_read_only() {
        let tmp = std::env::temp_dir().join(format!("atelier-agy-builtin-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);

        write(
            &tmp.join("skills/migrate-workflows/SKILL.md"),
            "---\nname: migrate-workflows\ndescription: Migrate\n---\n",
        );
        write(
            &tmp.join("skills/antigravity_guide/SKILL.md"),
            "---\nname: antigravity-guide\ndescription: Guide\n---\n",
        );
        write(
            &tmp.join("skills/native_swarm/SKILL.md"),
            "---\nname: swarm\ndescription: Swarm\n---\n",
        );

        let skills = scan_antigravity_builtin(&tmp);
        let _ = fs::remove_dir_all(&tmp);

        let summary: Vec<_> = skills
            .iter()
            .map(|s| {
                (
                    s.agent.as_str(),
                    s.plugin.as_str(),
                    s.marketplace.as_str(),
                    s.name.as_str(),
                    s.invoke_name.as_str(),
                    s.enabled,
                    s.read_only,
                )
            })
            .collect();
        assert_eq!(
            summary,
            [
                ("antigravity", "builtin", "antigravity", "antigravity-guide", "antigravity-guide", true, true),
                ("antigravity", "builtin", "antigravity", "migrate-workflows", "migrate-workflows", true, true),
                ("antigravity", "builtin", "antigravity", "swarm", "swarm", true, true),
            ]
        );
    }

    #[test]
    fn workspace_plugin_overrides_preserve_existing_settings() {
        let tmp = std::env::temp_dir().join(format!("atelier-ws-plugins-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let claude = tmp.join("home/.claude");
        let ws = tmp.join("ws");
        let pstack = claude.join("plugins/cache/cursor-plugins/pstack/0.15");
        write(&pstack.join("skills/poteto-mode/SKILL.md"), "---\n---\n");
        write(
            &claude.join("plugins/installed_plugins.json"),
            &serde_json::json!({
                "version": 2,
                "plugins": {
                    "pstack@cursor-plugins": [{ "scope": "user", "installPath": pstack }]
                }
            })
            .to_string(),
        );
        write(
            &claude.join("settings.json"),
            r#"{"enabledPlugins":{"pstack@cursor-plugins":false}}"#,
        );
        write(
            &ws.join(".claude/settings.json"),
            r#"{"enabledPlugins":{"vercel@claude-plugins-official":false},"permissions":{"deny":["Bash(git push:*)"]},"sandbox":{"enabled":true}}"#,
        );

        let before = scan_for_workspace(&claude, &ws);
        assert_eq!(before.len(), 1);
        assert!(!before[0].enabled);
        assert_eq!(before[0].global_enabled, Some(false));
        assert_eq!(before[0].workspace_override, None);

        set_workspace_plugin_enabled(&ws, "pstack@cursor-plugins", true).unwrap();
        let ws_json = read_json(&ws.join(".claude/settings.json")).unwrap();
        assert_eq!(ws_json["permissions"]["deny"][0], "Bash(git push:*)");
        assert_eq!(ws_json["sandbox"]["enabled"], true);
        assert_eq!(ws_json["enabledPlugins"]["vercel@claude-plugins-official"], false);
        assert_eq!(ws_json["enabledPlugins"]["pstack@cursor-plugins"], true);

        let after = scan_for_workspace(&claude, &ws);
        assert!(after[0].enabled);
        assert_eq!(after[0].global_enabled, Some(false));
        assert_eq!(after[0].workspace_override, Some(true));

        clear_workspace_plugin_override(&ws, "pstack@cursor-plugins").unwrap();
        let cleared = scan_for_workspace(&claude, &ws);
        assert!(!cleared[0].enabled);
        assert_eq!(cleared[0].workspace_override, None);

        let _ = fs::remove_dir_all(&tmp);
    }
}
