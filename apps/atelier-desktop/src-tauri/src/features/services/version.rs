use std::cmp::Ordering;
use std::collections::HashMap;
use std::hash::{Hash, Hasher};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use serde::{Deserialize, Serialize};
use tokio::process::Command;
use tokio::task::JoinSet;

use super::registry::{
    atelier_dir, expand_home, is_valid_github_repo, is_valid_npm_package, ServiceDef,
};

const HTTP_TIMEOUT: Duration = Duration::from_secs(4);
const CMD_TIMEOUT: Duration = Duration::from_secs(3);
/// Remote registry data stays cached on disk for 6 hours unless force-refreshed.
const REMOTE_STALE_AFTER_MS: i64 = 6 * 60 * 60 * 1000;
/// Local CLI commands (`--version`) stay cached in memory for 5 minutes so 5s polling is free.
const CMD_CACHE_TTL: Duration = Duration::from_secs(5 * 60);
/// Failed remote checks back off for 5 minutes without overwriting any cached latest version.
const FAILURE_BACKOFF: Duration = Duration::from_secs(5 * 60);

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ServiceVersionInfo {
    pub current: Option<String>,
    pub latest: Option<String>,
    pub update_available: bool,
    pub package: Option<String>,
    pub release_url: Option<String>,
    pub checked_at_ms: Option<i64>,
}

#[derive(Debug, Clone)]
struct CmdCacheEntry {
    version: Option<String>,
    fetched_at: Instant,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct CachedRemoteVersion {
    latest: Option<String>,
    release_url: Option<String>,
    checked_at_ms: i64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum RemoteTarget {
    Npm { package: String, tag: String },
    Github { repo: String },
}

impl RemoteTarget {
    fn from_def(def: &ServiceDef) -> Option<Self> {
        let spec = def.version.as_ref()?;
        if let Some(repo) = spec.github.as_deref() {
            if is_valid_github_repo(repo) {
                return Some(Self::Github {
                    repo: repo.to_string(),
                });
            }
        }
        if let Some(package) = spec.npm.as_deref() {
            if is_valid_npm_package(package) {
                let tag = spec
                    .tag
                    .as_deref()
                    .map(str::trim)
                    .filter(|t| !t.is_empty())
                    .unwrap_or("latest")
                    .to_string();
                return Some(Self::Npm {
                    package: package.to_string(),
                    tag,
                });
            }
        }
        None
    }

    fn cache_key(&self) -> String {
        match self {
            Self::Npm { package, tag } => format!("npm:{package}@{tag}"),
            Self::Github { repo } => format!("github:{repo}"),
        }
    }

    fn package_label(&self) -> String {
        match self {
            Self::Npm { package, tag } => {
                if tag == "latest" {
                    format!("npm:{package}")
                } else {
                    format!("npm:{package}@{tag}")
                }
            }
            Self::Github { repo } => format!("github:{repo}"),
        }
    }

    fn default_release_url(&self) -> String {
        match self {
            Self::Npm { package, .. } => format!("https://www.npmjs.com/package/{package}"),
            Self::Github { repo } => format!("https://github.com/{repo}/releases/latest"),
        }
    }
}

fn cmd_cache() -> &'static Mutex<HashMap<String, CmdCacheEntry>> {
    static CACHE: OnceLock<Mutex<HashMap<String, CmdCacheEntry>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

fn failure_backoff_cache() -> &'static Mutex<HashMap<String, Instant>> {
    static CACHE: OnceLock<Mutex<HashMap<String, Instant>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

pub fn invalidate_cmd_cache(service_id: Option<&str>) {
    let Ok(mut map) = cmd_cache().lock() else {
        return;
    };
    match service_id {
        Some(id) => {
            let prefix = format!("{id}\0");
            map.retain(|key, _| !key.starts_with(&prefix));
        }
        None => map.clear(),
    }
}

fn clear_failure_backoff() {
    if let Ok(mut map) = failure_backoff_cache().lock() {
        map.clear();
    }
}

fn in_failure_backoff(cache_key: &str) -> bool {
    let Ok(map) = failure_backoff_cache().lock() else {
        return false;
    };
    map.get(cache_key)
        .is_some_and(|at| at.elapsed() < FAILURE_BACKOFF)
}

fn record_failure(cache_key: &str) {
    if let Ok(mut map) = failure_backoff_cache().lock() {
        map.insert(cache_key.to_string(), Instant::now());
    }
}

fn clear_failure(cache_key: &str) {
    if let Ok(mut map) = failure_backoff_cache().lock() {
        map.remove(cache_key);
    }
}

/// Extracts the first `major.minor[.patch][-prerelease]` version token from text.
pub fn extract_version(raw: &str) -> Option<String> {
    for word in raw.split_whitespace() {
        let trimmed = word
            .trim_start_matches(['v', 'V', '^', '~', '=', '(', '['])
            .trim_end_matches([',', ';', ')', ']', '.']);
        let main = trimmed.split_once('+').map_or(trimmed, |(left, _)| left);
        if parse_semver(main).is_some() {
            return Some(main.to_string());
        }
    }
    None
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct ParsedSemver<'a> {
    major: u64,
    minor: u64,
    patch: u64,
    pre: Option<&'a str>,
}

fn parse_semver(input: &str) -> Option<ParsedSemver<'_>> {
    let trimmed = input
        .trim()
        .trim_start_matches(['v', 'V'])
        .split_once('+')
        .map_or_else(|| input.trim().trim_start_matches(['v', 'V']), |(left, _)| left);

    let (core, pre) = match trimmed.split_once('-') {
        Some((c, p)) => {
            if p.is_empty()
                || p.split('.').any(|seg| {
                    seg.is_empty()
                        || !seg
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
                })
            {
                return None;
            }
            (c, Some(p))
        }
        None => (trimmed, None),
    };

    let mut parts = core.split('.');
    let major = parse_numeric_part(parts.next()?)?;
    let minor = parse_numeric_part(parts.next()?)?;
    let patch = match parts.next() {
        Some(p) => parse_numeric_part(p)?,
        None => 0,
    };
    if parts.next().is_some() {
        return None;
    }

    Some(ParsedSemver {
        major,
        minor,
        patch,
        pre,
    })
}

fn parse_numeric_part(part: &str) -> Option<u64> {
    if part.is_empty() || !part.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    part.parse::<u64>().ok()
}

fn compare_pre_identifiers(a: &str, b: &str) -> Ordering {
    let a_parts: Vec<&str> = a.split('.').collect();
    let b_parts: Vec<&str> = b.split('.').collect();

    for (pa, pb) in a_parts.iter().zip(&b_parts) {
        let ord = match (parse_numeric_part(pa), parse_numeric_part(pb)) {
            (Some(na), Some(nb)) => na.cmp(&nb),
            (Some(_), None) => Ordering::Less,
            (None, Some(_)) => Ordering::Greater,
            (None, None) => pa.cmp(pb),
        };
        if ord != Ordering::Equal {
            return ord;
        }
    }

    a_parts.len().cmp(&b_parts.len())
}

/// Compares two version strings according to SemVer 2.0.0 rules.
pub fn compare_versions(a: &str, b: &str) -> Option<Ordering> {
    let va = parse_semver(a)?;
    let vb = parse_semver(b)?;

    let core_ord = (va.major, va.minor, va.patch).cmp(&(vb.major, vb.minor, vb.patch));
    if core_ord != Ordering::Equal {
        return Some(core_ord);
    }

    Some(match (va.pre, vb.pre) {
        (None, None) => Ordering::Equal,
        (None, Some(_)) => Ordering::Greater,
        (Some(_), None) => Ordering::Less,
        (Some(pa), Some(pb)) => compare_pre_identifiers(pa, pb),
    })
}

pub fn is_update_available(current: Option<&str>, latest: Option<&str>) -> bool {
    match (current, latest) {
        (Some(c), Some(l)) => compare_versions(l, c) == Some(Ordering::Greater),
        _ => false,
    }
}

pub fn read_npm_installed(dir: &Path, pkg: &str) -> Option<String> {
    if !is_valid_npm_package(pkg) {
        return None;
    }

    let mut installed_pkg_dir = dir.join("node_modules");
    for segment in pkg.split('/') {
        installed_pkg_dir.push(segment);
    }
    let installed_manifest = installed_pkg_dir.join("package.json");
    if let Ok(raw) = std::fs::read_to_string(&installed_manifest) {
        if let Ok(json) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(ver) = json.get("version").and_then(|v| v.as_str()) {
                if let Some(extracted) = extract_version(ver) {
                    return Some(extracted);
                }
            }
        }
    }

    let root_manifest = dir.join("package.json");
    let raw = std::fs::read_to_string(&root_manifest).ok()?;
    let json = serde_json::from_str::<serde_json::Value>(&raw).ok()?;
    for section in ["dependencies", "devDependencies"] {
        if let Some(ver) = json
            .get(section)
            .and_then(|deps| deps.get(pkg))
            .and_then(|v| v.as_str())
        {
            if let Some(extracted) = extract_version(ver) {
                return Some(extracted);
            }
        }
    }
    None
}

async fn run_version_cmd(
    def_id: &str,
    cmd: &str,
    cwd: Option<&Path>,
    force: bool,
) -> Option<String> {
    let cwd_str = cwd.map(|p| p.display().to_string()).unwrap_or_default();
    let cache_key = format!("{def_id}\0{cmd}\0{cwd_str}");

    if !force {
        if let Ok(map) = cmd_cache().lock() {
            if let Some(entry) = map.get(&cache_key) {
                if entry.fetched_at.elapsed() < CMD_CACHE_TTL {
                    return entry.version.clone();
                }
            }
        }
    }

    let mut command = Command::new("/bin/sh");
    command
        .args(["-c", cmd])
        .kill_on_drop(true)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        // CLI tools like `supabase --version` print update notices on stderr.
        .stderr(Stdio::null());
    if let Some(dir) = cwd.filter(|p| p.exists()) {
        command.current_dir(dir);
    }

    let version = match tokio::time::timeout(CMD_TIMEOUT, command.output()).await {
        Ok(Ok(output)) if output.status.success() => {
            let stdout = String::from_utf8_lossy(&output.stdout);
            extract_version(&stdout)
        }
        _ => None,
    };

    if let Ok(mut map) = cmd_cache().lock() {
        map.insert(
            cache_key,
            CmdCacheEntry {
                version: version.clone(),
                fetched_at: Instant::now(),
            },
        );
    }
    version
}

fn cache_path_for(cache_key: &str) -> PathBuf {
    let safe_prefix: String = cache_key
        .chars()
        .take(36)
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect();
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    cache_key.hash(&mut hasher);
    atelier_dir()
        .join("cache")
        .join("versions")
        .join(format!("{}-{:x}.json", safe_prefix, hasher.finish()))
}

fn read_remote_cache(path: &Path) -> Option<CachedRemoteVersion> {
    let raw = std::fs::read_to_string(path).ok()?;
    serde_json::from_str::<CachedRemoteVersion>(&raw).ok()
}

fn write_remote_cache(path: &Path, entry: &CachedRemoteVersion) {
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Ok(json) = serde_json::to_string(entry) {
        let _ = std::fs::write(path, json);
    }
}

fn is_remote_stale(entry: &CachedRemoteVersion, now_ms: i64) -> bool {
    let age = now_ms.saturating_sub(entry.checked_at_ms);
    entry.checked_at_ms > now_ms || age > REMOTE_STALE_AFTER_MS
}

fn parse_npm_dist_tags(json: &serde_json::Value, tag: &str) -> Option<String> {
    json.get(tag).and_then(|v| v.as_str()).and_then(extract_version)
}

fn parse_github_latest(json: &serde_json::Value, fallback_url: &str) -> Option<(String, String)> {
    let latest = json
        .get("tag_name")
        .and_then(|v| v.as_str())
        .and_then(extract_version)?;
    let release_url = json
        .get("html_url")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|url| url.starts_with("https://"))
        .unwrap_or(fallback_url)
        .to_string();
    Some((latest, release_url))
}

async fn fetch_remote(
    client: &reqwest::Client,
    target: &RemoteTarget,
) -> Option<(String, String)> {
    match target {
        RemoteTarget::Npm { package, tag } => {
            let encoded = package.replace('/', "%2F");
            let url = format!("https://registry.npmjs.org/-/package/{encoded}/dist-tags");
            let response = client
                .get(url)
                .header(reqwest::header::ACCEPT, "application/json")
                .timeout(HTTP_TIMEOUT)
                .send()
                .await
                .ok()?;
            if !response.status().is_success() {
                return None;
            }
            let json = response.json::<serde_json::Value>().await.ok()?;
            let latest = parse_npm_dist_tags(&json, tag)?;
            Some((latest, target.default_release_url()))
        }
        RemoteTarget::Github { repo } => {
            let url = format!("https://api.github.com/repos/{repo}/releases/latest");
            let response = client
                .get(url)
                .header(reqwest::header::USER_AGENT, "atelier-desktop")
                .header(reqwest::header::ACCEPT, "application/vnd.github+json")
                .timeout(HTTP_TIMEOUT)
                .send()
                .await
                .ok()?;
            if !response.status().is_success() {
                return None;
            }
            let json = response.json::<serde_json::Value>().await.ok()?;
            parse_github_latest(&json, &target.default_release_url())
        }
    }
}

async fn resolve_remote(
    client: &reqwest::Client,
    target: &RemoteTarget,
    force: bool,
) -> Option<CachedRemoteVersion> {
    let key = target.cache_key();
    let path = cache_path_for(&key);
    let cached = read_remote_cache(&path);
    let now_ms = Utc::now().timestamp_millis();

    let needs_refresh = force
        || cached
            .as_ref()
            .is_none_or(|entry| entry.latest.is_none() || is_remote_stale(entry, now_ms));

    if !needs_refresh {
        return cached;
    }
    if !force && in_failure_backoff(&key) {
        return cached;
    }

    if let Some((latest, release_url)) = fetch_remote(client, target).await {
        clear_failure(&key);
        let entry = CachedRemoteVersion {
            latest: Some(latest),
            release_url: Some(release_url),
            checked_at_ms: Utc::now().timestamp_millis(),
        };
        write_remote_cache(&path, &entry);
        Some(entry)
    } else {
        // Keep previously cached remote data intact when offline or rate-limited.
        record_failure(&key);
        cached
    }
}

async fn resolve_local(def: &ServiceDef, force: bool) -> Option<String> {
    let spec = def.version.as_ref()?;
    let resolved_dir = spec
        .dir
        .as_deref()
        .or(def.cwd.as_deref())
        .map(expand_home);

    if let Some(cmd) = spec.cmd.as_deref().map(str::trim).filter(|c| !c.is_empty()) {
        return run_version_cmd(&def.id, cmd, resolved_dir.as_deref(), force).await;
    }
    if let Some(pkg) = spec.npm.as_deref() {
        let dir = resolved_dir?;
        let pkg = pkg.to_string();
        return tokio::task::spawn_blocking(move || read_npm_installed(&dir, &pkg))
            .await
            .ok()
            .flatten();
    }
    None
}

pub fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::limited(5))
        .build()
        .unwrap_or_default()
}

pub async fn resolve_all(
    client: &reqwest::Client,
    defs: &[ServiceDef],
    force: bool,
) -> Vec<Option<ServiceVersionInfo>> {
    let mut unique_targets: HashMap<String, RemoteTarget> = HashMap::new();
    let targets_per_def: Vec<Option<RemoteTarget>> = defs
        .iter()
        .map(|def| {
            let target = RemoteTarget::from_def(def);
            if let Some(t) = &target {
                unique_targets
                    .entry(t.cache_key())
                    .or_insert_with(|| t.clone());
            }
            target
        })
        .collect();

    let mut remote_jobs = JoinSet::new();
    for (key, target) in unique_targets {
        let client = client.clone();
        remote_jobs.spawn(async move {
            let resolved = resolve_remote(&client, &target, force).await;
            (key, resolved)
        });
    }

    let mut local_jobs = JoinSet::new();
    for (index, def) in defs.iter().enumerate() {
        if def.version.is_some() {
            let def = def.clone();
            local_jobs.spawn(async move { (index, resolve_local(&def, force).await) });
        }
    }

    let mut remote_results: HashMap<String, Option<CachedRemoteVersion>> = HashMap::new();
    while let Some(res) = remote_jobs.join_next().await {
        if let Ok((key, resolved)) = res {
            remote_results.insert(key, resolved);
        }
    }

    let mut local_results: Vec<Option<String>> = vec![None; defs.len()];
    while let Some(res) = local_jobs.join_next().await {
        if let Ok((index, current)) = res {
            local_results[index] = current;
        }
    }

    defs.iter()
        .enumerate()
        .map(|(index, def)| {
            def.version.as_ref()?;
            let current = local_results[index].clone();
            let target = targets_per_def[index].as_ref();
            let remote = target
                .and_then(|t| remote_results.get(&t.cache_key()))
                .and_then(|opt| opt.as_ref());

            let latest = remote.and_then(|r| r.latest.clone());
            let release_url = remote
                .and_then(|r| r.release_url.clone())
                .or_else(|| target.map(RemoteTarget::default_release_url));
            let package = target.map(RemoteTarget::package_label);
            let checked_at_ms = remote.map(|r| r.checked_at_ms);
            let update_available = is_update_available(current.as_deref(), latest.as_deref());

            Some(ServiceVersionInfo {
                current,
                latest,
                update_available,
                package,
                release_url,
                checked_at_ms,
            })
        })
        .collect()
}

pub async fn refresh_all(client: &reqwest::Client, defs: &[ServiceDef]) {
    invalidate_cmd_cache(None);
    clear_failure_backoff();
    let _ = resolve_all(client, defs, true).await;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_versions_from_cli_and_manifest_strings() {
        assert_eq!(extract_version("0.1.205\n").as_deref(), Some("0.1.205"));
        assert_eq!(extract_version("2.117.0").as_deref(), Some("2.117.0"));
        assert_eq!(
            extract_version("stripe version 1.50.11\n").as_deref(),
            Some("1.50.11")
        );
        assert_eq!(extract_version("v1.56.3").as_deref(), Some("1.56.3"));
        assert_eq!(extract_version("^0.1.205").as_deref(), Some("0.1.205"));
        assert_eq!(
            extract_version("4.0.0-next.116").as_deref(),
            Some("4.0.0-next.116")
        );
        assert_eq!(extract_version("1.2.3+build.9").as_deref(), Some("1.2.3"));
        assert_eq!(extract_version("not a version"), None);
        assert_eq!(extract_version(""), None);
    }

    #[test]
    fn compares_semver_and_detects_updates() {
        assert!(is_update_available(Some("0.1.199"), Some("0.1.205")));
        assert!(is_update_available(Some("2.117.0"), Some("3.6.0")));
        assert!(is_update_available(Some("1.50.11"), Some("1.56.3")));
        assert!(!is_update_available(Some("0.1.205"), Some("0.1.205")));
        assert!(!is_update_available(Some("0.1.206"), Some("0.1.205")));
        assert!(!is_update_available(None, Some("0.1.205")));
        assert!(!is_update_available(Some("0.1.199"), None));

        assert_eq!(
            compare_versions("1.0.0", "1.0.0-beta.1"),
            Some(Ordering::Greater)
        );
        assert_eq!(
            compare_versions("1.0.0-beta.10", "1.0.0-beta.2"),
            Some(Ordering::Greater)
        );
        assert_eq!(
            compare_versions("1.0.0-1", "1.0.0-alpha"),
            Some(Ordering::Less)
        );
    }

    #[test]
    fn reads_installed_npm_versions_and_falls_back_to_manifest() {
        let dir = std::env::temp_dir().join(format!(
            "atelier-version-test-{}",
            uuid::Uuid::new_v4()
        ));
        let omb_dir = dir.join("node_modules").join("openmausbot");
        let scoped_dir = dir
            .join("node_modules")
            .join("@anthropic-ai")
            .join("claude-agent-sdk");
        std::fs::create_dir_all(&omb_dir).unwrap();
        std::fs::create_dir_all(&scoped_dir).unwrap();
        std::fs::write(omb_dir.join("package.json"), r#"{"version":"0.1.205"}"#).unwrap();
        std::fs::write(scoped_dir.join("package.json"), r#"{"version":"0.3.321"}"#).unwrap();
        std::fs::write(
            dir.join("package.json"),
            r#"{"dependencies":{"fallback-pkg":"^2.4.1"},"devDependencies":{"dev-pkg":"~1.9.0"}}"#,
        )
        .unwrap();

        assert_eq!(
            read_npm_installed(&dir, "openmausbot").as_deref(),
            Some("0.1.205")
        );
        assert_eq!(
            read_npm_installed(&dir, "@anthropic-ai/claude-agent-sdk").as_deref(),
            Some("0.3.321")
        );
        assert_eq!(
            read_npm_installed(&dir, "fallback-pkg").as_deref(),
            Some("2.4.1")
        );
        assert_eq!(
            read_npm_installed(&dir, "dev-pkg").as_deref(),
            Some("1.9.0")
        );
        assert_eq!(read_npm_installed(&dir, "../evil"), None);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn parses_npm_and_github_payloads_and_sanitizes_cache_path() {
        let dist = serde_json::json!({"latest": "3.6.0", "next": "4.0.0-next.116"});
        assert_eq!(
            parse_npm_dist_tags(&dist, "latest").as_deref(),
            Some("3.6.0")
        );
        assert_eq!(
            parse_npm_dist_tags(&dist, "next").as_deref(),
            Some("4.0.0-next.116")
        );

        let gh = serde_json::json!({
            "tag_name": "v1.56.3",
            "html_url": "https://github.com/stripe/stripe-cli/releases/tag/v1.56.3"
        });
        assert_eq!(
            parse_github_latest(&gh, "https://github.com/stripe/stripe-cli/releases/latest"),
            Some((
                "1.56.3".into(),
                "https://github.com/stripe/stripe-cli/releases/tag/v1.56.3".into()
            ))
        );

        let bad_url = serde_json::json!({
            "tag_name": "v1.56.3",
            "html_url": "javascript:alert(1)"
        });
        assert_eq!(
            parse_github_latest(
                &bad_url,
                "https://github.com/stripe/stripe-cli/releases/latest"
            ),
            Some((
                "1.56.3".into(),
                "https://github.com/stripe/stripe-cli/releases/latest".into()
            ))
        );

        let p = cache_path_for("npm:@scope/../../pkg@latest");
        let name = p.file_name().unwrap().to_string_lossy();
        assert!(!name.contains('/'));
        assert!(!name.contains(".."));
        assert!(name.ends_with(".json"));
    }
}
