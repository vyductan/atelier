//! Free / total space of the startup disk, as macOS itself counts it.
//!
//! Read from `diskutil info -plist /` (APFS container numbers), not statvfs:
//! statvfs/`df` report the volume's view, which on APFS differs by the
//! container reserve and disagrees with Finder and with `diskutil`.

use serde::Serialize;
use std::process::Command;

#[derive(Serialize)]
pub struct DiskUsage {
    pub total: u64,
    pub free: u64,
}

fn int(dict: &plist::Dictionary, keys: &[&str]) -> Option<u64> {
    keys.iter()
        .find_map(|k| dict.get(*k).and_then(|v| v.as_unsigned_integer()))
        .filter(|v| *v > 0)
}

#[tauri::command]
pub async fn get_disk_usage() -> Result<DiskUsage, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let out = Command::new("diskutil")
            .args(["info", "-plist", "/"])
            .output()
            .map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(String::from_utf8_lossy(&out.stderr).into_owned());
        }
        let value: plist::Value = plist::from_bytes(&out.stdout).map_err(|e| e.to_string())?;
        let dict = value.as_dictionary().ok_or("diskutil: not a dictionary")?;
        let total = int(dict, &["APFSContainerSize", "TotalSize", "Size"]).ok_or("diskutil: no size")?;
        let free = int(dict, &["APFSContainerFree", "FreeSpace"]).ok_or("diskutil: no free space")?;
        Ok(DiskUsage { total, free })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Show the Trash in Finder so the user can empty it. We never empty it
/// ourselves: that is permanent and the user's call.
#[tauri::command]
pub fn open_trash() -> Result<(), String> {
    let home = std::env::var("HOME").map_err(|e| e.to_string())?;
    let status = Command::new("open")
        .arg(format!("{home}/.Trash"))
        .status()
        .map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("open exited with {status}")) }
}
