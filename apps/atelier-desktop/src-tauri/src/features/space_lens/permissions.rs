//! Full Disk Access. macOS has no prompt API for it: an app can only check
//! whether it has it and send the user to System Settings.

use serde::Serialize;
use std::io::ErrorKind;
use std::process::Command;

#[derive(Serialize, Clone, Copy, PartialEq, Debug)]
#[serde(rename_all = "lowercase")]
pub enum Access {
    Granted,
    Denied,
    Unknown,
}

/// Folders only Full Disk Access can list. Reading one tells us the answer;
/// a missing folder says nothing, so try the next.
pub(crate) fn probe() -> Access {
    let Ok(home) = std::env::var("HOME") else { return Access::Unknown };
    for rel in ["Library/Safari", "Library/Mail", "Library/Containers/com.apple.Safari"] {
        match std::fs::read_dir(format!("{home}/{rel}")) {
            Ok(_) => return Access::Granted,
            Err(e) if e.kind() == ErrorKind::PermissionDenied => return Access::Denied,
            Err(_) => continue,
        }
    }
    Access::Unknown
}

#[tauri::command]
pub async fn full_disk_access_status() -> Result<Access, String> {
    tauri::async_runtime::spawn_blocking(probe).await.map_err(|e| e.to_string())
}

#[tauri::command]
pub fn open_full_disk_access_settings() -> Result<(), String> {
    let status = Command::new("open")
        .arg("x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles")
        .status()
        .map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("open exited with {status}")) }
}

/// Sandbox containers are guarded by macOS itself (containermanager + TCC).
/// Without Full Disk Access neither the Trash nor root `rm` can touch them, so
/// asking for the admin password there only ends in a second failure.
pub fn is_protected_container(path: &str) -> bool {
    path.contains("/Library/Containers/") || path.contains("/Library/Group Containers/")
}
