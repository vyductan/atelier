"""vdt_gate.py on a real temp bare repo: dual verdicts, countersign, PR + 4-job CI + rerun, merge, Vercel watch.

    PYTHONDONTWRITEBYTECODE=1 uv run --with pytest pytest -q team/bin/test_vdt_gate.py
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import vdt_gate as G

REQUIRED = ("changes", "static-check", "test-web", "test-ui")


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
        "annotations_by_id": {},  # check_id -> list[dict]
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

    def get_check_annotations(check_id: int, *, gh_repo: str | None = None) -> list[dict]:
        return list(gh_state["annotations_by_id"].get(check_id, []))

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
    monkeypatch.setattr(G, "get_check_annotations", get_check_annotations)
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
             "conclusion": "failure" if n == "static-check" else "success",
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


@pytest.fixture
def multi_repo_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    apps = tmp_path / "apps"
    sib_repo = apps / "vyductan.dev"
    sib_repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(sib_repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(sib_repo), "config", k, v], check=True)
    (sib_repo / "shared.txt").write_text("shared-ok\n")
    sh(sib_repo, "add", "-A")
    sh(sib_repo, "commit", "-qm", "init sib")

    local_repo = apps / "vscode-excalidraw"
    local_repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(local_repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(local_repo), "config", k, v], check=True)
    (local_repo / "src").mkdir()
    (local_repo / "src" / "app.ts").write_text("v1\n")
    (local_repo / "src" / "other.ts").write_text("keep\n")
    sh(local_repo, "add", "-A")
    sh(local_repo, "commit", "-qm", "init local")

    gh_origin = tmp_path / "gh_origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(gh_origin)], check=True)
    gh_repo = apps / "antigravity-in-chrome"
    subprocess.run(["git", "clone", "-q", str(gh_origin), str(gh_repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(gh_repo), "config", k, v], check=True)
    (gh_repo / "src").mkdir()
    (gh_repo / "src" / "hub.ts").write_text("hub\n")
    sh(gh_repo, "add", "-A")
    sh(gh_repo, "commit", "-qm", "init gh")
    sh(gh_repo, "push", "-q", "origin", "main")

    import sys

    check_script = (
        "import pathlib, sys; "
        "assert pathlib.Path('../vyductan.dev/shared.txt').read_text().strip() == 'shared-ok'; "
        "txt = pathlib.Path('src/app.ts').read_text().strip(); "
        "sys.exit(1 if txt == 'FAIL_CHECK' else 0)"
    )
    repos_cfg = tmp_path / "repos.json"
    repos_cfg.write_text(
        json.dumps(
            {
                "default": "vyductan.dev",
                "repos": {
                    "vyductan.dev": {
                        "path": str(sib_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["apps/web/src/"],
                        "forbidden_regex": "",
                        "test_file_regex": "",
                        "pnpm_dir": "",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": [],
                        "check_steps": [[sys.executable, "-c", "pass"]],
                        "post_merge_note": "",
                    },
                    "vscode-excalidraw": {
                        "path": str(local_repo),
                        "default_branch": "main",
                        "base_ref": "main",
                        "has_remote": False,
                        "gh_repo": None,
                        "ship_mode": "local-merge",
                        "qa_mode": "check-only",
                        "allow_prefix": ["src/", "mcp/"],
                        "forbidden_regex": "",
                        "test_file_regex": r"(^|/)[^/]+\.(test|spec)\.[a-z]+$",
                        "pnpm_dir": "",
                        "has_cargo": False,
                        "sibling_links": ["vyductan.dev"],
                        "required_ci_checks": [],
                        "check_steps": [[sys.executable, "-c", check_script]],
                        "post_merge_note": "Run pnpm install:local and Reload Window",
                    },
                    "antigravity-in-chrome": {
                        "path": str(gh_repo),
                        "default_branch": "main",
                        "base_ref": "origin/main",
                        "has_remote": True,
                        "gh_repo": "vyductan/antigravity-in-chrome",
                        "ship_mode": "github-pr",
                        "qa_mode": "check-only",
                        "allow_prefix": ["src/", "test/"],
                        "forbidden_regex": "",
                        "test_file_regex": r"(^test/|(^|/)[^/]+\.(test|spec)\.[a-z]+$)",
                        "pnpm_dir": "",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": ["check"],
                        "check_steps": [],
                        "post_merge_note": "Reload extension in chrome://extensions",
                    },
                },
            }
        )
    )

    state = tmp_path / "gate"
    verdicts = tmp_path / "verdicts"
    test_verdicts = verdicts / "test"
    countersigns = tmp_path / "countersign"
    wt_root = tmp_path / "vyductan-wt"
    verdicts.mkdir()
    test_verdicts.mkdir()
    countersigns.mkdir()
    wt_root.mkdir()

    for name, value in {
        "REPOS_CONFIG": repos_cfg,
        "WT_ROOT": wt_root,
        "VERDICTS": verdicts,
        "TEST_VERDICTS": test_verdicts,
        "COUNTERSIGNS": countersigns,
        "STATE": state,
        "PNPM_STORE": tmp_path / "pnpm-store",
        "CI_POLL_INTERVAL_S": 0.0,
        "DEPLOY_WAIT_LIMIT_S": 0.05,
        "CI_WAIT_LIMIT_S": 5.0,
    }.items():
        monkeypatch.setattr(G, name, value)

    pings: list[str] = []
    monkeypatch.setattr(G, "ping", lambda title, msg: pings.append(f"{title}: {msg}"))
    monkeypatch.setattr(G, "deploy_state", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("deploy_state should not run for github-pr")))

    return {
        "tmp_path": tmp_path,
        "sib_repo": sib_repo,
        "local_repo": local_repo,
        "gh_origin": gh_origin,
        "gh_repo": gh_repo,
        "wt_root": wt_root,
        "verdicts": verdicts,
        "test_verdicts": test_verdicts,
        "state": state,
        "pings": pings,
    }


def _make_wt_commit(repo_dir: Path, wt_root: Path, id8: str, files: dict[str, str]) -> tuple[Path, str]:
    wt = wt_root / f"wt-{id8}"
    subprocess.run(["git", "-C", str(repo_dir), "worktree", "add", "-q", "-b", f"agent/{id8}", str(wt), "main"], check=True)
    for rel, text in files.items():
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text(text)
    (wt / ".audit").mkdir(exist_ok=True)
    (wt / ".audit" / f"agent__{id8}.tsv").write_text("time\tstep\n1\tverify\n")
    sh(wt, "add", *files.keys())
    sh(wt, "commit", "-qm", f"feat: {id8}")
    return wt, sh(wt, "rev-parse", "HEAD")


def test_local_merge_dirty_busy_then_clean_merges_and_cleans_up(multi_repo_world) -> None:
    w = multi_repo_world
    id8 = "a1b2c3d4"
    wt, sha = _make_wt_commit(w["local_repo"], w["wt_root"], id8, {"src/app.ts": "v2\n"})
    (w["verdicts"] / f"agent__{id8}.json").write_text(
        json.dumps({"branch": f"agent/{id8}", "sha": sha, "verdict": "pass", "task": f"{id8}-0000-0000-0000-000000000000", "repo": "vscode-excalidraw"})
    )
    (w["test_verdicts"] / f"agent__{id8}.json").write_text(
        json.dumps({"branch": f"agent/{id8}", "sha": sha, "verdict": "pass", "task": id8, "repo": "vscode-excalidraw"})
    )

    main_before = sh(w["local_repo"], "rev-parse", "HEAD")
    (w["local_repo"] / "dirty.txt").write_text("uncommitted")
    G.main([])
    assert sh(w["local_repo"], "rev-parse", "HEAD") == main_before
    assert (w["verdicts"] / f"agent__{id8}.json").exists()
    assert wt.exists()
    (w["local_repo"] / "dirty.txt").unlink()

    # Main advances elsewhere -> byte-exact rebase + check + ff merge + post_merge_note + cleanup
    (w["local_repo"] / "src" / "other.ts").write_text("updated\n")
    sh(w["local_repo"], "add", "src/other.ts")
    sh(w["local_repo"], "commit", "-qm", "main advance")

    G.main([])
    assert outcome(w["state"]) == ["deployed"]
    assert (w["local_repo"] / "src" / "app.ts").read_text() == "v2\n"
    assert (w["local_repo"] / "src" / "other.ts").read_text() == "updated\n"
    assert not wt.exists()
    assert sh(w["local_repo"], "branch", "--list", f"agent/{id8}") == ""
    assert (w["state"] / "audit" / f"agent__{id8}.tsv").is_file()
    gate_log = (w["state"] / "gate.log").read_text()
    assert "LOCAL MERGED" in gate_log
    assert "NHẮC NGƯỜI DÙNG: Run pnpm install:local and Reload Window" in gate_log


def test_local_merge_failing_check_settles_ci_failed_and_blocks_forbidden_paths(multi_repo_world) -> None:
    w = multi_repo_world
    id_fail = "b2c3d4e5"
    _wt1, sha1 = _make_wt_commit(w["local_repo"], w["wt_root"], id_fail, {"src/app.ts": "FAIL_CHECK\n"})
    (w["verdicts"] / f"agent__{id_fail}.json").write_text(
        json.dumps({"branch": f"agent/{id_fail}", "sha": sha1, "verdict": "pass", "task": id_fail, "repo": "vscode-excalidraw"})
    )
    (w["test_verdicts"] / f"agent__{id_fail}.json").write_text(
        json.dumps({"branch": f"agent/{id_fail}", "sha": sha1, "verdict": "pass", "task": id_fail, "repo": "vscode-excalidraw"})
    )
    main_before = sh(w["local_repo"], "rev-parse", "HEAD")
    G.main([])
    assert sh(w["local_repo"], "rev-parse", "HEAD") == main_before
    assert outcome(w["state"]) == ["ci_failed"]

    id_bad = "c3d4e5f6"
    _wt2, sha2 = _make_wt_commit(w["local_repo"], w["wt_root"], id_bad, {"Cargo.toml": "[package]\n"})
    (w["verdicts"] / f"agent__{id_bad}.json").write_text(
        json.dumps({"branch": f"agent/{id_bad}", "sha": sha2, "verdict": "pass", "task": id_bad, "repo": "vscode-excalidraw"})
    )
    (w["test_verdicts"] / f"agent__{id_bad}.json").write_text(
        json.dumps({"branch": f"agent/{id_bad}", "sha": sha2, "verdict": "pass", "task": id_bad, "repo": "vscode-excalidraw"})
    )
    G.main([])
    assert "refused" in outcome(w["state"])

    # Worktree belongs to sib_repo (vyductan.dev), verdict claims vscode-excalidraw -> refused
    id_mis = "d4e5f6a7"
    _wt3, sha3 = _make_wt_commit(w["sib_repo"], w["wt_root"], id_mis, {"src/app.ts": "v2\n"})
    (w["verdicts"] / f"agent__{id_mis}.json").write_text(
        json.dumps({"branch": f"agent/{id_mis}", "sha": sha3, "verdict": "pass", "task": id_mis, "repo": "vscode-excalidraw"})
    )
    (w["test_verdicts"] / f"agent__{id_mis}.json").write_text(
        json.dumps({"branch": f"agent/{id_mis}", "sha": sha3, "verdict": "pass", "task": id_mis, "repo": "vscode-excalidraw"})
    )
    G.main([])
    assert outcome(w["state"]).count("refused") == 2


def test_github_pr_non_default_repo_skips_vercel_and_merges(multi_repo_world, monkeypatch: pytest.MonkeyPatch) -> None:
    w = multi_repo_world
    id8 = "e5f6a7b8"
    wt, sha = _make_wt_commit(w["gh_repo"], w["wt_root"], id8, {"src/hub.ts": "hub v2\n"})
    (w["verdicts"] / f"agent__{id8}.json").write_text(
        json.dumps({"branch": f"agent/{id8}", "sha": sha, "verdict": "pass", "task": id8, "repo": "antigravity-in-chrome"})
    )
    (w["test_verdicts"] / f"agent__{id8}.json").write_text(
        json.dumps({"branch": f"agent/{id8}", "sha": sha, "verdict": "pass", "task": id8, "repo": "antigravity-in-chrome"})
    )

    seen_gh_repos: list[str | None] = []
    pr_state: dict[str, dict] = {}

    def fake_find(branch: str, *, gh_repo: str | None = None):
        seen_gh_repos.append(gh_repo)
        return pr_state.get(branch)

    def fake_create(branch: str, title: str, body: str, *, gh_repo: str | None = None):
        seen_gh_repos.append(gh_repo)
        pr_state[branch] = {
            "number": 7,
            "url": f"https://github.com/{gh_repo}/pull/7",
            "state": "OPEN",
            "headRefName": branch,
            "headRefOid": sha,
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "mergeCommit": None,
            "body": body,
        }
        return {"number": 7, "url": pr_state[branch]["url"], "headRefOid": sha}

    def fake_checks(check_sha: str, *, gh_repo: str | None = None):
        seen_gh_repos.append(gh_repo)
        return [{"id": 1, "name": "check", "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"}}]

    def fake_view(pr_num: int, *, gh_repo: str | None = None):
        seen_gh_repos.append(gh_repo)
        return dict(next(iter(pr_state.values())))

    def fake_merge(pr_num: int, head_sha: str, *, gh_repo: str | None = None):
        seen_gh_repos.append(gh_repo)
        pr = next(iter(pr_state.values()))
        wt_m = w["tmp_path"] / "gh_merge"
        subprocess.run(["git", "clone", "-q", str(w["gh_origin"]), str(wt_m)], check=True)
        sh(wt_m, "config", "user.email", "gh@gh")
        sh(wt_m, "config", "user.name", "gh")
        sh(wt_m, "fetch", "-q", "origin", pr["headRefName"])
        sh(wt_m, "merge", "--squash", "-q", "FETCH_HEAD")
        sh(wt_m, "commit", "-qm", "squash (#7)")
        merge_sha = sh(wt_m, "rev-parse", "HEAD")
        sh(wt_m, "push", "-q", "origin", "main")
        pr["state"] = "MERGED"
        pr["mergeCommit"] = {"oid": merge_sha}

    monkeypatch.setattr(G, "find_open_pr", fake_find)
    monkeypatch.setattr(G, "create_pr", fake_create)
    monkeypatch.setattr(G, "get_ci_checks", fake_checks)
    monkeypatch.setattr(G, "get_pr_view", fake_view)
    monkeypatch.setattr(G, "merge_pr", fake_merge)

    G.main([])
    assert outcome(w["state"]) == ["deployed"]
    assert all(r == "vyductan/antigravity-in-chrome" for r in seen_gh_repos)
    assert "Repo: `antigravity-in-chrome`" in pr_state[f"agent/{id8}"]["body"]
    assert not wt.exists()
    gate_log = (w["state"] / "gate.log").read_text()
    assert "MERGED: PR #7" in gate_log
    assert "Reload extension in chrome://extensions" in gate_log


@pytest.mark.parametrize(
    ("files", "conclusions"),
    [
        (
            {"apps/web/src/b.ts": "2\n"},
            {"changes": "success", "static-check": "success", "test-web": "success", "test-ui": "skipped"},
        ),
        (
            {"docs/guide.md": "# doc\n"},
            {"changes": "success", "static-check": "skipped", "test-web": "skipped", "test-ui": "skipped"},
        ),
    ],
)
def test_skipped_path_filtered_checks_pass_and_merge(world, files: dict[str, str], conclusions: dict[str, str]) -> None:
    sha = world["branch"]("agent/0123abcd", files)
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    world["gh_state"]["checks_by_sha"][sha] = [
        {
            "id": i + 1,
            "name": n,
            "status": "completed",
            "conclusion": conclusions[n],
            "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/600/job/{i + 1}",
            "app": {"slug": "github-actions"},
        }
        for i, n in enumerate(REQUIRED)
    ]
    G.main([])
    assert outcome(world["state"]) == ["deployed"]
    assert world["gh_state"]["reruns"] == []


def test_changes_job_failure_blocks_merge_even_when_downstream_skipped(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    calls = 0

    def failing_changes():
        nonlocal calls
        calls += 1
        return [
            {
                "id": 100 * calls + i,
                "name": n,
                "status": "completed",
                "conclusion": "failure" if n == "changes" else "skipped",
                "completed_at": f"2026-12-18T00:0{calls}:00Z",
                "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/778/job/{i + 1}",
                "app": {"slug": "github-actions"},
            }
            for i, n in enumerate(REQUIRED)
        ]

    world["gh_state"]["checks_by_sha"][sha] = failing_changes
    G.main([])
    assert world["gh_state"]["reruns"] == [778]
    assert world["remote_main"]() == before
    assert outcome(world["state"]) == ["ci_failed"]
    assert any("CI lỗi" in p for p in world["pings"])


def test_merge_pr_passes_skip_main_ci_trailer_without_skip_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[tuple[str, ...]] = []

    def fake_gh_run(*args: str, timeout: int = 60):
        recorded.append(args)
        return subprocess.CompletedProcess(args=["gh", *args], returncode=0, stdout="", stderr="")

    monkeypatch.setattr(G, "gh_run", fake_gh_run)
    sha = "a" * 40
    G.merge_pr(42, sha)
    assert len(recorded) == 1
    cmd = recorded[0]
    assert "--body" in cmd
    body = cmd[cmd.index("--body") + 1]
    assert "Skip-Main-CI: pr-verified" in body
    lowered = body.lower()
    assert "[skip ci]" not in lowered
    assert "[ci skip]" not in lowered
    assert "[vercel skip]" not in lowered


def test_ci_billing_quota_block_skips_rerun_and_settles_ci_quota(world) -> None:
    before = world["remote_main"]()
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    world["gh_state"]["checks_by_sha"][sha] = [
        {
            "id": 900 + i,
            "name": n,
            "status": "completed",
            "conclusion": "failure" if n == "changes" else "skipped",
            "details_url": f"https://github.com/vyductan/vyductan.dev/actions/runs/888/job/{900 + i}",
            "app": {"slug": "github-actions"},
        }
        for i, n in enumerate(REQUIRED)
    ]
    world["gh_state"]["annotations_by_id"][900] = [
        {
            "annotation_level": "failure",
            "message": (
                "The job was not started because recent account payments have failed or your spending "
                "limit needs to be increased. Please check the 'Billing & plans' section in your settings"
            ),
        }
    ]
    G.main([])
    assert world["gh_state"]["reruns"] == []
    assert world["remote_main"]() == before
    assert outcome(world["state"]) == ["ci_quota"]
    gate_log = (world["state"] / "gate.log").read_text()
    assert "CI BỊ CHẶN QUOTA" in gate_log
    assert any("hết quota GitHub Actions" in p for p in world["pings"])


def test_default_repo_uses_required_ci_checks_from_repos_json(world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repos_cfg = tmp_path / "repos.json"
    repos_cfg.write_text(
        json.dumps(
            {
                "default": "vyductan.dev",
                "repos": {
                    "vyductan.dev": {
                        "path": str(world["repo"]),
                        "default_branch": "main",
                        "base_ref": "origin/main",
                        "has_remote": True,
                        "gh_repo": "vyductan/vyductan.dev",
                        "ship_mode": "github-pr-vercel",
                        "qa_mode": "vyductan-e2e",
                        "allow_prefix": ["apps/web/src/"],
                        "forbidden_regex": "",
                        "test_file_regex": r"(^apps/web/tests/|(^|/)[^/]+\.(test|spec)\.[a-z]+$)",
                        "pnpm_dir": ".",
                        "has_cargo": False,
                        "sibling_links": [],
                        "required_ci_checks": ["custom-check"],
                        "check_steps": [],
                        "post_merge_note": "",
                    }
                },
            }
        )
    )
    monkeypatch.setattr(G, "REPOS_CONFIG", repos_cfg)
    sha = world["branch"]("agent/0123abcd", {"apps/web/src/b.ts": "2\n"})
    world["review"]("agent/0123abcd", sha)
    world["tester"]("agent/0123abcd", sha, "pass")
    world["gh_state"]["checks_by_sha"][sha] = [
        {
            "id": 1,
            "name": "custom-check",
            "status": "completed",
            "conclusion": "success",
            "details_url": "https://github.com/vyductan/vyductan.dev/actions/runs/999/job/1",
            "app": {"slug": "github-actions"},
        }
    ]
    G.main([])
    assert outcome(world["state"]) == ["deployed"]


def test_parse_migration_list_json_and_table() -> None:
    json_out = (
        "Connecting to remote database...\n"
        '{"migrations":['
        '{"local":"20261214103226","remote":"20261214103226","time":"2026-12-14 10:32:26"},'
        '{"local":"20261219120000","remote":"","time":""}'
        '],"message":"Migrations listed"}\n'
    )
    local_only, remote = G.parse_migration_list(json_out)
    assert local_only == ["20261219120000"]
    assert remote == ["20261214103226"]

    table_out = (
        "   Local          | Remote         | Time (UTC)\n"
        "  ----------------|----------------|--------------------\n"
        "   20261214103226 | 20261214103226 | 2026-12-14 10:32:26\n"
        "   20261219120000 |                |\n"
    )
    local_only_t, remote_t = G.parse_migration_list(table_out)
    assert local_only_t == ["20261219120000"]
    assert remote_t == ["20261214103226"]

    with pytest.raises(ValueError):
        G.parse_migration_list("unexpected garbage output with no rows")
