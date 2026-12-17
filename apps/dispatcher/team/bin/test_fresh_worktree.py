"""Unit tests for team/bin/fresh-worktree.sh and Review store alignment."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TEAM = Path(__file__).resolve().parent.parent
FRESH_WORKTREE = TEAM / "bin" / "fresh-worktree.sh"
INSTALL_DEPS = TEAM / "skills" / "review" / "install-deps" / "SKILL.md"
REVIEW_SETTINGS = TEAM / "settings" / "review.json"


def test_fresh_worktree_uses_shared_team_pnpm_store() -> None:
    script = FRESH_WORKTREE.read_text()
    assert "REVIEW_PNPM=/Users/vyductan/.vyductan-team/review/pnpm" in script
    assert 'STORE_DIR="$REVIEW_PNPM/store"' in script
    assert 'pnpm_config_store_dir="$STORE_DIR"' in script
    assert '--store-dir "$STORE_DIR"' in script
    assert 'CI=1 pnpm_config_store_dir="$STORE_DIR"' in script


def test_fresh_worktree_heals_store_drift_and_removes_untracked_pnpm_store() -> None:
    script = FRESH_WORKTREE.read_text()
    assert '! /usr/bin/grep -qF "$STORE_DIR/v11" "$WT/node_modules/.modules.yaml"' in script
    assert '[[ -d "$WT/.pnpm-store" && ! -L "$WT/.pnpm-store" ]]' in script
    assert "! git ls-files --error-unmatch .pnpm-store" in script
    assert '/bin/rm -rf -- "$WT/.pnpm-store"' in script


def test_install_deps_matches_shared_store_and_forbids_worktree_store() -> None:
    doc = INSTALL_DEPS.read_text()
    assert "P=~/.vyductan-team/review/pnpm" in doc
    assert re.search(r'CI=1 pnpm_config_store_dir="?\$P/store"?', doc)
    assert re.search(r'--store-dir "?\$P/store"?', doc)
    assert "Never point `--store-dir` or `pnpm_config_store_dir` inside `$W`" in doc


def test_review_sandbox_denies_worktree_pnpm_store_write() -> None:
    cfg = json.loads(REVIEW_SETTINGS.read_text())
    deny_write = cfg["sandbox"]["filesystem"]["denyWrite"]
    assert "~/Developer/vyductan-agent/.pnpm-store" in deny_write


@pytest.fixture
def temp_worktree_env(tmp_path: Path) -> dict[str, Path]:
    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "-C", str(origin), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)

    main_repo = tmp_path / "vyductan.dev"
    subprocess.run(["git", "init", "-q", "-b", "main", str(main_repo)], check=True)
    for k, v in (("user.email", "t@t.local"), ("user.name", "Test")):
        subprocess.run(["git", "-C", str(main_repo), "config", k, v], check=True)

    (main_repo / ".gitignore").write_text("node_modules/\n")
    (main_repo / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    (main_repo / ".claude").mkdir()
    settings_body = '{"ok": true}\n'
    (main_repo / ".claude" / "settings.json").write_text(settings_body)
    subprocess.run(["git", "-C", str(main_repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(main_repo), "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(main_repo), "remote", "add", "origin", str(origin)], check=True)
    subprocess.run(["git", "-C", str(main_repo), "push", "-q", "origin", "main"], check=True)

    wt = tmp_path / "vyductan-agent"
    subprocess.run(["git", "-C", str(main_repo), "worktree", "add", "-q", "--detach", str(wt), "origin/main"], check=True)
    admin = main_repo / ".git" / "worktrees" / wt.name

    template = tmp_path / "template.json"
    template.write_text(settings_body)
    orca_installed = tmp_path / "orca_installed.json"
    orca_installed.write_text(settings_body)
    orca_bot_json = tmp_path / "bot.json"
    orca_bot_json.write_text('{"name": "Dev"}\n')

    review_pnpm = tmp_path / "review_pnpm"
    lock_sha = subprocess.run(
        ["git", "-C", str(main_repo), "rev-parse", "HEAD:pnpm-lock.yaml"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    nm = wt / "node_modules"
    nm.mkdir()
    (nm / f".dev-lock-{lock_sha}").write_text("")
    (nm / ".modules.yaml").write_text(f'  "storeDir": "{review_pnpm}/store/v11",\n')

    return {
        "tmp_path": tmp_path,
        "main_repo": main_repo,
        "wt": wt,
        "admin": admin,
        "template": template,
        "orca_installed": orca_installed,
        "orca_bot_json": orca_bot_json,
        "dev_run": tmp_path / "dev_run",
        "review_pnpm": review_pnpm,
    }


def _run_fresh_worktree(env: dict[str, Path], *args: str, mock_pnpm: bool = False) -> subprocess.CompletedProcess[str]:
    tmp_path = env["tmp_path"]
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    user = os.environ.get("USER") or "runner"
    git_bin = shutil.which("git") or "/usr/bin/git"
    cmp_bin = shutil.which("cmp") or "/usr/bin/cmp"
    awk_bin = shutil.which("awk") or "/usr/bin/awk"
    grep_bin = shutil.which("grep") or "/usr/bin/grep"
    mkdir_bin = shutil.which("mkdir") or "/bin/mkdir"
    rm_bin = shutil.which("rm") or "/bin/rm"
    py_bin = sys.executable

    src = FRESH_WORKTREE.read_text()
    replacements = [
        ("HOME=/Users/vyductan USER=vyductan", f"HOME={fake_home} USER={user}"),
        ("WT=/Users/vyductan/Developer/vyductan-agent", f"WT={env['wt']}"),
        ("WT_ROOT=/Users/vyductan/Developer/vyductan-wt", f"WT_ROOT={tmp_path / 'vyductan-wt'}"),
        (
            "ADMIN=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git/worktrees/vyductan-agent",
            f"ADMIN={env['admin']}",
        ),
        (
            "GIT_COMMON_DIR=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git",
            f"GIT_COMMON_DIR={env['main_repo'] / '.git'}",
        ),
        ("TEMPLATE=${0:A:h:h}/settings/dev.json", f"TEMPLATE={env['template']}"),
        ("ORCA_TEMPLATE=${0:A:h:h}/orca/settings/dev.json", f"ORCA_TEMPLATE={env['template']}"),
        ("ORCA_INSTALLED=/Users/vyductan/.orca/bots/dev/.claude/settings.json", f"ORCA_INSTALLED={env['orca_installed']}"),
        ("/Users/vyductan/.orca/bots/dev/bot.json", str(env["orca_bot_json"])),
        ("DEV_RUN=/Users/vyductan/.vyductan-team/dev", f"DEV_RUN={env['dev_run']}"),
        ("REVIEW_PNPM=/Users/vyductan/.vyductan-team/review/pnpm", f"REVIEW_PNPM={env['review_pnpm']}"),
        ("-c protocol.https.allow=always", "-c protocol.file.allow=always"),
        ("/usr/bin/python3", py_bin),
        ("/usr/bin/git", git_bin),
        ("/usr/bin/cmp", cmp_bin),
        ("/usr/bin/awk", awk_bin),
        ("/usr/bin/grep", grep_bin),
        ("/bin/mkdir", mkdir_bin),
        ("/bin/rm", rm_bin),
    ]
    if mock_pnpm:
        fake_bin = tmp_path / "fake_bin"
        fake_bin.mkdir(exist_ok=True)
        pnpm_shim = fake_bin / "pnpm"
        pnpm_shim.write_text(
            "#!/bin/sh\n"
            "mkdir -p node_modules\n"
            'printf \'  "storeDir": "%s/v11"\\n\' "$pnpm_config_store_dir" > node_modules/.modules.yaml\n'
        )
        pnpm_shim.chmod(0o755)
        replacements.append(
            (
                "PATH=/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                f"PATH={fake_bin}:/usr/bin:/bin",
            )
        )
    for old, new in replacements:
        src = src.replace(old, new)
    script_copy = tmp_path / "fresh-worktree.sh"
    script_copy.write_text(src)
    return subprocess.run(
        [shutil.which("zsh") or "/bin/zsh", "-f", str(script_copy), *args],
        capture_output=True, text=True, check=False,
    )


def test_fresh_worktree_cleans_untracked_pnpm_store(temp_worktree_env: dict[str, Path]) -> None:
    wt = temp_worktree_env["wt"]
    stray_store = wt / ".pnpm-store" / "v11"
    stray_store.mkdir(parents=True)
    (stray_store / "index.db").write_text("stale")

    res = _run_fresh_worktree(temp_worktree_env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "removed untracked .pnpm-store left in worktree" in res.stdout
    assert "ready: detached at" in res.stdout
    assert not (wt / ".pnpm-store").exists()
    st = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"], capture_output=True, text=True, check=True)
    assert st.stdout.strip() == ""


def test_fresh_worktree_refuses_symlink_pnpm_store(temp_worktree_env: dict[str, Path]) -> None:
    wt = temp_worktree_env["wt"]
    target = temp_worktree_env["tmp_path"] / "keep-target"
    target.mkdir()
    (target / "keep.txt").write_text("safe")
    symlink = wt / ".pnpm-store"
    symlink.symlink_to(target)

    res = _run_fresh_worktree(temp_worktree_env)
    assert res.returncode == 3
    assert "STOP: the worktree has uncommitted changes" in res.stdout
    assert symlink.is_symlink()
    assert (target / "keep.txt").read_text() == "safe"


def test_fresh_worktree_refuses_other_untracked_files(temp_worktree_env: dict[str, Path]) -> None:
    wt = temp_worktree_env["wt"]
    stray = wt / "stray.txt"
    stray.write_text("wip")

    res = _run_fresh_worktree(temp_worktree_env)
    assert res.returncode == 3
    assert "STOP: the worktree has uncommitted changes" in res.stdout
    assert stray.read_text() == "wip"


def test_per_task_worktrees_run_independently_and_guard_duplicates(temp_worktree_env: dict[str, Path]) -> None:
    tmp_path = temp_worktree_env["tmp_path"]
    wt_root = tmp_path / "vyductan-wt"

    r1 = _run_fresh_worktree(temp_worktree_env, "1111aaaa", mock_pnpm=True)
    r2 = _run_fresh_worktree(temp_worktree_env, "2222bbbb", mock_pnpm=True)
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "on branch agent/1111aaaa" in r1.stdout
    assert "on branch agent/2222bbbb" in r2.stdout
    assert (wt_root / "wt-1111aaaa" / ".git").exists()
    assert (wt_root / "wt-2222bbbb" / ".git").exists()
    b1 = subprocess.run(["git", "-C", str(wt_root / "wt-1111aaaa"), "branch", "--show-current"], capture_output=True, text=True, check=True).stdout.strip()
    b2 = subprocess.run(["git", "-C", str(wt_root / "wt-2222bbbb"), "branch", "--show-current"], capture_output=True, text=True, check=True).stdout.strip()
    assert b1 == "agent/1111aaaa" and b2 == "agent/2222bbbb"

    dup = _run_fresh_worktree(temp_worktree_env, "1111aaaa", mock_pnpm=True)
    assert dup.returncode == 3
    assert "already exists" in dup.stdout
    assert (temp_worktree_env["dev_run"] / "runs" / "install-1111aaaa.log").is_file()
    assert not (temp_worktree_env["dev_run"] / "install-1111aaaa.log").exists()


@pytest.mark.parametrize("bad_arg", ["../bad", "123", "a b", "1111aaaz"])
def test_per_task_worktree_rejects_invalid_id8(temp_worktree_env: dict[str, Path], bad_arg: str) -> None:
    res = _run_fresh_worktree(temp_worktree_env, bad_arg, mock_pnpm=True)
    assert res.returncode == 2
    assert "STOP: usage: fresh-worktree.sh" in res.stdout


def test_per_task_worktree_refuses_stale_local_branch(temp_worktree_env: dict[str, Path]) -> None:
    main_repo = temp_worktree_env["main_repo"]
    subprocess.run(["git", "-C", str(main_repo), "branch", "agent/3333cccc", "main"], check=True)
    (main_repo / "advance.txt").write_text("newer\n")
    subprocess.run(["git", "-C", str(main_repo), "add", "advance.txt"], check=True)
    subprocess.run(["git", "-C", str(main_repo), "commit", "-qm", "advance main"], check=True)
    subprocess.run(["git", "-C", str(main_repo), "push", "-q", "origin", "main"], check=True)

    res = _run_fresh_worktree(temp_worktree_env, "3333cccc", mock_pnpm=True)
    assert res.returncode == 3
    assert "STOP: stale local branch agent/3333cccc predates origin/main" in res.stdout
    assert not (temp_worktree_env["tmp_path"] / "vyductan-wt" / "wt-3333cccc").exists()


def _run_multi_repo_fresh_worktree(
    tmp_path: Path,
    repos_json: Path,
    apps_root: Path,
    *args: str,
    mock_pnpm: bool = True,
) -> subprocess.CompletedProcess[str]:
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    user = os.environ.get("USER") or "runner"
    template = tmp_path / "template.json"
    template.write_text('{"ok": true}\n')
    orca_installed = tmp_path / "orca_installed.json"
    orca_installed.write_text('{"ok": true}\n')
    orca_bot_json = tmp_path / "bot.json"
    orca_bot_json.write_text('{"name": "Dev"}\n')
    dev_run = tmp_path / "dev_run"
    review_pnpm = tmp_path / "review_pnpm"

    src = FRESH_WORKTREE.read_text()
    replacements = [
        ("HOME=/Users/vyductan USER=vyductan", f"HOME={fake_home} USER={user}"),
        ("WT=/Users/vyductan/Developer/vyductan-agent", f"WT={tmp_path / 'vyductan-agent'}"),
        ("WT_ROOT=/Users/vyductan/Developer/vyductan-wt", f"WT_ROOT={tmp_path / 'vyductan-wt'}"),
        (
            "ADMIN=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git/worktrees/vyductan-agent",
            f"ADMIN={apps_root / 'vyductan.dev/.git/worktrees/vyductan-agent'}",
        ),
        (
            "GIT_COMMON_DIR=/Users/vyductan/Developer/vyductan/apps/vyductan.dev/.git",
            f"GIT_COMMON_DIR={apps_root / 'vyductan.dev/.git'}",
        ),
        ("APPS_ROOT=/Users/vyductan/Developer/vyductan/apps", f"APPS_ROOT={apps_root}"),
        ("REPOS_JSON=${0:A:h:h}/repos.json", f"REPOS_JSON={repos_json}"),
        ("VDT_REPOS=${0:A:h}/vdt_repos.py", f"VDT_REPOS={TEAM / 'bin' / 'vdt_repos.py'}"),
        ("TEMPLATE=${0:A:h:h}/settings/dev.json", f"TEMPLATE={template}"),
        ("ORCA_TEMPLATE=${0:A:h:h}/orca/settings/dev.json", f"ORCA_TEMPLATE={template}"),
        ("ORCA_INSTALLED=/Users/vyductan/.orca/bots/dev/.claude/settings.json", f"ORCA_INSTALLED={orca_installed}"),
        ("/Users/vyductan/.orca/bots/dev/bot.json", str(orca_bot_json)),
        ("DEV_RUN=/Users/vyductan/.vyductan-team/dev", f"DEV_RUN={dev_run}"),
        ("REVIEW_PNPM=/Users/vyductan/.vyductan-team/review/pnpm", f"REVIEW_PNPM={review_pnpm}"),
        ("-c protocol.https.allow=always", "-c protocol.file.allow=always"),
        ("/usr/bin/python3", sys.executable),
        ("/usr/bin/git", shutil.which("git") or "/usr/bin/git"),
        ("/usr/bin/cmp", shutil.which("cmp") or "/usr/bin/cmp"),
        ("/usr/bin/awk", shutil.which("awk") or "/usr/bin/awk"),
        ("/usr/bin/grep", shutil.which("grep") or "/usr/bin/grep"),
        ("/bin/mkdir", shutil.which("mkdir") or "/bin/mkdir"),
        ("/bin/rm", shutil.which("rm") or "/bin/rm"),
        ("/bin/ln", shutil.which("ln") or "/bin/ln"),
        ("/usr/bin/readlink", shutil.which("readlink") or "/usr/bin/readlink"),
    ]
    if mock_pnpm:
        fake_bin = tmp_path / "fake_bin"
        fake_bin.mkdir(exist_ok=True)
        pnpm_shim = fake_bin / "pnpm"
        pnpm_shim.write_text(
            "#!/bin/sh\n"
            "mkdir -p node_modules\n"
            'printf \'  "storeDir": "%s/v11"\\n\' "$pnpm_config_store_dir" > node_modules/.modules.yaml\n'
        )
        pnpm_shim.chmod(0o755)
        replacements.append(
            (
                "PATH=/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                f"PATH={fake_bin}:/usr/bin:/bin",
            )
        )
    for old, new in replacements:
        src = src.replace(old, new)
    script_copy = tmp_path / "fresh-worktree-multi.sh"
    script_copy.write_text(src)
    return subprocess.run(
        [shutil.which("zsh") or "/bin/zsh", "-f", str(script_copy), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _init_git_repo(repo_dir: Path, files: dict[str, str], *, commit: bool = True) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo_dir)], check=True)
    for k, v in (("user.email", "t@t.local"), ("user.name", "Test")):
        subprocess.run(["git", "-C", str(repo_dir), "config", k, v], check=True)
    for rel, text in files.items():
        (repo_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo_dir / rel).write_text(text)
    if commit:
        subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "commit", "-qm", "init"], check=True)


def test_multi_repo_local_subdir_pnpm_sibling_links_and_guards(tmp_path: Path) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    apps_root = tmp_path / "apps"
    vdt_repo = apps_root / "vyductan.dev"
    _init_git_repo(vdt_repo, {"pnpm-lock.yaml": "lockfileVersion: '9.0'\n"})
    dc_repo = apps_root / "design-canvas"
    _init_git_repo(dc_repo, {".gitignore": "web/node_modules/\n", "web/pnpm-lock.yaml": "lockfileVersion: '9.0'\n"})
    ex_repo = apps_root / "vscode-excalidraw"
    _init_git_repo(ex_repo, {".gitignore": "node_modules/\n", "pnpm-lock.yaml": "lockfileVersion: '9.0'\n"})
    unborn_repo = apps_root / "unborn-app"
    _init_git_repo(unborn_repo, {}, commit=False)

    repos_json = tmp_path / "repos.json"
    repos_json.write_text(
        json.dumps(
            {
                "default": "vyductan.dev",
                "repos": {
                    "vyductan.dev": {
                        "path": str(vdt_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["apps/web/src/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [["pnpm", "test"]],
                    },
                    "design-canvas": {
                        "path": str(dc_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["crates/", "web/src/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": "web",
                        "has_cargo": True,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [["./scripts/check.sh"]],
                    },
                    "vscode-excalidraw": {
                        "path": str(ex_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["src/", "mcp/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": ["vyductan.dev"],
                        "required_ci_checks": [],
                        "check_steps": [["pnpm", "run", "check"]],
                    },
                    "unborn-app": {
                        "path": str(unborn_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["src/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [["pnpm", "test"]],
                    },
                },
            }
        )
    )

    r_dc = _run_multi_repo_fresh_worktree(tmp_path, repos_json, apps_root, "design-canvas", "aaaa1111")
    assert r_dc.returncode == 0, r_dc.stdout + r_dc.stderr
    assert "repo design-canvas" in r_dc.stdout
    wt_dc = tmp_path / "vyductan-wt" / "wt-aaaa1111"
    assert (wt_dc / "web" / "node_modules" / ".modules.yaml").is_file()

    r_ex = _run_multi_repo_fresh_worktree(tmp_path, repos_json, apps_root, "vscode-excalidraw", "bbbb2222")
    assert r_ex.returncode == 0, r_ex.stdout + r_ex.stderr
    sib_link = tmp_path / "vyductan-wt" / "vyductan.dev"
    assert sib_link.is_symlink()
    assert sib_link.resolve() == vdt_repo.resolve()

    # Sibling link tampering refuses cleanly
    sib_link.unlink()
    sib_link.symlink_to(dc_repo)
    r_bad_sib = _run_multi_repo_fresh_worktree(tmp_path, repos_json, apps_root, "vscode-excalidraw", "cccc3333")
    assert r_bad_sib.returncode == 5
    assert "not the expected sibling symlink" in r_bad_sib.stdout

    # Unborn repo fails cleanly with exit 4
    r_unborn = _run_multi_repo_fresh_worktree(tmp_path, repos_json, apps_root, "unborn-app", "dddd4444")
    assert r_unborn.returncode == 4
    assert "has no commits on main yet" in r_unborn.stdout

    # Forbidden or unknown repo slug fails with exit 2
    for bad in ("atelier", "unknown-repo", "--bad"):
        r_bad = _run_multi_repo_fresh_worktree(tmp_path, repos_json, apps_root, bad, "eeee5555")
        assert r_bad.returncode == 2
        assert "STOP:" in r_bad.stdout
