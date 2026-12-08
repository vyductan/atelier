//! A per-user launchd agent that runs `<app binary> --auto-clean` hourly, so
//! idle-project cleanup also happens while Space Lens is closed. The binary
//! decides on its own whether a run is due (see `auto_clean::run_if_due`).

use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

pub const LABEL: &str = "com.vyductan.spacelens.autoclean";
pub const AUTO_CLEAN_FLAG: &str = "--auto-clean";
const CHECK_INTERVAL_SECS: u32 = 3600;

#[derive(Serialize, Clone, Debug)]
pub struct AgentStatus {
    pub installed: bool,
    /// Binary the agent launches; `None` when not installed.
    pub program: Option<String>,
    /// False when the agent points at a binary that no longer exists
    /// (e.g. a deleted dev build), meaning it silently does nothing.
    pub program_exists: bool,
}

fn home() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_default())
}

pub fn plist_path() -> PathBuf {
    home().join("Library/LaunchAgents").join(format!("{LABEL}.plist"))
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

pub fn render_plist(program: &Path, log_file: &Path) -> String {
    let program = xml_escape(&program.to_string_lossy());
    let log = xml_escape(&log_file.to_string_lossy());
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{program}</string>
    <string>{AUTO_CLEAN_FLAG}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StartInterval</key>
  <integer>{CHECK_INTERVAL_SECS}</integer>
  <key>ProcessType</key>
  <string>Background</string>
  <key>LowPriorityIO</key>
  <true/>
  <key>Nice</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>{log}</string>
  <key>StandardErrorPath</key>
  <string>{log}</string>
</dict>
</plist>
"#
    )
}

fn gui_domain() -> Result<String, String> {
    let out = Command::new("id").arg("-u").output().map_err(|e| e.to_string())?;
    Ok(format!("gui/{}", String::from_utf8_lossy(&out.stdout).trim()))
}

/// Writes the plist for `program` and (re)loads it into launchd.
pub fn install(program: &Path, log_file: &Path) -> Result<(), String> {
    let path = plist_path();
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    fs::write(&path, render_plist(program, log_file)).map_err(|e| e.to_string())?;

    let domain = gui_domain()?;
    // Unload any previous copy first; failure just means it was not loaded.
    let _ = Command::new("launchctl")
        .args(["bootout", &format!("{domain}/{LABEL}")])
        .output();
    let out = Command::new("launchctl")
        .args(["bootstrap", &domain])
        .arg(&path)
        .output()
        .map_err(|e| e.to_string())?;
    if !out.status.success() {
        return Err(format!(
            "launchctl bootstrap failed: {}",
            String::from_utf8_lossy(&out.stderr).trim()
        ));
    }
    Ok(())
}

pub fn uninstall() -> Result<(), String> {
    let domain = gui_domain()?;
    let _ = Command::new("launchctl")
        .args(["bootout", &format!("{domain}/{LABEL}")])
        .output();
    match fs::remove_file(plist_path()) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e.to_string()),
        _ => Ok(()),
    }
}

/// Reads the installed plist back (the file, not launchd state).
pub fn status() -> AgentStatus {
    let program = plist::Value::from_file(plist_path()).ok().and_then(|v| {
        v.as_dictionary()?
            .get("ProgramArguments")?
            .as_array()?
            .first()?
            .as_string()
            .map(str::to_string)
    });
    AgentStatus {
        installed: program.is_some(),
        program_exists: program.as_deref().is_some_and(|p| Path::new(p).exists()),
        program,
    }
}

/// Makes the agent match `enabled`, pointing it at the running binary.
pub fn sync(enabled: bool, log_file: &Path) -> Result<(), String> {
    if !enabled {
        return uninstall();
    }
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let current = status();
    if current.program.as_deref() == Some(&*exe.to_string_lossy()) {
        return Ok(()); // already installed for this binary
    }
    install(&exe, log_file)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plist_is_valid_and_escapes_paths() {
        let xml = render_plist(
            Path::new("/Apps/A & B.app/Contents/MacOS/desktop"),
            Path::new("/tmp/log <1>.log"),
        );
        let value = plist::Value::from_reader_xml(xml.as_bytes()).expect("valid plist");
        let dict = value.as_dictionary().unwrap();
        assert_eq!(dict.get("Label").unwrap().as_string(), Some(LABEL));
        let args = dict.get("ProgramArguments").unwrap().as_array().unwrap();
        assert_eq!(args[0].as_string(), Some("/Apps/A & B.app/Contents/MacOS/desktop"));
        assert_eq!(args[1].as_string(), Some(AUTO_CLEAN_FLAG));
        assert_eq!(
            dict.get("StandardOutPath").unwrap().as_string(),
            Some("/tmp/log <1>.log")
        );
    }
}
