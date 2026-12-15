"""vdt_gate.py on a real temp bare repo: dual verdicts, countersign, PR + 5-job CI + rerun, merge, Vercel watch.

    PYTHONDONTWRITEBYTECODE=1 uv run --with pytest pytest -q team/bin/test_vdt_gate.py
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import vdt_gate as G

REQUIRED = ("lint", "format", "typecheck", "test-web", "test-ui")


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True, capture_output=True)
    sh(repo, "config", "user.email", "t@t")
    sh(repo, "config", "user.name", "t")
    (repo / "apps" / "web" / "src").mkdir(parents=True)
    (repo / "apps" / "web" / "src" / "a.ts").write_text("a\nb\nc\nd\ne\nf\ng\nh\n")
    (repo / "apps" / "web" / "src" / "b.ts").write_text("1\n")
    (repo / "apps" / "web" / "tests").mkdir(parents=True)
    (repo / "apps" / "web" / "tests" / "existing.test.ts").write_text("expect(1).toBe(1);\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "base")
    sh(repo, "push", "-q", "origin", "main")

    state = tmp_path / "gate"
    verdicts = tmp_path / "verdicts"
    test_verdicts = verdicts / "test"
    countersigns = tmp_path / "countersign"
    verdicts.mkdir()
    test_verdicts.mkdir()
    countersigns.mkdir()

    for name, value in {
        "REPO": repo,
        "WT_ROOT": tmp_path / "vyductan-wt",
        "VERDICTS": verdicts,
        "TEST_VERDICTS": test_verdicts,
        "COUNTERSIGNS": countersigns,
        "STATE": state,
        "CI_POLL_INTERVAL_S": 0.0,
        "DEPLOY_WAIT_LIMIT_S": 0.05,
        "CI_WAIT_LIMIT_S": 5.0,
    }.items():
        monkeypatch.setattr(G, name, value)

    pings: list[str] = []
    monkeypatch.setattr(G, "ping", lambda title, msg: pings.append(f"{title}: {msg}"))
    statuses: dict[str, str] = {}
    monkeypatch.setattr(G, "deploy_state", lambda sha: statuses.get(sha, "pending"))

    gh_state = {
        "prs": {},  # number -> dict
        "next_pr": 1,
        "checks_by_sha": {},  # sha -> callable() | list[dict]
        "reruns": [],  # list of run_ids rerun
    }

    def find_open_pr(branch: str):
        for pr in gh_state["prs"].values():
            if pr["headRefName"] == branch and pr["state"] == "OPEN":
                return {"number": pr["number"], "url": pr["url"], "headRefOid": pr["headRefOid"]}
        return None

    def create_pr(branch: str, title: str, body: str):
        num = gh_state["next_pr"]
        gh_state["next_pr"] += 1
        head_sha = subprocess.run(
            ["git", f"--git-dir={origin}", "rev-parse", f"refs/heads/{branch}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        pr = {
            "number": num,
            "url": f"https://github.com/vyductan/vyductan.dev/pull/{num}",
            "state": "OPEN",
            "headRefName": branch,
            "headRefOid": head_sha,
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "mergeCommit": None,
            "title": title,
            "body": body,
        }
        gh_state["prs"][num] = pr
        return {"number": num, "url": pr["url"], "headRefOid": head_sha}

    def get_ci_checks(sha: str):
        val = gh_state["checks_by_sha"].get(sha)
        if callable(val):
            return val()
        if val is not None:
            return val
        return [
            {"id": i + 1, "name": n, "status": "completed", "conclusion": "success",
             "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/100/job/{i + 1}",
             "app": {"slug": "github-actions"}}
            for i, n in enumerate(REQUIRED)
        ]

    def rerun_failed_workflow(run_id: int):
        gh_state["reruns"].append(run_id)

    def get_pr_view(pr_num: int):
        return dict(gh_state["prs"][pr_num])

    def merge_pr(pr_num: int, head_sha: str):
        pr = gh_state["prs"][pr_num]
        assert pr["headRefOid"] == head_sha
        # Simulate GitHub squash/fast-forward merge on origin.git bare repo cleanly
        wt = tmp_path / f"gh_merge_{pr_num}"
        subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True)
        sh(wt, "config", "user.email", "gh@gh")
        sh(wt, "config", "user.name", "gh")
        sh(wt, "fetch", "-q", "origin", pr["headRefName"])
        sh(wt, "merge", "--squash", "-q", "FETCH_HEAD")
        # Use FETCH_HEAD for squash onto main cleanly
        sh(wt, "commit", "-qm", f"{pr['title']} (#{pr_num})")
        merge_sha = sh(wt, "rev-parse", "HEAD")
        sh(wt, "push", "-q", "origin", "main")
        sh(wt, "push", "-q", "origin", f":refs/heads/{pr['headRefName']}")
        pr["state"] = "MERGED"
        pr["mergeCommit"] = {"oid": merge_sha}

    monkeypatch.setattr(G, "find_open_pr", find_open_pr)
    monkeypatch.setattr(G, "create_pr", create_pr)
    monkeypatch.setattr(G, "get_ci_checks", get_ci_checks)
    monkeypatch.setattr(G, "rerun_failed_workflow", rerun_failed_workflow)
    monkeypatch.setattr(G, "get_pr_view", get_pr_view)
    monkeypatch.setattr(G, "merge_pr", merge_pr)

    def branch(name: str, files: dict[str, str], base: str = "origin/main") -> str:
        sh(repo, "switch", "-q", "-c", name, base)
        for rel, text in files.items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text)
        sh(repo, "add", "-A")
        sh(repo, "commit", "-qm", name)
        sha = sh(repo, "rev-parse", "HEAD")
        sh(repo, "switch", "-q", "main")
        return sha

    def review_verdict(name: str, sha: str, kind: str = "pass") -> Path:
        p = verdicts / (name.replace("/", "__") + ".json")
        p.write_text(json.dumps({"branch": name, "sha": sha, "verdict": kind, "task": "0123abcd-0000-0000-0000-000000000000"}))
        return p

    def tester_verdict(name: str, sha: str, kind: str = "pass") -> Path:
        p = test_verdicts / (name.replace("/", "__") + ".json")
        p.write_text(json.dumps({"branch": name, "sha": sha, "verdict": kind, "task": "0123abcd-0000-0000-0000-000000000000"}))
        return p

    def countersign(name: str, sha: str, why: str = "old test asserted buggy behavior") -> Path:
        p = countersigns / (name.replace("/", "__") + ".json")
        p.write_text(json.dumps({"branch": name, "sha": sha, "countersign": True, "why": why}))
        return p

    def remote_main() -> str:
        return subprocess.run(["git", f"--git-dir={origin}", "rev-parse", "main"], capture_output=True, text=True, check=True).stdout.strip()

    def move_origin(files: dict[str, str]) -> str:
        other = tmp_path / f"other{len(list(tmp_path.glob('other*')))}"
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
        sh(other, "config", "user.email", "o@o")
        sh(other, "config", "user.name", "o")
        for rel, text in files.items():
            (other / rel).parent.mkdir(parents=True, exist_ok=True)
            (other / rel).write_text(text)
        sh(other, "commit", "-qam", "someone pushed")
        sh(other, "push", "-q", "origin", "main")
        return sh(other, "rev-parse", "HEAD")

    return {
        "repo": repo,
        "origin": origin,
        "verdicts": verdicts,
        "test_verdicts": test_verdicts,
        "countersigns": countersigns,
        "state": state,
        "pings": pings,
        "statuses": statuses,
        "gh_state": gh_state,
        "branch": branch,
        "review": review_verdict,
        "tester": tester_verdict,
        "countersign": countersign,
        "remote_main": remote_main,
        "move_origin": move_origin,
    }


def outcome(state: Path) -> list[str]:
    return sorted(p.name.rsplit(".", 2)[-2] for p in (state / "done").glob("*.json"))


def test_review_without_tester_waits_and_does_not_push(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    G.main([])
    assert world["remote_main"]() == before
    assert (world["verdicts"] / "agent__0123abcd.json").exists()
    assert not world["gh_state"]["prs"]


def test_dual_pass_creates_pr_merges_and_deploys(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    merged = world["remote_main"]()
    assert outcome(world["state"]) == ["deployed"]
    assert sh(world["origin"], "show", f"{merged}:apps/web/src/b.ts") == "2"
    assert not (world["test_verdicts"] / "agent__0123abcd.json").exists()
    assert len(world["gh_state"]["prs"]) == 1
    assert world["gh_state"]["prs"][1]["state"] == "MERGED"


def test_tester_cannot_still_allowed_to_merge(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "cannot")
    G.main([])
    assert outcome(world["state"]) == ["deployed"]


def test_tester_fail_refuses_branch(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "fail")
    G.main([])
    assert world["remote_main"]() == before and outcome(world["state"]) == ["refused"]


def test_modified_existing_test_waits_for_countersign_then_merges(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/tests/existing.test.ts": "expect(2).toBe(2);\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == before
    assert (world["verdicts"] / "agent__0123abcd.json").exists()

    world["countersign"]("agent/0123abcd", sha)
    G.main([])
    assert outcome(world["state"]) == ["deployed"]
    assert not (world["countersigns"] / "agent__0123abcd.json").exists()


def test_flake_ci_failure_reruns_once_and_merges_when_green(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    calls = 0

    def checks_fn():
        nonlocal calls
        calls += 1
        fail_ui = calls == 1
        return [
            {"id": 10 + i + (100 if not fail_ui else 0), "name": n, "status": "completed",
             "conclusion": "failure" if (n == "test-ui" and fail_ui) else "success",
             "completed_at": f"2026-12-13T00:0{calls}:00Z",
             "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/555/job/{i + 1}",
             "app": {"slug": "github-actions"}}
            for i, n in enumerate(REQUIRED)
        ]

    world["gh_state"]["checks_by_sha"][sha] = checks_fn
    G.main([])
    assert world["gh_state"]["reruns"] == [555]
    assert outcome(world["state"]) == ["deployed"]


def test_repeat_ci_failure_settles_ci_failed_without_merge(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    calls = 0

    def always_red():
        nonlocal calls
        calls += 1
        return [
            {"id": 100 * calls + i, "name": n, "status": "completed",
             "conclusion": "failure" if n == "typecheck" else "success",
             "completed_at": f"2026-12-13T00:0{calls}:00Z",
             "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/777/job/{i + 1}",
             "app": {"slug": "github-actions"}}
            for i, n in enumerate(REQUIRED)
        ]

    world["gh_state"]["checks_by_sha"][sha] = always_red
    G.main([])
    assert world["gh_state"]["reruns"] == [777]
    assert world["remote_main"]() == before
    assert outcome(world["state"]) == ["ci_failed"]
    assert any("CI lỗi" in p for p in world["pings"])


def test_origin_moved_elsewhere_replays_exact_bytes_and_merges(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    moved = world["move_origin"]({"apps/web/src/a.ts": "A\nb\nc\nd\ne\nf\ng\nh\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    merged = world["remote_main"]()
    assert outcome(world["state"]) == ["deployed"] and merged != moved
    assert sh(world["origin"], "show", f"{merged}:apps/web/src/b.ts") == "2"
    assert sh(world["origin"], "show", f"{merged}:apps/web/src/a.ts") == "A\nb\nc\nd\ne\nf\ng\nh"


def test_origin_moved_in_same_file_is_refused(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/a.ts": "a\nb\nc\nd\ne\nf\ng\nH\n"})
    moved = world["move_origin"]({"apps/web/src/a.ts": "A\nb\nc\nd\ne\nf\ng\nh\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == moved and outcome(world["state"]) == ["refused"]


@pytest.mark.parametrize(
    "path",
    [
        "@acme/ui/src/shadcn/button.tsx", ".claude/settings.json", "apps/web/.env.local",
        "supabase/migrations/1.sql", "apps/web/package.json", "pnpm-lock.yaml",
        "apps/web/next.config.ts", ".github/workflows/ci.yml", "AGENTS.md", "Apps/Web/.ENV",
        "apps/web/tsconfig.json", ".pnpmfile.cjs", "vercel.ts", "apps/web/.vercelignore",
        "apps/web/src/middleware.ts", "apps/web/src/proxy.ts", "apps/web/src/instrumentation.ts",
        "apps/web/src/lib/vite.config.ts", "packages/db/src/x.ts", "apps/other/src/x.ts",
        "APPS/WEB/SRC/.env", "apps/web/src/../../../x.ts",
    ],
)
def test_dangerous_paths_are_refused(world, path: str) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {path: "x\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == before and outcome(world["state"]) == ["refused"]


def test_commit_added_after_review_is_refused(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    sh(world["repo"], "switch", "-q", "agent/0123abcd")
    (world["repo"] / "apps" / "web" / "src" / "b.ts").write_text("2 \n")
    sh(world["repo"], "commit", "-qam", "after review")
    sh(world["repo"], "switch", "-q", "main")
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == before and outcome(world["state"]) == ["refused"]


def test_symlink_is_refused_and_validate_e2e_rejects_it(world) -> None:
    sh(world["repo"], "switch", "-q", "-c", "agent/0123abcd", "origin/main")
    (world["repo"] / "apps" / "web" / "src").mkdir(parents=True, exist_ok=True)
    (world["repo"] / "apps" / "web" / "src" / "link.ts").symlink_to("/etc/hosts")
    sh(world["repo"], "add", "-A")
    sh(world["repo"], "commit", "-qm", "link")
    sha = sh(world["repo"], "rev-parse", "HEAD")
    sh(world["repo"], "switch", "-q", "main")
    world["review"]("agent/0123abcd", sha)
    with pytest.raises(G.Refuse):
        G.validate_branch_for_e2e("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert outcome(world["state"]) == ["refused"]


def test_validate_e2e_accepts_allowlisted_review_passed_branch(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    with pytest.raises(G.Refuse):
        G.validate_branch_for_e2e("agent/0123abcd", sha)
    world["review"]("agent/0123abcd", sha)
    assert G.validate_branch_for_e2e("agent/0123abcd", sha) == ["apps/web/src/b.ts"]


def test_deploy_is_watched_until_vercel_answers(world) -> None:
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    merge_sha = world["gh_state"]["prs"][1]["mergeCommit"]["oid"]
    world["pings"].clear()
    G.main([])
    assert world["pings"] == []
    world["statuses"][merge_sha] = "failure"
    G.main([])
    assert len(world["pings"]) == 1 and "LỖI" in world["pings"][0]
    G.main([])
    assert len(world["pings"]) == 1


def test_pure_addition_existing_test_needs_no_countersign(world) -> None:
    base_text = (world["repo"] / "apps" / "web" / "tests" / "existing.test.ts").read_text()
    sha = world["branch"](
        "agent/0123abcd",
        {"apps/web/tests/existing.test.ts": base_text + 'it("new case", () => expect(2).toBe(2));\n'},
    )
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert outcome(world["state"]) == ["deployed"]


@pytest.mark.parametrize(
    "snippet",
    [
        'vi.mock("./x");\n',
        'vi.doMock("./x");\n',
        "beforeEach(() => {});\n",
        "beforeAll(() => {});\n",
        "afterEach(() => {});\n",
        "afterAll(() => {});\n",
        'it.skip("x", () => {});\n',
        'test.only("x", () => {});\n',
        'it.todo("x");\n',
        'vi.stubEnv("A", "1");\n',
        'vi.stubGlobal("fetch", () => {});\n',
    ],
)
def test_addition_with_loosening_construct_still_requires_countersign(world, snippet: str) -> None:
    before = world["remote_main"]()
    base_text = (world["repo"] / "apps" / "web" / "tests" / "existing.test.ts").read_text()
    sha = world["branch"](
        "agent/0123abcd",
        {"apps/web/tests/existing.test.ts": base_text + snippet},
    )
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == before
    assert (world["verdicts"] / "agent__0123abcd.json").exists()

    world["countersign"]("agent/0123abcd", sha)
    G.main([])
    assert outcome(world["state"]) == ["deployed"]


def test_deleted_line_or_deleted_test_file_still_requires_countersign(world) -> None:
    before = world["remote_main"]()
    sh(world["repo"], "switch", "-q", "-c", "agent/0123abcd", "origin/main")
    sh(world["repo"], "rm", "-q", "apps/web/tests/existing.test.ts")
    sh(world["repo"], "commit", "-qm", "delete test")
    sha = sh(world["repo"], "rev-parse", "HEAD")
    sh(world["repo"], "switch", "-q", "main")
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    G.main([])
    assert world["remote_main"]() == before
    assert (world["verdicts"] / "agent__0123abcd.json").exists()


def test_synthetic_retro_id_pr_body_and_worktree_cleanup(world) -> None:
    wt = G.WT_ROOT / "wt-abcd1234"
    G.WT_ROOT.mkdir(parents=True, exist_ok=True)
    sh(world["repo"], "worktree", "add", "-q", "-b", "agent/abcd1234", str(wt), "origin/main")
    (wt / "apps" / "web" / "src" / "b.ts").write_text("retro\n")
    (wt / ".audit").mkdir(exist_ok=True)
    (wt / ".audit" / "agent__abcd1234.tsv").write_text("time\tstep\n1\tverify\n")
    sh(wt, "add", "apps/web/src/b.ts")
    sh(wt, "commit", "-qm", "chore: retro auto-fix")
    sha = sh(wt, "rev-parse", "HEAD")

    vpath = world["verdicts"] / "agent__abcd1234.json"
    vpath.write_text(json.dumps({"branch": "agent/abcd1234", "sha": sha, "verdict": "pass", "task": "abcd1234"}))
    world["tester"]("agent/abcd1234", sha, "pass")
    G.main([])

    assert outcome(world["state"]) == ["deployed"]
    pr = world["gh_state"]["prs"][1]
    assert "Task: Retro auto-fix (`abcd1234`)" in pr["body"]
    assert "?task=" not in pr["body"]
    assert (world["state"] / "audit" / "agent__abcd1234.tsv").read_text() == "time\tstep\n1\tverify\n"
    assert not wt.exists()
    branches = sh(world["repo"], "branch", "--list", "agent/abcd1234")
    assert branches == ""
