//! Which installed skills have a newer version upstream, and updating one.
//!
//! skills.sh 1.8 has an unlisted `skills check`: it compares each lock
//! entry's `skillFolderHash` with the folder's current tree hash on GitHub
//! and prints `↑ <name> has an update`, changing nothing. There is no JSON
//! mode, so those lines are the interface. Each check costs one GitHub API
//! call per source repo (60/hour without a token): run it on demand, not on
//! a timer.

use super::commands::run_pnpm_in;
use super::workspaces::SkillScope;

/// `run_pnpm` hands its arguments to `sh -c` unquoted, so a name must not be
/// able to carry shell syntax. skills.sh names are kebab-case anyway.
fn check_safe_name(name: &str) -> Result<(), String> {
    let ok = !name.is_empty()
        && !name.starts_with(['.', '-'])
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.' | ':'));
    if ok {
        Ok(())
    } else {
        Err(format!("Invalid skill name: {name:?}"))
    }
}

fn strip_ansi(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars();
    while let Some(c) = chars.next() {
        if c == '\u{1b}' {
            // CSI: ESC [ params… final byte in @..~
            if chars.next() == Some('[') {
                for c in chars.by_ref() {
                    if ('@'..='~').contains(&c) {
                        break;
                    }
                }
            }
        } else {
            out.push(c);
        }
    }
    out
}

fn parse_outdated(stdout: &str) -> Vec<String> {
    let mut names: Vec<String> = strip_ansi(stdout)
        .lines()
        .filter_map(|line| {
            line.trim()
                .strip_prefix('↑')?
                .trim()
                .strip_suffix("has an update")
                .map(|name| name.trim().to_string())
        })
        .filter(|name| !name.is_empty())
        .collect();
    names.sort();
    names.dedup();
    names
}

fn output_error(output: &std::process::Output) -> String {
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stdout = String::from_utf8_lossy(&output.stdout);
    let text = if stderr.trim().is_empty() { stdout } else { stderr };
    strip_ansi(text.trim())
}

fn has_tracked_skills(lock_path: &std::path::Path) -> bool {
    let Ok(text) = std::fs::read_to_string(lock_path) else {
        return false;
    };
    let Ok(json) = serde_json::from_str::<serde_json::Value>(&text) else {
        return false;
    };
    json.get("skills")
        .and_then(|s| s.as_object())
        .is_some_and(|skills| !skills.is_empty())
}

fn build_check_args(scope: &SkillScope) -> (Vec<&'static str>, Option<&std::path::Path>) {
    match scope {
        SkillScope::Global(_) => (vec!["dlx", "skills", "check", "--global"], None),
        SkillScope::Workspace(ws) => (vec!["dlx", "skills", "check", "--project"], Some(ws)),
    }
}

fn build_update_args<'a>(
    scope: &'a SkillScope,
    skill_name: &'a str,
) -> (Vec<&'a str>, Option<&'a std::path::Path>) {
    match scope {
        SkillScope::Global(_) => (
            vec!["dlx", "skills", "update", skill_name, "--global", "--yes"],
            None,
        ),
        SkillScope::Workspace(ws) => (
            vec!["dlx", "skills", "update", skill_name, "--project", "--yes"],
            Some(ws),
        ),
    }
}

#[tauri::command]
pub async fn check_skill_updates(workspace_path: Option<String>) -> Result<Vec<String>, String> {
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    tokio::task::spawn_blocking(move || {
        if !has_tracked_skills(&scope.lock_path()) {
            return Ok(Vec::new());
        }
        let (args, cwd) = build_check_args(&scope);
        let output = run_pnpm_in(&args, cwd)
            .map_err(|e| format!("Failed to run pnpm dlx skills check: {e}"))?;
        let stdout = String::from_utf8_lossy(&output.stdout);
        let outdated = parse_outdated(&stdout);
        // Like `npm outdated`, it exits 1 when it found updates, so the exit
        // code alone cannot tell "updates found" from a failed check.
        if output.status.success() || !outdated.is_empty() {
            return Ok(outdated);
        }
        let combined = strip_ansi(&format!(
            "{stdout}\n{}",
            String::from_utf8_lossy(&output.stderr)
        ))
        .to_lowercase();
        if combined.contains("no project skills") || combined.contains("no skills found") {
            return Ok(Vec::new());
        }
        Err(output_error(&output))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
/// True when the update changed the skill's files (a content change).
pub async fn update_skill(
    skill_name: String,
    workspace_path: Option<String>,
) -> Result<bool, String> {
    check_safe_name(&skill_name)?;
    let scope = SkillScope::resolve(workspace_path.as_deref())?;
    tokio::task::spawn_blocking(move || {
        let before = super::changes::before_update(&scope, &skill_name)?;
        let (args, cwd) = build_update_args(&scope, &skill_name);
        let output = run_pnpm_in(&args, cwd)
            .map_err(|e| format!("Failed to run pnpm dlx skills update: {e}"))?;
        let stdout = strip_ansi(&String::from_utf8_lossy(&output.stdout));
        // It reports a failed update on stdout and may still exit 0.
        if !output.status.success() || stdout.contains("Failed to update") {
            return Err(output_error(&output));
        }
        // The update itself went through; a failure to record it only costs history.
        match super::changes::after_update(&scope, &skill_name, before) {
            Ok(changed) => Ok(changed),
            Err(e) => {
                eprintln!("Failed to record the content change of {skill_name}: {e}");
                Ok(false)
            }
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_outdated_names_from_check_output() {
        let stdout = "\u{1b}[38;5;145mChecking for skill updates…\u{1b}[0m\n\n\
            \u{1b}[38;5;102mChecking skills from source: tt-a1i/archify\u{1b}[0m\u{1b}[K\n\
            \u{1b}[38;5;145m↑ archify has an update\u{1b}[0m\n\
            ↑ grill-with-docs has an update\n\n\
            1 skill(s) can be updated; run npx skills update to install\n";
        assert_eq!(parse_outdated(stdout), ["archify", "grill-with-docs"]);
        assert!(parse_outdated("✓ All global skills are up to date\n").is_empty());
    }

    #[test]
    fn refuses_names_that_could_reach_the_shell() {
        for bad in ["", "-g", ".x", "a b", "a;rm", "$(x)", "a/b", "`x`"] {
            assert!(check_safe_name(bad).is_err(), "{bad:?} should be rejected");
        }
        assert!(check_safe_name("grill-with-docs").is_ok());
    }

    #[test]
    fn has_tracked_skills_detects_missing_empty_and_populated_locks() {
        let dir = std::env::temp_dir().join(format!("atelier-lock-check-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();

        let lock = dir.join("skills-lock.json");
        assert!(!has_tracked_skills(&lock));

        std::fs::write(&lock, "not valid json").unwrap();
        assert!(!has_tracked_skills(&lock));

        std::fs::write(&lock, r#"{"version":1,"skills":{}}"#).unwrap();
        assert!(!has_tracked_skills(&lock));

        std::fs::write(
            &lock,
            r#"{"version":1,"skills":{"tdd":{"source":"mattpocock/skills","computedHash":"abc"}}}"#,
        )
        .unwrap();
        assert!(has_tracked_skills(&lock));

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn check_and_update_args_pin_scope_flags() {
        let home = std::path::PathBuf::from("/tmp/home");
        let ws = std::path::PathBuf::from("/tmp/ws");
        let global = SkillScope::Global(home);
        let workspace = SkillScope::Workspace(ws.clone());

        let (g_check, g_check_cwd) = build_check_args(&global);
        assert_eq!(g_check, ["dlx", "skills", "check", "--global"]);
        assert_eq!(g_check_cwd, None);

        let (w_check, w_check_cwd) = build_check_args(&workspace);
        assert_eq!(w_check, ["dlx", "skills", "check", "--project"]);
        assert_eq!(w_check_cwd, Some(ws.as_path()));

        let (g_upd, g_upd_cwd) = build_update_args(&global, "archify");
        assert_eq!(
            g_upd,
            ["dlx", "skills", "update", "archify", "--global", "--yes"]
        );
        assert_eq!(g_upd_cwd, None);

        let (w_upd, w_upd_cwd) = build_update_args(&workspace, "tdd");
        assert_eq!(
            w_upd,
            ["dlx", "skills", "update", "tdd", "--project", "--yes"]
        );
        assert_eq!(w_upd_cwd, Some(ws.as_path()));
    }
}
