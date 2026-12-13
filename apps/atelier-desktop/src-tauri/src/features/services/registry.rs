use std::collections::BTreeMap;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

/// How a service is run.
/// - `process`: Atelier generates a launchd agent for `cmd` and owns it.
/// - `launchd`: an existing launchd agent identified by `label`.
/// - `remote`: nothing to run locally, only `health` is probed.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ServiceKind {
    Process,
    Launchd,
    Remote,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServiceVersionSpec {
    #[serde(default)]
    pub npm: Option<String>,
    #[serde(default)]
    pub dir: Option<String>,
    #[serde(default)]
    pub github: Option<String>,
    #[serde(default)]
    pub cmd: Option<String>,
    #[serde(default)]
    pub tag: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ServiceDef {
    pub id: String,
    pub kind: ServiceKind,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub group: Option<String>,
    #[serde(default)]
    pub cwd: Option<String>,
    #[serde(default)]
    pub cmd: Option<String>,
    /// Run before unloading, for commands that start detached work (e.g. `supabase start`).
    #[serde(default)]
    pub stop_cmd: Option<String>,
    #[serde(default)]
    pub port: Option<u16>,
    #[serde(default)]
    pub health: Option<String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub label: Option<String>,
    #[serde(default)]
    pub log: Option<String>,
    /// Overrides the icon the UI infers from `kind`/`cmd` (e.g. `database`).
    #[serde(default)]
    pub icon: Option<String>,
    #[serde(default)]
    pub version: Option<ServiceVersionSpec>,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
    #[serde(default)]
    pub keep_alive: bool,
}

/// Which listening sockets a `known` entry describes; every field given must match.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct KnownMatch {
    /// lsof's command name (often cut to 9 chars) or the executable's file name.
    #[serde(default)]
    pub command: Option<String>,
    #[serde(default)]
    pub port: Option<u16>,
    /// launchd job label.
    #[serde(default)]
    pub label: Option<String>,
}

/// A note on a port nobody registered as a service: what it is, which group
/// it belongs to, whether to fold it away.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct KnownListener {
    #[serde(rename = "match")]
    pub matcher: KnownMatch,
    #[serde(default)]
    pub note: Option<String>,
    #[serde(default)]
    pub group: Option<String>,
    #[serde(default)]
    pub hide: Option<bool>,
}

#[derive(Debug, Deserialize)]
struct RegistryFile {
    #[serde(default)]
    services: Vec<ServiceDef>,
    #[serde(default)]
    known: Vec<KnownListener>,
}

const SEED: &str = r#"# Atelier services registry.
# kind: process  -> Atelier runs `cmd` as a launchd agent (dev.atelier.svc.<id>), logs in ~/.atelier/logs/<id>.log
# kind: launchd  -> existing launchd agent `label`
# kind: remote   -> only `health` is probed
# icon (optional): database | container | book-open | cloud | cog | globe | terminal | server | bot,
#   or a site whose favicon to use, e.g. https://stripe.com
# version (optional): { npm: pkg, dir: path } or { cmd: "cli --version", npm: pkg | github: owner/repo }
#   to show the installed version and check for newer releases.
# known: notes on ports no service claims, e.g.
#   - match: { command: socat1, port: 8045 }   # also: label (launchd job)
#     note: what it is
#     group: Antigravity Tools
#     hide: true                              # fold into the hidden list
services:
  - id: vyductan-web
    name: vyductan.dev (local)
    group: vyductan.dev
    kind: process
    cwd: ~/Developer/vyductan/apps/vyductan.dev
    cmd: pnpm dev:web
    port: 3000
    url: http://localhost:3000

  - id: supabase-e2e
    name: Supabase (e2e)
    group: vyductan.dev
    kind: process
    cwd: ~/Developer/vyductan/apps/vyductan.dev/apps/e2e
    cmd: supabase start
    stop_cmd: supabase stop
    port: 55421
    health: http://127.0.0.1:55421/rest/v1/
    url: http://127.0.0.1:55423

  - id: test-lab
    name: Test Lab
    group: tools
    kind: process
    cwd: ~/Developer/vyductan/apps/test-lab
    cmd: pnpm dev
    port: 5180
    url: http://127.0.0.1:5180

  - id: voice-agent
    name: Voice agent gate
    group: tools
    kind: launchd
    label: dev.vyductan.voice-agent
    port: 7860

  - id: vyductan-prod
    name: vyductan.dev (prod)
    group: vyductan.dev
    kind: remote
    health: https://vyductan.dev
    url: https://vyductan.dev
"#;

pub fn atelier_dir() -> PathBuf {
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("/"))
        .join(".atelier")
}

pub fn config_path() -> PathBuf {
    atelier_dir().join("services.yaml")
}

pub fn expand_home(path: &str) -> PathBuf {
    match path.strip_prefix("~/") {
        Some(rest) => dirs::home_dir().unwrap_or_default().join(rest),
        None if path == "~" => dirs::home_dir().unwrap_or_default(),
        None => PathBuf::from(path),
    }
}

/// Reads the registry, writing the seed file on first run.
pub fn load() -> Result<Vec<ServiceDef>, String> {
    load_file().map(|file| file.services)
}

/// Notes on unregistered ports (`known:` in services.yaml).
pub fn load_known() -> Result<Vec<KnownListener>, String> {
    load_file().map(|file| file.known)
}

fn is_valid_segment(s: &str) -> bool {
    !s.is_empty()
        && s != "."
        && s != ".."
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

pub(crate) fn is_valid_npm_package(s: &str) -> bool {
    if let Some(rest) = s.strip_prefix('@') {
        let Some((scope, pkg)) = rest.split_once('/') else {
            return false;
        };
        is_valid_segment(scope) && is_valid_segment(pkg)
    } else {
        is_valid_segment(s)
    }
}

pub(crate) fn is_valid_github_repo(s: &str) -> bool {
    let Some((owner, repo)) = s.split_once('/') else {
        return false;
    };
    is_valid_segment(owner) && is_valid_segment(repo)
}

fn has_non_empty(value: &Option<String>) -> bool {
    value.as_deref().is_some_and(|s| !s.trim().is_empty())
}

fn parse_registry(contents: &str, label: &str) -> Result<RegistryFile, String> {
    let file: RegistryFile =
        serde_yaml::from_str(contents).map_err(|e| format!("{}: {}", label, e))?;

    let mut seen = std::collections::HashSet::new();
    for def in &file.services {
        if !seen.insert(def.id.as_str()) {
            return Err(format!("duplicate service id `{}`", def.id));
        }
        match def.kind {
            ServiceKind::Process if def.cmd.is_none() => {
                return Err(format!("service `{}`: kind process needs `cmd`", def.id))
            }
            ServiceKind::Launchd if def.label.is_none() => {
                return Err(format!("service `{}`: kind launchd needs `label`", def.id))
            }
            ServiceKind::Remote if def.health.is_none() => {
                return Err(format!("service `{}`: kind remote needs `health`", def.id))
            }
            _ => {}
        }
        if let Some(spec) = &def.version {
            if !has_non_empty(&spec.npm) && !has_non_empty(&spec.github) && !has_non_empty(&spec.cmd)
            {
                return Err(format!(
                    "service `{}`: version needs `npm`, `github`, or `cmd`",
                    def.id
                ));
            }
            if let Some(npm) = &spec.npm {
                if !is_valid_npm_package(npm) {
                    return Err(format!(
                        "service `{}`: invalid npm package `{}`",
                        def.id, npm
                    ));
                }
            }
            if let Some(github) = &spec.github {
                if !is_valid_github_repo(github) {
                    return Err(format!(
                        "service `{}`: invalid github repo `{}`",
                        def.id, github
                    ));
                }
            }
            if let Some(tag) = &spec.tag {
                if tag.trim().is_empty() {
                    return Err(format!(
                        "service `{}`: version `tag` cannot be empty",
                        def.id
                    ));
                }
            }
        }
    }

    Ok(file)
}

fn load_file() -> Result<RegistryFile, String> {
    let path = config_path();
    if !path.exists() {
        std::fs::create_dir_all(atelier_dir()).map_err(|e| e.to_string())?;
        std::fs::write(&path, SEED).map_err(|e| e.to_string())?;
    }

    let contents = std::fs::read_to_string(&path).map_err(|e| e.to_string())?;
    parse_registry(&contents, &path.display().to_string())
}

pub fn find(id: &str) -> Result<ServiceDef, String> {
    load()?
        .into_iter()
        .find(|def| def.id == id)
        .ok_or_else(|| format!("unknown service `{}`", id))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_npm_and_cmd_github_version_specs() {
        let yaml = r#"
services:
  - id: omb
    kind: launchd
    label: dev.omb
    version:
      npm: openmausbot
      dir: ~/.atelier/openmausbot/bin
  - id: scoped
    kind: process
    cmd: node srv.js
    version:
      npm: "@anthropic-ai/claude-agent-sdk"
      tag: next
  - id: stripe
    kind: process
    cmd: stripe listen
    version:
      cmd: stripe --version
      github: stripe/stripe-cli
"#;
        let parsed = parse_registry(yaml, "test").unwrap();
        assert_eq!(parsed.services.len(), 3);
        assert_eq!(
            parsed.services[0].version.as_ref().and_then(|v| v.npm.as_deref()),
            Some("openmausbot")
        );
        assert_eq!(
            parsed.services[1].version.as_ref().and_then(|v| v.tag.as_deref()),
            Some("next")
        );
        assert_eq!(
            parsed.services[2]
                .version
                .as_ref()
                .and_then(|v| v.github.as_deref()),
            Some("stripe/stripe-cli")
        );
    }

    #[test]
    fn rejects_empty_and_invalid_version_specs() {
        let empty = "services:\n  - id: a\n    kind: process\n    cmd: run\n    version: {}\n";
        let err = parse_registry(empty, "test").unwrap_err();
        assert!(err.contains("needs `npm`, `github`, or `cmd`"), "{err}");

        let bad_npm =
            "services:\n  - id: a\n    kind: process\n    cmd: run\n    version:\n      npm: ../evil\n";
        let err = parse_registry(bad_npm, "test").unwrap_err();
        assert!(err.contains("invalid npm package"), "{err}");

        let bad_gh =
            "services:\n  - id: a\n    kind: process\n    cmd: run\n    version:\n      github: foo/bar/baz\n";
        let err = parse_registry(bad_gh, "test").unwrap_err();
        assert!(err.contains("invalid github repo"), "{err}");

        let empty_tag =
            "services:\n  - id: a\n    kind: process\n    cmd: run\n    version:\n      npm: supabase\n      tag: \"   \"\n";
        let err = parse_registry(empty_tag, "test").unwrap_err();
        assert!(err.contains("tag"), "{err}");
    }
}
