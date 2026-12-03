//! Finding a portless service that runs outside Atelier: `stripe listen` or
//! `supabase functions serve` started from a terminal (or another agent's
//! shell). With no port to probe, the only trace is the process itself, so
//! its command line is matched against the service's `cmd`.

use std::path::Path;
use std::process::Command;

use super::registry::{self, ServiceDef};

/// The command the service ends up running, as a process would show it:
/// the whole `cmd` when it is one plain command, else what follows the last
/// `exec` (`export KEY=…; exec stripe listen …`). `None` when the command
/// line cannot be predicted: pipelines, chains without `exec`, or shell
/// expansion and quoting the process would never show literally.
pub fn expected_command(cmd: &str) -> Option<String> {
    let cmd = cmd.trim();
    let tail = match last_exec(cmd) {
        Some(start) => &cmd[start..],
        None => cmd.strip_prefix("exec ").unwrap_or(cmd),
    };
    let plain = !tail
        .chars()
        .any(|c| matches!(c, ';' | '&' | '|' | '$' | '`' | '"' | '\'' | '(' | '<' | '>'));
    let words: Vec<&str> = tail.split_whitespace().collect();
    (plain && !words.is_empty()).then(|| normalize(&words))
}

/// Byte offset just past the last `exec ` that starts a shell command.
fn last_exec(cmd: &str) -> Option<usize> {
    cmd.match_indices("exec ")
        .filter(|(index, _)| {
            let before = cmd[..*index].trim_end();
            before.is_empty() || before.ends_with([';', '&', '|', '{'])
        })
        .last()
        .map(|(index, word)| index + word.len())
}

/// Program by basename, then its arguments, single-spaced: `supabase` and
/// `/opt/homebrew/bin/supabase` are the same program.
fn normalize(words: &[&str]) -> String {
    let mut out = words[0].rsplit('/').next().unwrap_or(words[0]).to_string();
    for word in &words[1..] {
        out.push(' ');
        out.push_str(word);
    }
    out
}

/// `ps -axww -o pid=,command=`: the pid, then the full command line.
fn parse_ps(output: &str) -> Vec<(u32, String)> {
    output
        .lines()
        .filter_map(|line| {
            let (pid, command) = line.trim_start().split_once(char::is_whitespace)?;
            let words: Vec<&str> = command.split_whitespace().collect();
            if words.is_empty() {
                return None;
            }
            Some((pid.parse().ok()?, normalize(&words)))
        })
        .collect()
}

/// Working directory of a process, from `lsof -Fn` (`n<path>` lines).
fn cwd_of(pid: u32) -> Option<String> {
    let output = Command::new("lsof")
        .args(["-a", "-p", &pid.to_string(), "-d", "cwd", "-Fn"])
        .output()
        .ok()?;
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .find_map(|line| line.strip_prefix('n').map(String::from))
}

fn same_dir(a: &Path, b: &Path) -> bool {
    match (a.canonicalize(), b.canonicalize()) {
        (Ok(a), Ok(b)) => a == b,
        _ => a == b,
    }
}

/// Pid of a process running the service's command outside Atelier, for each
/// def (`None` where nothing matches or the command cannot be predicted).
/// The working directory must match too: `supabase functions serve` in
/// another project is another service.
pub fn find_all(defs: &[&ServiceDef]) -> Vec<Option<u32>> {
    let expected: Vec<Option<String>> = defs
        .iter()
        .map(|def| def.cmd.as_deref().and_then(expected_command))
        .collect();
    if expected.iter().all(Option::is_none) {
        return vec![None; defs.len()];
    }
    let Ok(output) = Command::new("ps").args(["-axww", "-o", "pid=,command="]).output() else {
        return vec![None; defs.len()];
    };
    let procs = parse_ps(&String::from_utf8_lossy(&output.stdout));
    let own = std::process::id();

    defs.iter()
        .zip(expected)
        .map(|(def, expected)| {
            let expected = expected?;
            procs
                .iter()
                .filter(|(pid, command)| *pid != own && *command == expected)
                .map(|(pid, _)| *pid)
                .find(|pid| match def.cwd.as_deref() {
                    None => true,
                    Some(cwd) => cwd_of(*pid)
                        .is_some_and(|actual| same_dir(Path::new(&actual), &registry::expand_home(cwd))),
                })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn predicts_plain_and_exec_commands() {
        assert_eq!(
            expected_command("exec supabase functions serve --env-file supabase/functions/.env").as_deref(),
            Some("supabase functions serve --env-file supabase/functions/.env")
        );
        assert_eq!(expected_command("uv run python tools/panel.py").as_deref(), Some("uv run python tools/panel.py"));
        // The Stripe entry: setup, a guard, then exec.
        assert_eq!(
            expected_command(
                "export STRIPE_API_KEY=$(psql x -Atc \"select 1\"); [ -n \"$STRIPE_API_KEY\" ] || { echo no; exit 1; }; exec stripe listen --forward-to http://127.0.0.1:54431/f --events a,b"
            )
            .as_deref(),
            Some("stripe listen --forward-to http://127.0.0.1:54431/f --events a,b")
        );
    }

    #[test]
    fn gives_up_on_commands_a_process_would_not_show() {
        assert_eq!(expected_command("docker compose up -d && echo ok"), None);
        assert_eq!(expected_command("node a.js | tee log"), None);
        assert_eq!(expected_command("exec serve --dir $HOME/x"), None);
        assert_eq!(expected_command("echo \"exec nope\""), None);
        assert_eq!(expected_command("  "), None);
    }

    #[test]
    fn matches_processes_by_program_basename() {
        let procs = parse_ps(
            "19292 /opt/homebrew/bin/supabase functions serve --env-file supabase/functions/.env\n  19288 /bin/zsh -c cd x && supabase functions serve\n",
        );
        assert_eq!(procs[0], (19292, "supabase functions serve --env-file supabase/functions/.env".into()));
        // A shell that merely mentions the command is not the command.
        assert_ne!(procs[1].1, "supabase functions serve --env-file supabase/functions/.env");
    }
}
