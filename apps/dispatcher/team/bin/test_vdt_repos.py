"""Unit tests for team/repos.json and team/bin/vdt_repos.py."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

import pytest

import vdt_repos as R


def _write_cfg(tmp_path: Path, repos: dict, *, default: str = "vyductan.dev") -> Path:
    p = tmp_path / "repos.json"
    p.write_text(json.dumps({"default": default, "repos": repos}), encoding="utf-8")
    return p


def _base_vyductan_entry(path: str) -> dict:
    return {
        "path": path,
        "default_branch": "main",
        "base_ref": "origin/main",
        "has_remote": True,
        "gh_repo": "vyductan/vyductan.dev",
        "ship_mode": "github-pr-vercel",
        "qa_mode": "vyductan-e2e",
        "allow_prefix": ["apps/web/src/"],
        "forbidden_regex": "",
        "test_file_regex": r"(^|/)[^/]+\.(test|spec)\.[a-z]+$",
        "pnpm_dir": ".",
        "has_cargo": False,
        "sibling_links": [],
        "required_ci_checks": ["lint"],
        "check_steps": [],
        "post_merge_note": "",
    }


def test_real_repos_json_loads_all_9_repos() -> None:
    repos = R.load_repos()
    expected = {
        "vyductan.dev",
        "design-canvas",
        "vn-portfolio",
        "vyductan-react",
        "antigravity-in-chrome",
        "test-lab",
        "vscode-excalidraw",
        "vscode-md",
        "database",
    }
    assert set(repos.keys()) == expected
    assert repos["vyductan.dev"].ship_mode == "github-pr-vercel"
    assert repos["vyductan.dev"].qa_mode == "vyductan-e2e"
    assert repos["design-canvas"].ship_mode == "local-merge"
    assert repos["design-canvas"].pnpm_dir == "web"
    assert repos["design-canvas"].has_cargo is True
    assert repos["vscode-excalidraw"].sibling_links == ("vyductan.dev",)
    assert repos["vscode-md"].sibling_links == ("vyductan-react",)
    assert repos["antigravity-in-chrome"].ship_mode == "github-pr"
    assert repos["database"].ship_mode == "supabase-migrate"
    assert repos["database"].base_ref == "main"
    assert repos["database"].allow_prefix == ("supabase/migrations/",)
    assert repos["database"].pnpm_dir == ""
    for cfg in repos.values():
        assert R.FORBIDDEN_SLUGS.isdisjoint({cfg.slug})


@pytest.mark.parametrize("bad_slug", ["atelier", "scripts", "--flag", "../x", "a b", "BAD"])
def test_rejects_forbidden_or_invalid_slugs(tmp_path: Path, bad_slug: str) -> None:
    cfg = _write_cfg(
        tmp_path,
        {
            "vyductan.dev": _base_vyductan_entry(str(tmp_path / "vyductan.dev")),
            bad_slug: _base_vyductan_entry(str(tmp_path / "other")),
        },
    )
    with pytest.raises(ValueError):
        R.load_repos(cfg, home=tmp_path)


@pytest.mark.parametrize(
    "bad_path",
    [
        "~/Developer/vyductan/apps/atelier",
        "~/Developer/vyductan/scripts",
        "~/.orca/bots/dev",
        "~/.atelier/openmausbot",
        "~/.vyductan-team/gate",
        "~",
        "/",
        "~/Developer/vyductan",
        "~/Developer/vyductan/apps/../scripts",
    ],
)
def test_rejects_protected_or_root_paths(tmp_path: Path, bad_path: str) -> None:
    entry = _base_vyductan_entry(str(tmp_path / "vyductan.dev"))
    bad_entry = {
        **_base_vyductan_entry(bad_path),
        "has_remote": False,
        "gh_repo": None,
        "base_ref": "main",
        "ship_mode": "local-merge",
        "qa_mode": "check-only",
        "required_ci_checks": [],
        "check_steps": [["pnpm", "test"]],
    }
    cfg = _write_cfg(tmp_path, {"vyductan.dev": entry, "other": bad_entry})
    with pytest.raises(ValueError):
        R.load_repos(cfg, home=tmp_path)


def test_rejects_bad_sibling_bad_mode_or_missing_check_steps(tmp_path: Path) -> None:
    vdt = _base_vyductan_entry(str(tmp_path / "vyductan.dev"))
    cfg_sib = _write_cfg(
        tmp_path,
        {"vyductan.dev": {**vdt, "sibling_links": ["missing-repo"]}},
    )
    with pytest.raises(ValueError):
        R.load_repos(cfg_sib, home=tmp_path)

    cfg_local = _write_cfg(
        tmp_path,
        {
            "vyductan.dev": vdt,
            "localapp": {
                **vdt,
                "path": str(tmp_path / "localapp"),
                "has_remote": False,
                "gh_repo": None,
                "base_ref": "main",
                "ship_mode": "local-merge",
                "qa_mode": "check-only",
                "check_steps": [],
            },
        },
    )
    with pytest.raises(ValueError):
        R.load_repos(cfg_local, home=tmp_path)


def test_allowlist_and_test_file_rules_per_repo() -> None:
    repos = R.load_repos()

    dc = repos["design-canvas"]
    assert not R.is_forbidden_path(dc, "crates/dc-core/src/lib.rs")
    assert not R.is_forbidden_path(dc, "web/src/App.tsx")
    assert not R.is_forbidden_path(dc, "docs/adr/0003-test.md")
    for blocked in (
        "crates/dc-core/Cargo.toml",
        "Cargo.lock",
        "web/dist/index.html",
        "web/package.json",
        "web/vite.config.ts",
        "scripts/check.sh",
        "AGENTS.md",
        ".env.local",
        "crates/../Cargo.toml",
    ):
        assert R.is_forbidden_path(dc, blocked), f"design-canvas must block {blocked}"
    assert R.is_test_file(dc, "crates/dc-core/tests/store_test.rs")
    assert R.is_test_file(dc, "crates/dc-server/src/api_test.rs")
    assert R.is_test_file(dc, "web/src/stage.test.ts")
    assert not R.is_test_file(dc, "crates/dc-core/src/model.rs")

    vp = repos["vn-portfolio"]
    assert not R.is_forbidden_path(vp, "src/lib/math.ts")
    assert not R.is_forbidden_path(vp, "server/api.ts")
    for blocked in ("data/portfolio.json", "scripts/check-invariants.mjs", "package.json"):
        assert R.is_forbidden_path(vp, blocked)

    aic = repos["antigravity-in-chrome"]
    assert not R.is_forbidden_path(aic, "src/bridge/hub.ts")
    assert not R.is_forbidden_path(aic, "test/hub.test.mjs")
    assert not R.is_forbidden_path(aic, "public/sidepanel.html")
    for blocked in ("plugin/skills/x.md", ".github/workflows/ci.yml", "scripts/build.mjs"):
        assert R.is_forbidden_path(aic, blocked)
    assert R.is_test_file(aic, "test/policy.test.mjs")

    ve = repos["vscode-excalidraw"]
    assert not R.is_forbidden_path(ve, "src/extension.ts")
    assert not R.is_forbidden_path(ve, "mcp/local-store.ts")
    assert R.is_forbidden_path(ve, "scripts/package.mjs")
    assert R.is_forbidden_path(ve, "package.json")

    db = repos["database"]
    assert not R.is_forbidden_path(db, "supabase/migrations/20261219120000_test.sql")
    for blocked in (
        "supabase/legacy-migrations/old.sql",
        "tools/db-push.mjs",
        "package.json",
        ".env",
        ".github/workflows/ci.yml",
        "supabase/migrations/../legacy-migrations/old.sql",
    ):
        assert R.is_forbidden_path(db, blocked), f"database must block {blocked}"
    # App repos still block any migrations/ directory.
    assert R.is_forbidden_path(repos["vyductan.dev"], "apps/web/src/migrations/001.sql")


def test_detect_repo_for_worktree_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dc_repo = tmp_path / "design-canvas"
    subprocess.run(["git", "init", "-q", "-b", "main", str(dc_repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(dc_repo), "config", k, v], check=True)
    (dc_repo / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(dc_repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(dc_repo), "commit", "-qm", "init"], check=True)

    wt = tmp_path / "wt-11223344"
    subprocess.run(["git", "-C", str(dc_repo), "worktree", "add", "-q", "-b", "agent/11223344", str(wt), "main"], check=True)

    cfg = _write_cfg(
        tmp_path,
        {
            "vyductan.dev": _base_vyductan_entry(str(tmp_path / "vyductan.dev")),
            "design-canvas": {
                "path": str(dc_repo),
                "default_branch": "main",
                "base_ref": "main",
                "has_remote": False,
                "gh_repo": None,
                "ship_mode": "local-merge",
                "qa_mode": "check-only",
                "allow_prefix": ["crates/"],
                "forbidden_regex": "",
                "test_file_regex": "",
                "pnpm_dir": "web",
                "has_cargo": True,
                "sibling_links": [],
                "required_ci_checks": [],
                "check_steps": [["./scripts/check.sh"]],
                "post_merge_note": "",
            },
        },
    )
    repos = R.load_repos(cfg, home=tmp_path)
    matched = R.detect_repo_for_worktree(wt, repos)
    assert matched is not None and matched.slug == "design-canvas"
    assert R.detect_repo_for_worktree(tmp_path / "missing", repos) is None

    assert R.main(["list", "--config", str(cfg)]) == 0
    assert json.loads(capsys.readouterr().out) == ["vyductan.dev", "design-canvas"]

    assert R.main(["get", "design-canvas", "--config", str(cfg)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["pnpm_dir"] == "web" and got["has_cargo"] is True

    assert R.main(["detect-wt", str(wt), "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.strip() == "design-canvas"

    assert R.main(["get", "atelier", "--config", str(cfg)]) == 2
    capsys.readouterr()


def test_claude_project_subdir_maps_paths() -> None:
    assert R.claude_project_subdir("~/Developer/vyductan/apps/vyductan.dev") == "-Users-vyductan-Developer-vyductan-apps-vyductan-dev"
    assert R.claude_project_subdir("~/Developer/vyductan/apps/design-canvas") == "-Users-vyductan-Developer-vyductan-apps-design-canvas"
    assert R.claude_project_subdir("~") == "-Users-vyductan"


def _extract_workflow_check_names(wf_dir: Path) -> set[str]:
    names: set[str] = set()
    for wf in sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))):
        in_jobs = False
        cur_job: str | None = None
        cur_name: str | None = None

        def flush_job() -> None:
            if cur_job is not None:
                names.add(cur_name or cur_job)

        for line in wf.read_text(encoding="utf-8").splitlines():
            if re.match(r"^jobs:\s*$", line):
                in_jobs = True
                continue
            if in_jobs and re.match(r"^[A-Za-z0-9_-]+:", line):
                flush_job()
                cur_job = None
                cur_name = None
                in_jobs = False
                continue
            if not in_jobs:
                continue
            m_job = re.match(r"^  ([A-Za-z0-9_-]+):\s*(?:#.*)?$", line)
            if m_job:
                flush_job()
                cur_job = m_job.group(1)
                cur_name = None
                continue
            m_name = re.match(r"^    name:\s*(.+?)\s*(?:#.*)?$", line)
            if m_name and cur_job is not None:
                raw_name = m_name.group(1).strip()
                if len(raw_name) >= 2 and raw_name[0] == raw_name[-1] and raw_name[0] in ("'", '"'):
                    raw_name = raw_name[1:-1]
                cur_name = raw_name
        flush_job()
    return names


def test_required_ci_checks_match_gate_and_real_workflows() -> None:
    import vdt_gate as G

    repos = R.load_repos()
    assert G.REQUIRED_CI_CHECKS == repos["vyductan.dev"].required_ci_checks
    for cfg in repos.values():
        if not cfg.required_ci_checks:
            continue
        wf_dir = cfg.path / ".github" / "workflows"
        if not wf_dir.is_dir():
            continue
        available = _extract_workflow_check_names(wf_dir)
        assert set(cfg.required_ci_checks) <= available, f"{cfg.slug}: missing CI checks in {wf_dir}: {set(cfg.required_ci_checks) - available}"
