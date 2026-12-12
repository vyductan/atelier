//! What a skill update changes: a preview before installing it, and a short
//! history of content changes afterwards.
//!
//! skills.sh keeps no changelog. Its lock (`~/.agents/.skill-lock.json`)
//! records, per skill, the source repo, the commit it was installed from and
//! `skillFolderHash`, the GitHub tree hash of the skill's folder. Its
//! `updatedAt` moves on every update run, changed or not, so it says nothing
//! about content. A content change is the folder hash moving.
//!
//! - Preview: GitHub's compare API between the recorded commit and HEAD,
//!   narrowed to the skill's folder. Fetched only when asked.
//! - History: an update run from Atelier snapshots the folder first and
//!   stores the diff when the hash moves. An update run elsewhere (a
//!   terminal) shows up as a hash that differs from the last one Atelier
//!   saw (`seen-lock.json`); it is recorded without a diff.
//!
//! History lives in `~/.atelier/skills/changes/<skill>/`, newest five kept.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::workspaces::SkillScope;

const KEEP: usize = 5;
/// A patch bigger than this is cut when sent to the UI, not when stored.
const MAX_PATCH_BYTES: usize = 256 * 1024;

fn home() -> Result<PathBuf, String> {
    std::env::var("HOME")
        .map(PathBuf::from)
        .map_err(|_| "HOME is not set".to_string())
}

fn store_dir(home: &Path, scope: &SkillScope) -> PathBuf {
    scope.changes_store_dir(home)
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub(super) struct LockEntry {
    pub source: String,
    pub skill_path: String,
    pub hash: String,
    pub commit: Option<String>,
    pub installed_at: Option<String>,
}

pub(super) fn read_lock(scope: &SkillScope) -> Result<BTreeMap<String, LockEntry>, String> {
    let text = match fs::read_to_string(scope.lock_path()) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(BTreeMap::new()),
        Err(e) => return Err(format!("Failed to read the skills lock: {e}")),
    };
    let lock: Value =
        serde_json::from_str(&text).map_err(|e| format!("Bad skills lock: {e}"))?;
    let mut entries = BTreeMap::new();
    let Some(skills) = lock.get("skills").and_then(Value::as_object) else {
        return Ok(entries);
    };
    for (name, skill) in skills {
        let field = |key: &str| skill.get(key).and_then(Value::as_str).map(str::to_string);
        let hash = field("skillFolderHash").or_else(|| field("computedHash"));
        let (Some(source), Some(hash)) = (field("source"), hash) else {
            continue;
        };
        entries.insert(
            name.clone(),
            LockEntry {
                source,
                skill_path: field("skillPath").unwrap_or_else(|| "SKILL.md".into()),
                hash,
                commit: field("commit"),
                installed_at: field("installedAt"),
            },
        );
    }
    Ok(entries)
}

/// The skill's folder inside its repo: `skills/tdd/SKILL.md` → `skills/tdd`,
/// `SKILL.md` → `` (the repo root).
fn repo_folder(skill_path: &str) -> &str {
    skill_path.rsplit_once('/').map_or("", |(dir, _)| dir)
}

/// Repo-relative path → folder-relative, or None when outside the folder.
fn within<'a>(folder: &str, path: &'a str) -> Option<&'a str> {
    if folder.is_empty() {
        return Some(path);
    }
    path.strip_prefix(folder)?.strip_prefix('/')
}

// ---------------------------------------------------------------- history

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct ChangeRecord {
    /// RFC 3339, when Atelier recorded it.
    at: String,
    old_commit: Option<String>,
    new_commit: Option<String>,
    old_hash: String,
    new_hash: String,
    /// File name of the stored patch, beside index.json.
    patch_file: Option<String>,
    /// "atelier" when Atelier ran the update, "outside" when it found the
    /// hash already moved.
    via: String,
    /// The owner opened its Changes tab since; until then the list marks
    /// the skill as changed.
    #[serde(default)]
    viewed: bool,
}

/// skills.sh names are file-safe, but the history folder is named after
/// one, so refuse anything that could leave it.
fn check_name(name: &str) -> Result<(), String> {
    let ok = !name.is_empty()
        && !name.starts_with('.')
        && !name.contains(['/', '\\', '\0']);
    if ok {
        Ok(())
    } else {
        Err(format!("Invalid skill name: {name:?}"))
    }
}

fn changes_dir(home: &Path, scope: &SkillScope, name: &str) -> PathBuf {
    store_dir(home, scope).join("changes").join(name)
}

fn read_index(dir: &Path) -> Vec<ChangeRecord> {
    fs::read_to_string(dir.join("index.json"))
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

fn write_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, text).map_err(|e| e.to_string())?;
    fs::rename(&tmp, path).map_err(|e| e.to_string())
}

/// Adds a record (and its patch) newest-first, dropping those past KEEP.
fn append_change(
    home: &Path,
    scope: &SkillScope,
    name: &str,
    mut record: ChangeRecord,
    patch: Option<&str>,
) -> Result<(), String> {
    let dir = changes_dir(home, scope, name);
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    if let Some(patch) = patch {
        let file = format!("{}.patch", record.at.replace([':', '.'], "-"));
        fs::write(dir.join(&file), patch).map_err(|e| e.to_string())?;
        record.patch_file = Some(file);
    }
    let mut index = read_index(&dir);
    index.insert(0, record);
    for dropped in index.split_off(index.len().min(KEEP)) {
        if let Some(file) = dropped.patch_file {
            let _ = fs::remove_file(dir.join(file));
        }
    }
    write_json(&dir.join("index.json"), &index)
}

fn now() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true)
}

type Seen = BTreeMap<String, LockEntry>;

fn seen_path(home: &Path, scope: &SkillScope) -> PathBuf {
    store_dir(home, scope).join("seen-lock.json")
}

fn read_seen(home: &Path, scope: &SkillScope) -> Seen {
    fs::read_to_string(seen_path(home, scope))
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

/// Records, without a diff, every skill whose folder hash moved since
/// Atelier last looked: updated from a terminal. A name seen for the first
/// time is a new install, not a change. Names gone from the lock stay in
/// the seen copy, so disabling and re-enabling a skill is not a change.
pub(super) fn reconcile(home: &Path, scope: &SkillScope) -> Result<(), String> {
    let lock = read_lock(scope)?;
    let mut seen = read_seen(home, scope);
    let first_run = seen.is_empty();
    let mut dirty = false;
    for (name, entry) in &lock {
        match seen.get(name) {
            Some(old) if old.hash == entry.hash && old.commit == entry.commit => continue,
            Some(old) if old.hash != entry.hash && !first_run && check_name(name).is_ok() => {
                append_change(
                    home,
                    scope,
                    name,
                    ChangeRecord {
                        at: now(),
                        old_commit: old.commit.clone(),
                        new_commit: entry.commit.clone(),
                        old_hash: old.hash.clone(),
                        new_hash: entry.hash.clone(),
                        patch_file: None,
                        via: "outside".into(),
                        viewed: false,
                    },
                    None,
                )?;
            }
            _ => {}
        }
        seen.insert(name.clone(), entry.clone());
        dirty = true;
    }
    if dirty {
        write_json(&seen_path(home, scope), &seen)?;
    }
    Ok(())
}

/// What an update run needs to remember from before it starts.
pub(super) struct Before {
    entry: Option<LockEntry>,
    snapshot: Option<Snapshot>,
}

/// A copy of the skill folder in the temp dir, removed when dropped.
struct Snapshot(PathBuf);

impl Snapshot {
    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for Snapshot {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

/// Call before running `skills update <name>`: settles any outside change
/// first, then copies the skill's folder aside.
pub(super) fn before_update(scope: &SkillScope, name: &str) -> Result<Before, String> {
    check_name(name)?;
    let home = home()?;
    reconcile(&home, scope)?;
    let entry = read_lock(scope)?.remove(name);
    let folder = scope.skills_dir().join(name);
    let snapshot = if folder.is_dir() {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_nanos());
        let tmp = Snapshot(std::env::temp_dir().join(format!(
            "atelier-skill-{}-{stamp}",
            std::process::id()
        )));
        copy_dir(&folder, &tmp.path().join("before"))?;
        Some(tmp)
    } else {
        None
    };
    Ok(Before { entry, snapshot })
}

/// Call after a successful update: records a content change when the
/// folder hash moved, with the diff against the snapshot. True when it did.
pub(super) fn after_update(
    scope: &SkillScope,
    name: &str,
    before: Before,
) -> Result<bool, String> {
    let home = home()?;
    record_update(&home, scope, name, before)
}

fn record_update(
    home: &Path,
    scope: &SkillScope,
    name: &str,
    before: Before,
) -> Result<bool, String> {
    let Some(after) = read_lock(scope)?.remove(name) else {
        return Ok(false);
    };
    let mut seen = read_seen(home, scope);
    seen.insert(name.to_string(), after.clone());
    let changed = before.entry.as_ref().is_some_and(|old| old.hash != after.hash);
    if let Some(old) = before.entry.filter(|_| changed) {
        let patch = match &before.snapshot {
            Some(tmp) => Some(diff_folders(
                &tmp.path().join("before"),
                &scope.skills_dir().join(name),
            )?),
            None => None,
        };
        append_change(
            home,
            scope,
            name,
            ChangeRecord {
                at: now(),
                old_commit: old.commit,
                new_commit: after.commit.clone(),
                old_hash: old.hash,
                new_hash: after.hash.clone(),
                patch_file: None,
                via: "atelier".into(),
                viewed: false,
            },
            patch.as_deref().filter(|p| !p.is_empty()),
        )?;
    }
    write_json(&seen_path(home, scope), &seen)?;
    Ok(changed)
}

/// How long an unopened content change keeps its mark in the list.
const UNVIEWED_DAYS: i64 = 7;

fn unviewed(home: &Path, scope: &SkillScope) -> Result<Vec<String>, String> {
    reconcile(home, scope)?;
    let cutoff = chrono::Utc::now() - chrono::Duration::days(UNVIEWED_DAYS);
    let Ok(dirs) = fs::read_dir(store_dir(home, scope).join("changes")) else {
        return Ok(Vec::new());
    };
    let mut names: Vec<String> = dirs
        .flatten()
        .filter(|dir| {
            read_index(&dir.path()).iter().any(|record| {
                !record.viewed
                    && chrono::DateTime::parse_from_rfc3339(&record.at)
                        .is_ok_and(|at| at >= cutoff)
            })
        })
        .filter_map(|dir| dir.file_name().to_str().map(str::to_string))
        .collect();
    names.sort();
    Ok(names)
}

/// Skills with a content change from the last week that the owner has not
/// opened yet. Also notices updates run outside Atelier.
#[tauri::command]
pub async fn list_unviewed_skill_changes(
    workspace_path: Option<String>,
) -> Result<Vec<String>, String> {
    let home = home()?;
    let scope = SkillScope::resolve_with_home(workspace_path.as_deref(), home.clone())?;
    unviewed(&home, &scope)
}

#[tauri::command]
pub async fn mark_skill_changes_viewed(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<(), String> {
    check_name(&skill_name)?;
    let home = home()?;
    let scope = SkillScope::resolve_with_home(workspace_path.as_deref(), home.clone())?;
    let dir = changes_dir(&home, &scope, &skill_name);
    let mut index = read_index(&dir);
    if index.iter().all(|record| record.viewed) {
        return Ok(());
    }
    for record in &mut index {
        record.viewed = true;
    }
    write_json(&dir.join("index.json"), &index)
}

fn copy_dir(from: &Path, to: &Path) -> Result<(), String> {
    fs::create_dir_all(to).map_err(|e| e.to_string())?;
    for entry in fs::read_dir(from).map_err(|e| e.to_string())?.flatten() {
        let kind = entry.file_type().map_err(|e| e.to_string())?;
        let target = to.join(entry.file_name());
        if kind.is_dir() {
            copy_dir(&entry.path(), &target)?;
        } else if kind.is_file() {
            fs::copy(entry.path(), &target).map_err(|e| e.to_string())?;
        }
        // Symlinks inside a skill folder are skipped: the diff is about
        // the skill's own text.
    }
    Ok(())
}

/// Unified diff of two folders with `a/` and `b/` labels, as git prints it.
fn diff_folders(old: &Path, new: &Path) -> Result<String, String> {
    let output = Command::new("git")
        .args(["diff", "--no-index", "--no-color", "--no-ext-diff", "--"])
        .arg(old)
        .arg(new)
        .output()
        .map_err(|e| format!("Failed to run git diff: {e}"))?;
    // Exit 1 = the folders differ.
    if !matches!(output.status.code(), Some(0 | 1)) {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
    }
    let text = String::from_utf8_lossy(&output.stdout);
    // git prints the absolute paths after a/ and b/; keep them relative.
    let strip = |p: &Path| p.display().to_string().trim_start_matches('/').to_string() + "/";
    Ok(text.replace(&strip(old), "").replace(&strip(new), ""))
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeView {
    at: String,
    old_commit: Option<String>,
    new_commit: Option<String>,
    via: String,
    patch: Option<String>,
    patch_truncated: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SkillChanges {
    installed_at: Option<String>,
    source: Option<String>,
    changes: Vec<ChangeView>,
}

#[tauri::command]
pub async fn get_skill_changes(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<SkillChanges, String> {
    check_name(&skill_name)?;
    let home = home()?;
    let scope = SkillScope::resolve_with_home(workspace_path.as_deref(), home.clone())?;
    reconcile(&home, &scope)?;
    let entry = read_lock(&scope)?.remove(&skill_name);
    let dir = changes_dir(&home, &scope, &skill_name);
    let changes = read_index(&dir)
        .into_iter()
        .map(|record| {
            let mut patch = record
                .patch_file
                .as_ref()
                .and_then(|file| fs::read_to_string(dir.join(file)).ok());
            let mut patch_truncated = false;
            if let Some(text) = patch.as_mut().filter(|t| t.len() > MAX_PATCH_BYTES) {
                let mut cut = MAX_PATCH_BYTES;
                while !text.is_char_boundary(cut) {
                    cut -= 1;
                }
                text.truncate(cut);
                patch_truncated = true;
            }
            ChangeView {
                at: record.at,
                old_commit: record.old_commit,
                new_commit: record.new_commit,
                via: record.via,
                patch,
                patch_truncated,
            }
        })
        .collect();
    Ok(SkillChanges {
        installed_at: entry.as_ref().and_then(|e| e.installed_at.clone()),
        source: entry.map(|e| e.source),
        changes,
    })
}

// ---------------------------------------------------------------- preview

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PreviewCommit {
    sha: String,
    subject: String,
    date: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PreviewFile {
    /// Relative to the skill's folder.
    path: String,
    status: String,
    /// Absent for binary files and for diffs GitHub deems too large.
    patch: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdatePreview {
    source: String,
    base: String,
    head: Option<String>,
    compare_url: String,
    /// Commits that touched the skill's folder, newest first.
    commits: Vec<PreviewCommit>,
    files: Vec<PreviewFile>,
    /// GitHub lists at most 300 files per compare; past that some are missing.
    truncated: bool,
}

/// `gh auth token` when the GitHub CLI is signed in: 5000 calls an hour
/// instead of 60. The token goes only to api.github.com.
fn github_token() -> Option<String> {
    ["gh", "/opt/homebrew/bin/gh", "/usr/local/bin/gh"]
        .iter()
        .find_map(|gh| {
            let output = Command::new(gh).args(["auth", "token"]).output().ok()?;
            let token = String::from_utf8(output.stdout).ok()?.trim().to_string();
            (output.status.success() && !token.is_empty()).then_some(token)
        })
}

fn check_repo(source: &str) -> Result<(), String> {
    let ok = source.split('/').count() == 2
        && source
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.' | '/'));
    if ok {
        Ok(())
    } else {
        Err(format!("Not a GitHub owner/repo: {source:?}"))
    }
}

async fn github_get(client: &reqwest::Client, token: &Option<String>, url: &str) -> Result<Value, String> {
    let mut request = client
        .get(url)
        .header("Accept", "application/vnd.github+json")
        .header("User-Agent", "atelier-desktop");
    if let Some(token) = token {
        request = request.bearer_auth(token);
    }
    let response = request.send().await.map_err(|_| "Could not reach GitHub".to_string())?;
    let status = response.status();
    if !status.is_success() {
        // Fixed phrases only: the body is upstream text.
        return Err(match status.as_u16() {
            403 | 429 => "GitHub rate limit reached; try again later".into(),
            404 => "GitHub could not find that repo or commit".into(),
            code => format!("GitHub answered HTTP {code}"),
        });
    }
    response.json().await.map_err(|_| "GitHub sent an unreadable answer".to_string())
}

#[tauri::command]
pub async fn preview_skill_update(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<UpdatePreview, String> {
    check_name(&skill_name)?;
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    let entry = read_lock(&scope)?
        .remove(&skill_name)
        .ok_or_else(|| format!("{skill_name} is not installed through skills.sh"))?;
    check_repo(&entry.source)?;
    let base = entry
        .commit
        .clone()
        .ok_or_else(|| "The lock records no commit for this skill, so there is nothing to compare from".to_string())?;
    let folder = repo_folder(&entry.skill_path).to_string();
    let client = reqwest::Client::new();
    let token = github_token();

    let compare = github_get(
        &client,
        &token,
        &format!("https://api.github.com/repos/{}/compare/{base}...HEAD", entry.source),
    )
    .await?;

    // Commits that touched the folder: the path-filtered commit list,
    // narrowed to those inside base...HEAD.
    let in_range: HashSet<&str> = compare["commits"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|c| c["sha"].as_str())
        .collect();
    let mut commits = Vec::new();
    if !in_range.is_empty() {
        let mut url = format!(
            "https://api.github.com/repos/{}/commits?per_page=100",
            entry.source
        );
        if !folder.is_empty() {
            url.push_str("&path=");
            url.push_str(&folder);
        }
        let listed = github_get(&client, &token, &url).await?;
        for commit in listed.as_array().into_iter().flatten() {
            let Some(sha) = commit["sha"].as_str().filter(|s| in_range.contains(s)) else {
                continue;
            };
            let message = commit["commit"]["message"].as_str().unwrap_or_default();
            commits.push(PreviewCommit {
                sha: sha.chars().take(7).collect(),
                subject: message.lines().next().unwrap_or_default().to_string(),
                date: commit["commit"]["committer"]["date"].as_str().map(str::to_string),
            });
        }
    }

    let mut files: Vec<PreviewFile> = compare["files"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|file| {
            let path = within(&folder, file["filename"].as_str()?)?;
            Some(PreviewFile {
                path: path.to_string(),
                status: file["status"].as_str().unwrap_or("modified").to_string(),
                patch: file["patch"].as_str().map(str::to_string),
            })
        })
        .collect();
    // SKILL.md first: it is what the agent reads.
    files.sort_by_key(|f| (f.path != "SKILL.md", f.path.clone()));

    let head = compare["commits"]
        .as_array()
        .and_then(|c| c.last())
        .and_then(|c| c["sha"].as_str())
        .map(str::to_string);
    let truncated = compare["files"].as_array().is_some_and(|f| f.len() >= 300);
    Ok(UpdatePreview {
        compare_url: format!("https://github.com/{}/compare/{base}...{}", entry.source, head.as_deref().unwrap_or("HEAD")),
        source: entry.source,
        base,
        head,
        commits,
        files,
        truncated,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_lock(scope: &SkillScope, skills: &[(&str, &str, &str)]) {
        let hash_key = if scope.is_workspace() {
            "computedHash"
        } else {
            "skillFolderHash"
        };
        let skills: serde_json::Map<String, Value> = skills
            .iter()
            .map(|(name, hash, commit)| {
                (
                    (*name).to_string(),
                    serde_json::json!({
                        "source": "o/r", "skillPath": format!("skills/{name}/SKILL.md"),
                        hash_key: hash, "commit": commit,
                        "installedAt": "2026-09-10T00:00:00.000Z",
                    }),
                )
            })
            .collect();
        let lock_file = scope.lock_path();
        fs::create_dir_all(lock_file.parent().unwrap()).unwrap();
        fs::write(
            lock_file,
            serde_json::json!({ "version": 3, "skills": skills }).to_string(),
        )
        .unwrap();
    }

    #[test]
    fn narrows_repo_paths_to_the_skill_folder() {
        assert_eq!(repo_folder("skills/tdd/SKILL.md"), "skills/tdd");
        assert_eq!(repo_folder("SKILL.md"), "");
        assert_eq!(within("skills/tdd", "skills/tdd/SKILL.md"), Some("SKILL.md"));
        assert_eq!(within("skills/tdd", "skills/tdd-extra/SKILL.md"), None);
        assert_eq!(within("", "README.md"), Some("README.md"));
        assert!(check_repo("tt-a1i/archify").is_ok());
        assert!(check_repo("a/b/c").is_err());
        assert!(check_repo("a/b?x=1").is_err());
    }

    #[test]
    fn records_content_changes_but_not_hashless_runs() {
        let _guard = crate::features::skills::TEST_HOME.lock().unwrap();
        let home = std::env::temp_dir().join(format!("atelier-changes-{}", std::process::id()));
        let _ = fs::remove_dir_all(&home);
        let scope = SkillScope::Global(home.clone());
        let folder = home.join(".agents/skills/tdd");
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join("SKILL.md"), "old line\n").unwrap();
        write_lock(&scope, &[("tdd", "h1", "c1"), ("grill", "g1", "c1")]);

        // First look: everything is a first sighting, nothing recorded.
        reconcile(&home, &scope).unwrap();
        assert!(read_index(&changes_dir(&home, &scope, "tdd")).is_empty());

        // An Atelier update that moves the hash stores the diff.
        std::env::set_var("HOME", &home);
        let before = before_update(&scope, "tdd").unwrap();
        fs::write(folder.join("SKILL.md"), "new line\n").unwrap();
        write_lock(&scope, &[("tdd", "h2", "c2"), ("grill", "g1", "c1")]);
        assert!(after_update(&scope, "tdd", before).unwrap());
        let index = read_index(&changes_dir(&home, &scope, "tdd"));
        assert_eq!(index.len(), 1);
        assert_eq!(index[0].via, "atelier");
        let patch = fs::read_to_string(
            changes_dir(&home, &scope, "tdd").join(index[0].patch_file.as_ref().unwrap()),
        )
        .unwrap();
        assert!(patch.contains("-old line") && patch.contains("+new line"), "{patch}");
        assert!(patch.contains("a/SKILL.md"), "labels stay relative: {patch}");
        assert!(!patch.contains(&home.display().to_string()));

        // A run that only moves the commit (same folder hash) is no change.
        let before = before_update(&scope, "tdd").unwrap();
        write_lock(&scope, &[("tdd", "h2", "c3"), ("grill", "g1", "c1")]);
        assert!(!after_update(&scope, "tdd", before).unwrap());
        assert_eq!(read_index(&changes_dir(&home, &scope, "tdd")).len(), 1);

        // A terminal update is found on the next look, without a diff.
        write_lock(&scope, &[("tdd", "h2", "c3"), ("grill", "g2", "c3")]);
        reconcile(&home, &scope).unwrap();
        let grill = read_index(&changes_dir(&home, &scope, "grill"));
        assert_eq!(grill.len(), 1);
        assert_eq!(grill[0].via, "outside");
        assert!(grill[0].patch_file.is_none());

        // Both stay marked until their Changes tab is opened.
        assert_eq!(unviewed(&home, &scope).unwrap(), ["grill", "tdd"]);
        tauri::async_runtime::block_on(mark_skill_changes_viewed("tdd".into(), None)).unwrap();
        assert_eq!(unviewed(&home, &scope).unwrap(), ["grill"]);

        // Only the newest five survive, patches of the dropped ones removed.
        for n in 3..10 {
            write_lock(&scope, &[("tdd", &format!("h{n}"), "c"), ("grill", "g2", "c3")]);
            reconcile(&home, &scope).unwrap();
        }
        assert_eq!(read_index(&changes_dir(&home, &scope, "tdd")).len(), KEEP);
        let patches = fs::read_dir(changes_dir(&home, &scope, "tdd"))
            .unwrap()
            .flatten()
            .filter(|e| e.path().extension().is_some_and(|x| x == "patch"))
            .count();
        assert_eq!(patches, 0);

        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn reads_workspace_skills_lock_with_computed_hash_and_separate_store() {
        let base = std::env::temp_dir().join(format!("atelier-ws-changes-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let home = base.join("home");
        let ws = base.join("ws");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(ws.join(".agents/skills/tdd")).unwrap();
        let canon_ws = fs::canonicalize(&ws).unwrap();
        let scope = SkillScope::Workspace(canon_ws.clone());
        let global_scope = SkillScope::Global(home.clone());

        write_lock(&scope, &[("tdd", "comp1", "c1")]);
        let entries = read_lock(&scope).unwrap();
        assert_eq!(entries["tdd"].hash, "comp1");
        assert_ne!(
            store_dir(&home, &scope),
            store_dir(&home, &global_scope)
        );
        reconcile(&home, &scope).unwrap();
        assert!(seen_path(&home, &scope).is_file());
        assert!(!seen_path(&home, &global_scope).exists());

        let _ = fs::remove_dir_all(&base);
    }
}

#[cfg(test)]
mod live {
    /// Reads the real lock and asks GitHub: run by hand with
    /// `SKILL=<name> cargo test live_preview -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn live_preview() {
        let name = std::env::var("SKILL").unwrap_or_else(|_| "archify".into());
        let preview = tauri::async_runtime::block_on(super::preview_skill_update(name, None)).unwrap();
        println!("{}", serde_json::to_string_pretty(&preview).unwrap().chars().take(3000).collect::<String>());
    }
}
