"""tester-verdict.sh run for real on a temp worktree."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.fixture
def wt(tmp_path: Path) -> Path:
    w = tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "-b", "agent/49724d86", str(w)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(w), "config", k, v], check=True)
    (w / "a").write_text("1")
    subprocess.run(["git", "-C", str(w), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(w), "commit", "-qm", "x"], check=True)
    return w


def run(wt: Path, tmp: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    src = (HERE / "tester-verdict.sh").read_text()
    src = src.replace("W=/Users/vyductan/Developer/vyductan-agent", f"W={wt}")
    src = src.replace("WT_ROOT=/Users/vyductan/Developer/vyductan-wt", f"WT_ROOT={tmp / 'wt_root'}")
    src = src.replace("D=/Users/vyductan/.vyductan-team/verdicts/test", f"D={tmp / 'tv'}")
    copy = tmp / "tester-verdict.sh"
    copy.write_text(src)
    return subprocess.run(
        ["/bin/zsh", "-f", str(copy), *args],
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("kind", ["pass", "fail", "cannot", "env"])
def test_writes_supported_tester_verdicts(wt: Path, tmp_path: Path, kind: str) -> None:
    sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    r = run(wt, tmp_path, kind, "49724d86-aaaa-bbbb-cccc-000000000000", sha)
    assert r.returncode == 0, r.stderr
    d = json.loads((tmp_path / "tv" / "agent__49724d86.json").read_text())
    assert (d["branch"], d["sha"], d["verdict"]) == ("agent/49724d86", sha, kind)


@pytest.mark.parametrize(
    "args",
    [
        ("ok", "49724d86", "a" * 40),
        ("pass",),
        ("pass", "49724d86"),
        ("pass", "1bd684dc", "a" * 40),
        ("pass", "49724d86;x", "a" * 40),
        ("fail", "49724d86", "x"),
        ("cannot", "49724d86", "abc"),
    ],
)
def test_bad_input_or_wrong_branch_is_refused(wt: Path, tmp_path: Path, args: tuple[str, ...]) -> None:
    r = run(wt, tmp_path, *args)
    assert r.returncode == 2 and not (tmp_path / "tv").exists()


def test_commit_added_after_test_is_refused(wt: Path, tmp_path: Path) -> None:
    tested = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (wt / "a").write_text("2")
    subprocess.run(["git", "-C", str(wt), "commit", "-qam", "after test"], check=True)
    r = run(wt, tmp_path, "pass", "49724d86", tested)
    assert r.returncode == 2 and not (tmp_path / "tv").exists()


def test_environment_cannot_redirect(wt: Path, tmp_path: Path) -> None:
    sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    elsewhere = tmp_path / "elsewhere"
    r = run(wt, tmp_path, "pass", "49724d86", sha, env={"TESTER_VERDICTS": str(elsewhere), "HOME": str(elsewhere)})
    assert r.returncode == 0 and not elsewhere.exists() and (tmp_path / "tv" / "agent__49724d86.json").exists()


def test_parallel_wt_root_tester_verdicts_do_not_collide(wt: Path, tmp_path: Path) -> None:
    wt_root = tmp_path / "wt_root"
    shas: dict[str, str] = {}
    for id8 in ("33333333", "44444444"):
        w = wt_root / f"wt-{id8}"
        w.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", f"agent/{id8}", str(w)], check=True)
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(w), "config", k, v], check=True)
        (w / "f").write_text(id8)
        subprocess.run(["git", "-C", str(w), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(w), "commit", "-qm", id8], check=True)
        shas[id8] = subprocess.run(["git", "-C", str(w), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    for id8, sha in shas.items():
        r = run(wt, tmp_path, "pass", f"{id8}-0000-0000-0000-000000000000", sha)
        assert r.returncode == 0, r.stderr
        d = json.loads((tmp_path / "tv" / f"agent__{id8}.json").read_text())
        assert (d["branch"], d["sha"], d["verdict"]) == (f"agent/{id8}", sha, "pass")


def test_records_repo_from_worktree_and_ignores_env_spoof(tmp_path: Path) -> None:
    repo = tmp_path / "vn-portfolio"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True)
    (repo / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)

    wt_root = tmp_path / "wt_root"
    wt = wt_root / "wt-778899aa"
    wt_root.mkdir()
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "agent/778899aa", str(wt), "main"], check=True)
    sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    repos_json = tmp_path / "repos.json"
    repos_json.write_text(
        json.dumps(
            {
                "default": "vn-portfolio",
                "repos": {
                    "vn-portfolio": {
                        "path": str(repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["src/", "server/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [["pnpm", "run", "check"]],
                    }
                },
            }
        )
    )

    src = (HERE / "tester-verdict.sh").read_text()
    src = src.replace("W=/Users/vyductan/Developer/vyductan-agent", f"W={wt}")
    src = src.replace("WT_ROOT=/Users/vyductan/Developer/vyductan-wt", f"WT_ROOT={wt_root}")
    src = src.replace("D=/Users/vyductan/.vyductan-team/verdicts/test", f"D={tmp_path / 'tv'}")
    src = src.replace(
        "REPOS_JSON=/Users/vyductan/Developer/vyductan/apps/atelier/apps/dispatcher/team/repos.json",
        f"REPOS_JSON={repos_json}",
    )
    copy = tmp_path / "tester-verdict-repo.sh"
    copy.write_text(src)
    r = subprocess.run(
        ["/bin/zsh", "-f", str(copy), "pass", "778899aa-0000-0000-0000-000000000000", sha],
        env={**os.environ, "REPO_SLUG": "atelier", "REPOS_JSON": "/tmp/fake.json"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    d = json.loads((tmp_path / "tv" / "agent__778899aa.json").read_text())
    assert d["repo"] == "vn-portfolio"
    assert d["sha"] == sha
