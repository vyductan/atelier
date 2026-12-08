pub mod auto_clean;
pub mod disk_usage;
pub mod launch_agent;
pub mod ownership;
pub mod permissions;
pub mod project_cleaner;
pub mod scan_cache;
pub mod scanner;
pub mod uninstaller;

pub use auto_clean::run_headless as run_auto_clean_headless;
pub use launch_agent::AUTO_CLEAN_FLAG;

#[tauri::command]
pub fn get_auto_clean_config() -> auto_clean::AutoCleanConfig {
    auto_clean::load_config(&auto_clean::config_dir())
}

/// Saves settings, then installs or removes the launchd agent to match
/// `enabled`. The settings are saved even if launchd refuses.
#[tauri::command]
pub fn set_auto_clean_config(config: auto_clean::AutoCleanConfig) -> Result<(), String> {
    let dir = auto_clean::config_dir();
    // The UI never owns run history; keep what is on disk.
    let stored = auto_clean::load_config(&dir);
    let config = auto_clean::AutoCleanConfig {
        last_run: stored.last_run,
        last_report: stored.last_report,
        ..config
    };
    auto_clean::save_config(&dir, &config)?;
    launch_agent::sync(config.enabled, &auto_clean::log_file())
}

#[tauri::command]
pub fn get_launch_agent_status() -> launch_agent::AgentStatus {
    launch_agent::status()
}

/// Points the agent at this binary (e.g. after moving or reinstalling the app).
#[tauri::command]
pub fn reinstall_launch_agent() -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    launch_agent::install(&exe, &auto_clean::log_file())
}

/// `dry_run: true` previews what would be removed; otherwise cleans now and
/// records the run.
#[tauri::command]
pub async fn run_auto_clean(dry_run: bool) -> Result<auto_clean::AutoCleanReport, String> {
    let dir = auto_clean::config_dir();
    tauri::async_runtime::spawn_blocking(move || {
        let mut config = auto_clean::load_config(&dir);
        let report = auto_clean::run(&config, dry_run);
        if !dry_run {
            config.last_run = Some(report.ran_at);
            config.last_report = Some(report.clone());
            auto_clean::save_config(&dir, &config)?;
        }
        Ok(report)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn scan_path(path: String) -> Result<scanner::FileNode, String> {
    // We run it in a blocking thread because rayon blocks
    tauri::async_runtime::spawn_blocking(move || {
        let p = std::path::Path::new(&path);
        let tree = scanner::scan_directory(p);
        // A failed cache write must not fail the scan the user is waiting on.
        if let Err(e) = scan_cache::save_space_lens(&path, &tree) {
            eprintln!("space lens cache: {e}");
        }
        tree
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn scan_project_garbage(
    path: String,
) -> Result<Vec<project_cleaner::ProjectGarbage>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let p = std::path::Path::new(&path);
        let items = project_cleaner::scan_project_garbage_recursive(p);
        if let Err(e) = scan_cache::save_dev_sweeper(&path, &items) {
            eprintln!("dev sweeper cache: {e}");
        }
        items
    })
    .await
    .map_err(|e| e.to_string())
}

#[derive(serde::Serialize)]
pub struct DeleteResult {
    /// Went to the Trash: still on disk until the Trash is emptied.
    pub trashed: Vec<String>,
    /// Sandbox containers we could not touch without Full Disk Access.
    pub blocked: Vec<String>,
}

fn matching_pids_for_app(ps_output: &str, app_paths: &[String], self_pid: u32) -> Vec<u32> {
    let prefixes: Vec<String> = app_paths
        .iter()
        .map(|p| format!("{}/Contents/", p.trim_end_matches('/')))
        .collect();
    if prefixes.is_empty() {
        return Vec::new();
    }

    let mut pids = Vec::new();
    for line in ps_output.lines() {
        let trimmed = line.trim_start();
        let Some((pid_str, cmd)) = trimmed.split_once(char::is_whitespace) else {
            continue;
        };
        let Ok(pid) = pid_str.parse::<u32>() else {
            continue;
        };
        if pid <= 1 || pid == self_pid {
            continue;
        }
        let cmd = cmd.trim_start();
        if prefixes.iter().any(|prefix| cmd.starts_with(prefix)) && !pids.contains(&pid) {
            pids.push(pid);
        }
    }
    pids
}

fn shell_single_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}

fn escape_applescript_string(s: &str) -> String {
    s.replace('\\', "\\\\").replace('"', "\\\"")
}

fn build_admin_cleanup_command(failed_paths: &[String], daemon_labels: &[Option<String>]) -> String {
    let mut cmds = Vec::new();
    for (path, label) in failed_paths.iter().zip(daemon_labels.iter()) {
        if path.starts_with("/Library/LaunchDaemons/") && path.ends_with(".plist") {
            cmds.push(format!(
                "launchctl bootout system {} 2>/dev/null || true",
                shell_single_quote(path)
            ));
            if let Some(lbl) = label {
                cmds.push(format!(
                    "launchctl bootout system/{} 2>/dev/null || true",
                    shell_single_quote(lbl)
                ));
            }
        }
    }

    let mut rm_cmd = String::from("rm -rf");
    for p in failed_paths {
        rm_cmd.push(' ');
        rm_cmd.push_str(&shell_single_quote(p));
    }
    cmds.push(rm_cmd);

    if failed_paths
        .iter()
        .any(|p| p.starts_with("/Library/Audio/Plug-Ins/HAL/"))
    {
        cmds.push("killall coreaudiod 2>/dev/null || true".to_string());
    }

    cmds.join("; ")
}

#[cfg(target_os = "macos")]
fn read_plist_label(path: &str) -> Option<String> {
    plist::Value::from_file(path)
        .ok()?
        .as_dictionary()?
        .get("Label")?
        .as_string()
        .map(str::to_string)
}

#[cfg(target_os = "macos")]
fn terminate_running_apps(paths: &[String]) {
    let mut app_paths = Vec::new();
    for p in paths {
        let norm = p.trim_end_matches('/');
        if norm.ends_with(".app") {
            app_paths.push(norm.to_string());
            if let Ok(canon) = std::fs::canonicalize(norm) {
                let canon_str = canon.to_string_lossy().trim_end_matches('/').to_string();
                if !canon_str.is_empty() && !app_paths.contains(&canon_str) {
                    app_paths.push(canon_str);
                }
            }
        }
    }
    if app_paths.is_empty() {
        return;
    }

    let Ok(out) = std::process::Command::new("ps")
        .args(["-ax", "-o", "pid=,command="])
        .output()
    else {
        return;
    };
    let ps_stdout = String::from_utf8_lossy(&out.stdout);
    let mut pids = matching_pids_for_app(&ps_stdout, &app_paths, std::process::id());
    if pids.is_empty() {
        return;
    }

    let pid_args: Vec<String> = pids.iter().map(u32::to_string).collect();
    let _ = std::process::Command::new("kill")
        .arg("-TERM")
        .args(&pid_args)
        .output();

    for _ in 0..20 {
        std::thread::sleep(std::time::Duration::from_millis(100));
        pids.retain(|pid| {
            std::process::Command::new("kill")
                .args(["-0", &pid.to_string()])
                .output()
                .map(|o| o.status.success())
                .unwrap_or(false)
        });
        if pids.is_empty() {
            return;
        }
    }

    if !pids.is_empty() {
        let rem_args: Vec<String> = pids.iter().map(u32::to_string).collect();
        let _ = std::process::Command::new("kill")
            .arg("-KILL")
            .args(&rem_args)
            .output();
        std::thread::sleep(std::time::Duration::from_millis(150));
    }
}

#[cfg(target_os = "macos")]
fn unload_user_launch_agents(paths: &[String]) {
    let home_agents = format!(
        "{}/Library/LaunchAgents/",
        std::env::var("HOME").unwrap_or_default()
    );
    let agent_plists: Vec<&String> = paths
        .iter()
        .filter(|p| {
            p.ends_with(".plist")
                && (p.starts_with(&home_agents) || p.starts_with("/Library/LaunchAgents/"))
        })
        .collect();
    if agent_plists.is_empty() {
        return;
    }

    let Ok(uid_out) = std::process::Command::new("id").arg("-u").output() else {
        return;
    };
    let uid = String::from_utf8_lossy(&uid_out.stdout).trim().to_string();
    if uid.is_empty() {
        return;
    }
    let domain = format!("gui/{uid}");

    for p in agent_plists {
        let _ = std::process::Command::new("launchctl")
            .args(["bootout", &domain, p])
            .output();
        if let Some(label) = read_plist_label(p) {
            let _ = std::process::Command::new("launchctl")
                .args(["bootout", &format!("{domain}/{label}")])
                .output();
        }
    }
}

/// Trash first; paths the Trash refuses fall back to an admin `rm -rf`,
/// except protected containers, which only Full Disk Access unlocks.
#[tauri::command]
pub async fn delete_paths(paths: Vec<String>) -> Result<DeleteResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        #[cfg(target_os = "macos")]
        {
            terminate_running_apps(&paths);
            unload_user_launch_agents(&paths);
        }

        let mut failed_paths = Vec::new();
        let mut trashed = Vec::new();
        let mut blocked = Vec::new();

        // 1. Try trash for all
        for path in &paths {
            let p = std::path::Path::new(path);
            if trash::delete(p).is_ok() {
                trashed.push(path.clone());
            } else if permissions::is_protected_container(path) {
                blocked.push(path.clone());
            } else {
                failed_paths.push(path.clone());
            }
        }

        // 2. If some failed, batch them in one osascript call
        if !failed_paths.is_empty() {
            #[cfg(target_os = "macos")]
            {
                let daemon_labels: Vec<Option<String>> = failed_paths
                    .iter()
                    .map(|p| {
                        if p.starts_with("/Library/LaunchDaemons/") && p.ends_with(".plist") {
                            read_plist_label(p)
                        } else {
                            None
                        }
                    })
                    .collect();
                let cmd = build_admin_cleanup_command(&failed_paths, &daemon_labels);
                let script = format!(
                    "do shell script \"{}\" with administrator privileges",
                    escape_applescript_string(&cmd)
                );
                let output = std::process::Command::new("osascript")
                    .arg("-e")
                    .arg(&script)
                    .output()
                    .map_err(|e| e.to_string())?;

                if !output.status.success() {
                    return Err(format!(
                        "Admin delete failed: {}",
                        String::from_utf8_lossy(&output.stderr)
                    ));
                }
            }

            #[cfg(not(target_os = "macos"))]
            {
                for p_str in failed_paths {
                    let p = std::path::Path::new(&p_str);
                    if p.is_dir() {
                        let _ = std::fs::remove_dir_all(p);
                    } else {
                        let _ = std::fs::remove_file(p);
                    }
                }
            }
        }
        Ok(DeleteResult { trashed, blocked })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matching_pids_for_app_filters_correctly() {
        let ps_out = "\
    1 /sbin/launchd
 8385 /Applications/SoundSource.app/Contents/MacOS/SoundSource
 8390 /Applications/SoundSource.app/Contents/Frameworks/Helper.app/Contents/MacOS/Helper --daemon
 8391 /Applications/SoundSource Pro.app/Contents/MacOS/SoundSource Pro
 9999 /Applications/SoundSource.app/Contents/MacOS/Self
 8385 /Applications/SoundSource.app/Contents/MacOS/SoundSource
";
        let apps = vec!["/Applications/SoundSource.app/".to_string()];
        let pids = matching_pids_for_app(ps_out, &apps, 9999);
        assert_eq!(pids, vec![8385, 8390]);
    }

    #[test]
    fn build_admin_cleanup_command_handles_daemons_hal_and_quotes() {
        let failed = vec![
            "/Library/LaunchDaemons/com.example.daemon.plist".to_string(),
            "/Library/LaunchDaemons/com.example.nolabel.plist".to_string(),
            "/Library/Audio/Plug-Ins/HAL/ARK.driver".to_string(),
            "/Library/Application Support/My 'App'/data".to_string(),
        ];
        let labels = vec![
            Some("com.example.daemon".to_string()),
            None,
            None,
            None,
        ];
        let cmd = build_admin_cleanup_command(&failed, &labels);
        assert!(cmd.contains("launchctl bootout system '/Library/LaunchDaemons/com.example.daemon.plist' 2>/dev/null || true"));
        assert!(cmd.contains("launchctl bootout system/'com.example.daemon' 2>/dev/null || true"));
        assert!(cmd.contains("launchctl bootout system '/Library/LaunchDaemons/com.example.nolabel.plist' 2>/dev/null || true"));
        assert!(cmd.contains("rm -rf '/Library/LaunchDaemons/com.example.daemon.plist' '/Library/LaunchDaemons/com.example.nolabel.plist' '/Library/Audio/Plug-Ins/HAL/ARK.driver' '/Library/Application Support/My '\\''App'\\''/data'"));
        assert!(cmd.ends_with("killall coreaudiod 2>/dev/null || true"));

        let escaped = escape_applescript_string(r#"echo "hi\there""#);
        assert_eq!(escaped, r#"echo \"hi\\there\""#);
    }
}
