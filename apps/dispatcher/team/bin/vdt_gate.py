#!/usr/bin/env python3
"""Merge-and-deploy gate for vyductan multi-repo team (CoS runs via team/bin/vdt-gate.sh).

    python3 team/bin/vdt_gate.py                         # one pass across queued verdicts
    python3 team/bin/vdt_gate.py --check                 # say what would run, touch nothing
    python3 team/bin/vdt_gate.py --validate-e2e <br> <sha>  # pre-merge e2e-stack allowlist check

Inputs:
- `~/.vyductan-team/verdicts/<branch>.json` written ONLY by `review-verdict.sh` (`verdict == "pass"`).
- `~/.vyductan-team/verdicts/test/<branch>.json` written ONLY by `tester-verdict.sh` (`pass` or `cannot`).
- `~/.vyductan-team/countersign/<branch>.json` written ONLY by `vdt-countersign.sh` when existing
  test files (`apps/web/tests/**` or repo-matched `test_file_regex`) are modified or deleted.

Pipelines by repo `ship_mode` (`team/repos.json`):
- `github-pr-vercel` (`vyductan.dev`): push branch -> GitHub PR -> CI -> squash-merge -> watch Vercel deploy.
- `github-pr` (`vyductan-react`, `antigravity-in-chrome`, `vscode-md`): push branch -> GitHub PR -> CI -> squash-merge.
- `local-merge` (`design-canvas`, `vn-portfolio`, `test-lab`, `vscode-excalidraw`): check clean main ->
  detached temp worktree check -> fast-forward merge into local `main` -> post-merge notice.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

try:
    import vdt_repos as R
except ImportError:
    _REPOS_MOD_PATH = Path(__file__).resolve().with_name("vdt_repos.py")
    _SPEC = importlib.util.spec_from_file_location("vdt_repos", _REPOS_MOD_PATH)
    assert _SPEC and _SPEC.loader
    R = importlib.util.module_from_spec(_SPEC)
    sys.modules["vdt_repos"] = R
    _SPEC.loader.exec_module(R)

HOME = Path.home()
REPO = HOME / "Developer" / "vyductan" / "apps" / "vyductan.dev"
_DEFAULT_REPO_PATH = REPO
REPOS_CONFIG = R.REPOS_FILE
WT_ROOT = HOME / "Developer" / "vyductan-wt"
VERDICTS = HOME / ".vyductan-team" / "verdicts"
TEST_VERDICTS = VERDICTS / "test"
COUNTERSIGNS = HOME / ".vyductan-team" / "countersign"
STATE = HOME / ".vyductan-team" / "gate"
PNPM_STORE = HOME / ".vyductan-team" / "review" / "pnpm"
GH_REPO = "vyductan/vyductan.dev"
NTFY_TOPIC = HOME / ".atelier" / "openmausbot" / "secrets" / "ntfy-topic"
NO_HOOKS = ("-c", "core.hooksPath=/dev/null")
BRANCH = re.compile(r"^agent/[0-9a-f]{8}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
TEST_LOOSENING_RE = re.compile(
    r"\b(?:vi\.mock|vi\.doMock|vi\.stubEnv|vi\.stubGlobal|beforeEach|beforeAll|afterEach|afterAll)\b|\.(?:skip|only|todo)\b"
)
RUN_ID_RE = re.compile(r"/actions/runs/(\d+)")
QUOTA_ANNOTATION_RE = re.compile(
    r"(?:spending limit|account payments have failed|billing\s*&\s*plans|actions minutes)",
    re.IGNORECASE,
)
WATCH_LIMIT_S = 45 * 60
CI_WAIT_LIMIT_S = 20 * 60
DEPLOY_WAIT_LIMIT_S = 10 * 60
CI_POLL_INTERVAL_S = 20.0
RERUN_PROPAGATION_GRACE_S = 45.0
MIGRATION_FILE_RE = re.compile(r"^supabase/migrations/(\d{14})_[a-z0-9_]+\.sql$")
MIGRATION_ROW_RE = re.compile(r"^\s*(\d{8,14})?\s*\|\s*(\d{8,14})?\s*\|")
LOCAL_MIGRATE_TIMEOUT_S = 180
E2E_REFRESH_TIMEOUT_S = 180
LOCAL_CHECK_TIMEOUT_S = 10 * 60
GATE_PATH = "/Users/vyductan/.cargo/bin:/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

REQUIRED_CI_CHECKS = ("changes", "static-check", "test-web", "test-ui")
SKIP_MAIN_CI_TRAILER = "Skip-Main-CI: pr-verified"
TEST_FILE_RE = re.compile(r"(^apps/web/tests/|(^|/)[^/]+\.(test|spec)\.[a-z]+$)", re.IGNORECASE)

#: What a bot change MAY ship by itself (lower case): the app's own code.
ALLOWED_PREFIX = ("apps/web/src/", "apps/web/tests/", "@acme/ui/src/", "docs/")
#: Inside the allowlist still for the person: vendored shadcn, env files, runtime entry points
#: and any build/tool config.
FORBIDDEN_IN_ALLOWED = re.compile(
    r"(^@acme/ui/src/shadcn/|(^|/)\.env|(^|/)(middleware|proxy|instrumentation(-client)?)\.[a-z]+$|(^|/)[^/]*\.config\.[a-z]+$|"
    r"(^|/)tsconfig[^/]*\.json$|(^|/)\.claude(/|$)|(^|/)\.git(/|$)|(^|/)migrations(/|$))"
)


class Refuse(Exception):
    pass


class Busy(Exception):
    pass


class QuotaBlocked(Exception):
    pass


def _default_repo_from_globals() -> R.RepoConfig:
    return R.RepoConfig(
        slug=R.DEFAULT_REPO,
        raw_path=str(REPO),
        path=REPO,
        default_branch="main",
        base_ref="origin/main",
        has_remote=True,
        gh_repo=GH_REPO,
        ship_mode="github-pr-vercel",
        qa_mode="vyductan-e2e",
        allow_prefix=ALLOWED_PREFIX,
        forbidden_regex=FORBIDDEN_IN_ALLOWED,
        test_file_regex=TEST_FILE_RE,
        pnpm_dir=".",
        has_cargo=False,
        sibling_links=(),
        required_ci_checks=REQUIRED_CI_CHECKS,
        check_steps=(),
        post_merge_note="",
    )


def resolve_repo(verdict: dict, branch: str, *, check_wt: bool = True) -> R.RepoConfig:
    """Resolve and validate RepoConfig from verdict['repo'] (default vyductan.dev) against wt-<id8>."""
    slug = str(verdict.get("repo") or R.DEFAULT_REPO)
    if REPOS_CONFIG == R.REPOS_FILE and slug == R.DEFAULT_REPO and REPO != _DEFAULT_REPO_PATH:
        repo = _default_repo_from_globals()
    else:
        try:
            repos = R.load_repos(REPOS_CONFIG, home=HOME)
        except (OSError, ValueError) as exc:
            raise Refuse(f"lỗi cấu hình repos.json: {exc}") from None
        if slug not in repos:
            raise Refuse(f"repo không hợp lệ: {slug}")
        repo = repos[slug]

    if check_wt and "/" in branch:
        id8 = branch.split("/", 1)[1]
        wt = WT_ROOT / f"wt-{id8}"
        if wt.is_dir() and not wt.is_symlink():
            if R.detect_repo_for_worktree(wt, {repo.slug: repo}) is None:
                raise Refuse(f"worktree wt-{id8} không thuộc repo {repo.slug}")
    return repo


def _repo_cwd(repo: R.RepoConfig | None) -> Path:
    return repo.path if repo is not None else REPO


def _base_ref_expr(repo: R.RepoConfig) -> str:
    return repo.base_ref if repo.has_remote else f"refs/heads/{repo.default_branch}"


def forbidden(path: str, repo: R.RepoConfig | None = None) -> bool:
    if repo is not None:
        return R.is_forbidden_path(repo, path)
    p = path.lower()
    if ".." in p.split("/") or not p.startswith(ALLOWED_PREFIX):
        return True
    return bool(FORBIDDEN_IN_ALLOWED.search(p))


def git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    done = subprocess.run(["git", *NO_HOOKS, "-C", str(cwd or REPO), *args], capture_output=True, text=True)
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])}: {done.stderr.strip()[:200]}")
    return done.stdout.strip()


def gh_run(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)


def log(line: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "gate.log").open("a") as fh:
        fh.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {line}\n")
    print(line, flush=True)


def ping(title: str, message: str) -> None:
    """ntfy, best effort (topic is a secret file, never in the repo)."""
    try:
        topic = NTFY_TOPIC.read_text().strip()
        body = json.dumps({"topic": topic, "title": title, "message": message[:500], "tags": ["rocket"]}).encode()
        req = urllib.request.Request("https://ntfy.sh", data=body, headers={"content-type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
    except Exception:  # noqa: BLE001 - a ping never blocks the gate
        pass


def deploy_state(sha: str, *, gh_repo: str | None = None) -> str:
    """Combined GitHub commit status (Vercel posts it): success, failure, error or pending."""
    target = gh_repo or GH_REPO
    done = gh_run("api", f"repos/{target}/commits/{sha}/status", "--jq", ".state", timeout=30)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else "pending"


def change(base: str, tip: str, repo: R.RepoConfig | None = None) -> dict[str, str | None]:
    """What base..tip leaves behind, exactly: {path: "<mode> <blob>"} (None = deleted)."""
    cwd = _repo_cwd(repo)
    paths = [p for p in git("diff", "--name-only", "-z", "--no-renames", base, tip, cwd=cwd).split("\0") if p]
    out: dict[str, str | None] = dict.fromkeys(paths)
    if paths:
        for row in git("ls-tree", "-z", tip, "--", *paths, cwd=cwd).split("\0"):
            if row:
                meta, path = row.split("\t", 1)
                mode, _kind, blob = meta.split()
                out[path] = f"{mode} {blob}"
    return out


def _test_diff_requires_countersign(base: str, tip: str, path: str, repo: R.RepoConfig | None = None) -> bool:
    """Return True when a modified existing test deletes lines or adds test-loosening constructs."""
    cwd = _repo_cwd(repo)
    raw = subprocess.run(
        ["git", *NO_HOOKS, "-C", str(cwd), "diff", "--unified=0", "--no-renames", base, tip, "--", path],
        capture_output=True,
        text=True,
    )
    if raw.returncode != 0:
        raise RuntimeError(f"git diff {path}: {raw.stderr.strip()[:200]}")
    for line in raw.stdout.splitlines():
        if line.startswith("-") and not line.startswith("--- "):
            return True
        if line.startswith("+") and not line.startswith("+++ "):
            if TEST_LOOSENING_RE.search(line[1:]):
                return True
    return False


def _matches_test_file(path: str, repo: R.RepoConfig | None = None) -> bool:
    if repo is not None:
        return R.is_test_file(repo, path)
    return bool(TEST_FILE_RE.search(path))


def modified_existing_tests(base: str, tip: str, repo: R.RepoConfig | None = None) -> list[str]:
    """Existing test files deleted, losing lines, or adding test-loosening constructs."""
    cwd = _repo_cwd(repo)
    raw = subprocess.run(
        ["git", *NO_HOOKS, "-C", str(cwd), "diff", "--name-status", "-z", "--no-renames", base, tip],
        capture_output=True,
        text=True,
    )
    if raw.returncode != 0:
        raise RuntimeError(f"git diff --name-status: {raw.stderr.strip()[:200]}")
    tokens = [t for t in raw.stdout.split("\0") if t != ""]
    out: list[str] = []
    i = 0
    while i + 1 < len(tokens):
        status, path = tokens[i], tokens[i + 1]
        i += 2
        if status.startswith("A") or not _matches_test_file(path, repo):
            continue
        if (
            status.startswith("D")
            or not status.startswith("M")
            or _test_diff_requires_countersign(base, tip, path, repo)
        ):
            out.append(path)
    return out


def same_change(main: str, a: str, b: str, repo: R.RepoConfig | None = None) -> bool:
    """b is a rebase of reviewed a onto main that leaves the same bytes and keeps main's work."""
    cwd = _repo_cwd(repo)
    base_a = git("merge-base", main, a, cwd=cwd)
    approved = change(base_a, a, repo)
    if set(approved) & set(change(base_a, main, repo)):
        return False
    return approved == change(git("merge-base", main, b, cwd=cwd), b, repo)


def rebase_exact(main: str, sha: str, repo: R.RepoConfig | None = None) -> str:
    """The reviewed commits replayed on main in a temp worktree, byte for byte, or Refuse."""
    cwd = _repo_cwd(repo)
    base = git("merge-base", main, sha, cwd=cwd)
    approved = change(base, sha, repo)
    if touched := sorted(set(approved) & set(change(base, main, repo))):
        raise Refuse(f"main cũng sửa {', '.join(touched[:3])} — cần Dev rebase và Review lại")
    tmp = Path(tempfile.mkdtemp(prefix="vdt-gate-")).resolve()
    work = tmp / "wt"
    try:
        git("worktree", "add", "-q", "--detach", str(work), sha, cwd=cwd)
        done = subprocess.run(
            [
                "git",
                *NO_HOOKS,
                "-c",
                "user.name=vdt-gate",
                "-c",
                "user.email=gate@vyductan.local",
                "-C",
                str(work),
                "rebase",
                "-q",
                "--committer-date-is-author-date",
                main,
            ],
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_EDITOR": "true"},
        )
        if done.returncode != 0:
            subprocess.run(["git", *NO_HOOKS, "-C", str(work), "rebase", "--abort"], capture_output=True)
            raise Refuse("rebase lên main bị xung đột — cần Dev rebase và Review lại")
        new = git("rev-parse", "HEAD", cwd=work)
    finally:
        git("worktree", "remove", "--force", str(work), cwd=cwd, check=False)
        shutil.rmtree(tmp, ignore_errors=True)
    if change(main, new, repo) != approved:
        raise Refuse("rebase không ra đúng các file đã duyệt — cần Review lại")
    return new


def _validate_tree_changes(main: str, sha: str, repo: R.RepoConfig | None = None) -> list[str]:
    cwd = _repo_cwd(repo)
    changed_map = change(git("merge-base", main, sha, cwd=cwd), sha, repo)
    changed = list(changed_map)
    if not changed:
        raise Refuse("nhánh không đổi file nào")
    if bad := [p for p in changed if forbidden(p, repo)]:
        raise Refuse(f"chạm chỗ cần người duyệt: {', '.join(bad[:4])}")
    # Only regular files: a symlink (120000) or submodule (160000) can point outside the app.
    if odd := [p for p, v in changed_map.items() if v and v.split()[0] not in ("100644", "100755")]:
        raise Refuse(f"symlink/submodule cần người duyệt: {', '.join(odd[:4])}")
    return changed


def validate_branch_for_e2e(branch: str, sha: str) -> list[str]:
    """Validate Review `pass` + allowlist/regular-file invariants before e2e-stack checks out a branch."""
    if not BRANCH.match(branch) or not SHA.match(sha):
        raise Refuse("thiếu nhánh agent/<8 hex> hoặc sha 40 ký tự")
    vpath = VERDICTS / (branch.replace("/", "__") + ".json")
    try:
        verdict = json.loads(vpath.read_text())
    except (OSError, ValueError):
        raise Refuse(f"chưa có verdict Review hợp lệ cho {branch}") from None
    if verdict.get("verdict") != "pass" or verdict.get("branch") != branch or verdict.get("sha") != sha:
        raise Refuse(f"Review chưa pass đúng {branch} @ {sha[:9]}")
    repo = resolve_repo(verdict, branch, check_wt=False)
    if repo.qa_mode != "vyductan-e2e":
        raise Refuse(f"repo {repo.slug} dùng qa_mode={repo.qa_mode}, không chạy e2e-stack")
    if git("cat-file", "-t", sha, cwd=repo.path, check=False) != "commit":
        raise Refuse(f"không tìm thấy commit {sha[:9]} trong repo")
    head = git("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", cwd=repo.path, check=False)
    if head != sha:
        raise Refuse(f"đầu nhánh là {head[:9] or 'không có'}, không khớp {sha[:9]}")
    main = git("rev-parse", _base_ref_expr(repo), cwd=repo.path)
    return _validate_tree_changes(main, sha, repo)


def read_tester_verdict(
    filename: str,
    branch: str,
    reviewed_sha: str,
    head_sha: str,
    repo: R.RepoConfig | None = None,
) -> str:
    """Require Tester verdict `pass` or `cannot` matching branch, repo, & reviewed/head SHA."""
    tpath = TEST_VERDICTS / filename
    try:
        tv = json.loads(tpath.read_text())
    except OSError:
        raise Busy("chờ Tester chấm nhánh") from None
    except ValueError:
        raise Refuse("verdict của Tester hỏng JSON") from None
    tv_repo = tv.get("repo")
    if repo is not None and tv_repo and str(tv_repo) != repo.slug:
        raise Refuse(f"verdict Tester thuộc repo {tv_repo}, không phải {repo.slug}")
    if tv.get("branch") != branch or tv.get("sha") not in (reviewed_sha, head_sha):
        raise Busy("chờ Tester chấm đúng commit hiện tại")
    kind = str(tv.get("verdict", ""))
    if kind in ("fail", "env"):
        raise Refuse(f"Tester báo {kind} — không merge")
    if kind not in ("pass", "cannot"):
        raise Refuse(f"verdict Tester không hợp lệ: {kind}")
    return kind


def require_countersign_if_needed(
    filename: str,
    branch: str,
    reviewed_sha: str,
    main: str,
    sha: str,
    repo: R.RepoConfig | None = None,
) -> None:
    base = git("merge-base", main, sha, cwd=_repo_cwd(repo))
    mod_tests = modified_existing_tests(base, sha, repo)
    if not mod_tests:
        return
    cpath = COUNTERSIGNS / filename
    try:
        cs = json.loads(cpath.read_text())
    except (OSError, ValueError):
        cs = {}
    cs_repo = cs.get("repo")
    repo_ok = repo is None or not cs_repo or str(cs_repo) == repo.slug
    if repo_ok and cs.get("branch") == branch and cs.get("sha") == reviewed_sha and cs.get("countersign") is True:
        return
    raise Busy(
        f"CHỜ COS KÝ: sửa/xóa test cũ ({', '.join(mod_tests[:4])}) — kiểm lý do của Review rồi chạy vdt-countersign.sh"
    )


def checks(
    verdict: dict,
    filename: str,
    repo: R.RepoConfig | None = None,
) -> tuple[str, list[str], str, str]:
    """Return (push_sha, changed paths, test_verdict, main_sha) or raise Busy/Refuse."""
    branch, reviewed_sha = str(verdict.get("branch", "")), str(verdict.get("sha", ""))
    if not BRANCH.match(branch) or not SHA.match(reviewed_sha):
        raise Refuse("phán quyết thiếu nhánh agent/<8 hex> hoặc sha 40 ký tự")
    target = repo or _default_repo_from_globals()
    cwd = target.path
    main = git("rev-parse", _base_ref_expr(target), cwd=cwd)
    head = git("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", cwd=cwd, check=False)
    sha = reviewed_sha
    if head != reviewed_sha:
        if not (head and git("cat-file", "-t", reviewed_sha, cwd=cwd, check=False) == "commit" and same_change(main, reviewed_sha, head, target)):
            raise Refuse(f"đầu nhánh là {head[:9] or 'không có'}, Review duyệt {reviewed_sha[:9]}")
        sha = head
    test_verdict = read_tester_verdict(filename, branch, reviewed_sha, sha, target)
    changed = _validate_tree_changes(main, sha, target)
    require_countersign_if_needed(filename, branch, reviewed_sha, main, sha, target)
    if subprocess.run(["git", "-C", str(cwd), "merge-base", "--is-ancestor", main, sha]).returncode != 0:
        new = rebase_exact(main, sha, target)
        log(f"  rebase {sha[:9]} lên {target.base_ref} {main[:9]} -> {new[:9]} (đúng từng byte)")
        sha = new
    return sha, changed, test_verdict, main


def ls_remote_head(branch: str, *, cwd: Path | None = None) -> str | None:
    out = git("ls-remote", "origin", f"refs/heads/{branch}", cwd=cwd, check=False)
    if not out:
        return None
    sha = out.split()[0]
    return sha if SHA.match(sha) else None


def push_branch(branch: str, push_sha: str, expected_remote_sha: str | None, *, cwd: Path | None = None) -> None:
    args = ["push", "-q"]
    if expected_remote_sha:
        args.append(f"--force-with-lease=refs/heads/{branch}:{expected_remote_sha}")
    args.extend(["origin", f"{push_sha}:refs/heads/{branch}"])
    done = subprocess.run(["git", *NO_HOOKS, "-C", str(cwd or REPO), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise Refuse(f"git push nhánh {branch} hỏng: {done.stderr.strip()[:160]}")


def find_open_pr(branch: str, *, gh_repo: str | None = None) -> dict | None:
    target = gh_repo or GH_REPO
    done = gh_run(
        "pr", "list", "--repo", target, "--head", branch, "--base", "main", "--state", "open",
        "--json", "number,url,headRefOid",
    )
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list: {done.stderr.strip()[:200]}")
    items = json.loads(done.stdout or "[]")
    return items[0] if items else None


def create_pr(branch: str, title: str, body: str, *, gh_repo: str | None = None) -> dict:
    target = gh_repo or GH_REPO
    done = gh_run(
        "pr", "create", "--repo", target, "--base", "main", "--head", branch,
        "--title", title, "--body", body,
    )
    if done.returncode != 0:
        raise Refuse(f"gh pr create hỏng: {done.stderr.strip()[:200]}")
    pr = find_open_pr(branch) if target == GH_REPO else find_open_pr(branch, gh_repo=target)
    if pr:
        return pr
    url = done.stdout.strip().splitlines()[-1]
    m = re.search(r"/pull/(\d+)$", url)
    if not m:
        raise RuntimeError(f"gh pr create output unexpected: {done.stdout[:200]}")
    return {"number": int(m.group(1)), "url": url}


def get_ci_checks(sha: str, *, gh_repo: str | None = None) -> list[dict]:
    target = gh_repo or GH_REPO
    done = gh_run("api", f"repos/{target}/commits/{sha}/check-runs", "--paginate", timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"gh check-runs: {done.stderr.strip()[:200]}")
    runs: list[dict] = []
    # `--paginate` outputs concatenated JSON objects when multiple pages exist
    dec = json.JSONDecoder()
    idx = 0
    text = done.stdout.strip()
    while idx < len(text):
        obj, end = dec.raw_decode(text, idx)
        runs.extend(obj.get("check_runs") or [])
        idx = end
        while idx < len(text) and text[idx].isspace():
            idx += 1
    return runs


def get_check_annotations(check_id: int, *, gh_repo: str | None = None) -> list[dict]:
    target = gh_repo or GH_REPO
    done = gh_run("api", f"repos/{target}/check-runs/{check_id}/annotations", timeout=20)
    if done.returncode != 0:
        return []
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _detect_quota_block(failed: dict[str, dict], *, gh_repo: str | None = None) -> str | None:
    """Return quota/billing block reason if any failed check-run hit Actions spending limits."""
    for item in list(failed.values())[:2]:
        output = item.get("output")
        if isinstance(output, dict):
            for field in ("summary", "text", "title"):
                val = str(output.get(field) or "").strip()
                if val and QUOTA_ANNOTATION_RE.search(val):
                    return val[:200]
        check_id = item.get("id")
        if check_id is None:
            continue
        anns = (
            get_check_annotations(int(check_id))
            if gh_repo is None
            else get_check_annotations(int(check_id), gh_repo=gh_repo)
        )
        for ann in anns:
            msg = str(ann.get("message") or "").strip()
            if msg and QUOTA_ANNOTATION_RE.search(msg):
                return msg[:200]
    return None


def rerun_failed_workflow(run_id: int, *, gh_repo: str | None = None) -> None:
    target = gh_repo or GH_REPO
    done = gh_run("run", "rerun", str(run_id), "--repo", target, "--failed", timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"gh run rerun {run_id}: {done.stderr.strip()[:200]}")


def get_pr_view(pr_num: int, *, gh_repo: str | None = None) -> dict:
    target = gh_repo or GH_REPO
    done = gh_run(
        "pr", "view", str(pr_num), "--repo", target,
        "--json", "number,url,state,headRefOid,mergeable,baseRefName,mergeCommit",
    )
    if done.returncode != 0:
        raise RuntimeError(f"gh pr view #{pr_num}: {done.stderr.strip()[:200]}")
    return json.loads(done.stdout)


def merge_pr(pr_num: int, head_sha: str, *, gh_repo: str | None = None) -> None:
    target = gh_repo or GH_REPO
    body = f"PR #{pr_num} verified by CI before squash-merge.\n\n{SKIP_MAIN_CI_TRAILER}"
    done = gh_run(
        "pr", "merge", str(pr_num), "--repo", target, "--squash", "--delete-branch",
        "--match-head-commit", head_sha, "--body", body,
    )
    if done.returncode != 0:
        raise Refuse(f"gh pr merge #{pr_num} hỏng: {done.stderr.strip()[:200]}")


def _latest_required_checks(raw_runs: list[dict], required: tuple[str, ...] = REQUIRED_CI_CHECKS) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for item in raw_runs:
        name = item.get("name")
        if name not in required:
            continue
        app = item.get("app")
        if isinstance(app, dict) and app.get("slug") not in (None, "github-actions"):
            continue
        prev = latest.get(name)
        if prev is None or int(item.get("id") or 0) >= int(prev.get("id") or 0):
            latest[name] = item
    return latest


def _extract_run_id(check_item: dict) -> int | None:
    if check_item.get("run_id") is not None:
        return int(check_item["run_id"])
    for key in ("details_url", "html_url"):
        val = str(check_item.get(key) or "")
        if m := RUN_ID_RE.search(val):
            return int(m.group(1))
    return None


def _snapshot_key(check_item: dict) -> str:
    return f"{check_item.get('id', '')}:{check_item.get('completed_at', '')}"


def wait_for_ci(
    branch: str,
    pr_num: int,
    pr_url: str,
    push_sha: str,
    prs: dict,
    ci_timeout: float,
    poll_interval: float,
    *,
    gh_repo: str | None = None,
    required_checks: tuple[str, ...] | None = None,
) -> str | None:
    """Wait until all required GitHub Actions checks pass. Return None on green, else failure reason."""
    required = required_checks if required_checks is not None else REQUIRED_CI_CHECKS
    if not required:
        return None
    is_default = (gh_repo or GH_REPO) == GH_REPO
    deadline = time.monotonic() + ci_timeout
    retried_runs: dict = prs.setdefault(branch, {}).setdefault("retried_runs", {})
    while True:
        raw_checks = get_ci_checks(push_sha) if is_default else get_ci_checks(push_sha, gh_repo=gh_repo)
        latest = _latest_required_checks(raw_checks, required)
        missing = [c for c in required if c not in latest]
        pending: list[str] = []
        failed: dict[str, dict] = {}
        for name in required:
            item = latest.get(name)
            if not item:
                continue
            status = item.get("status")
            conclusion = item.get("conclusion")
            if status != "completed":
                pending.append(name)
            elif conclusion not in ("success", "neutral", "skipped"):
                run_id = _extract_run_id(item)
                entry = retried_runs.get(str(run_id)) if run_id is not None else None
                if (
                    entry
                    and entry.get("snapshots", {}).get(name) == _snapshot_key(item)
                    and (time.time() - float(entry.get("at", 0))) < RERUN_PROPAGATION_GRACE_S
                ):
                    pending.append(name)
                else:
                    failed[name] = item

        if not missing and not pending and not failed:
            return None

        if failed and not pending and not missing:
            quota_msg = _detect_quota_block(failed, gh_repo=None if is_default else gh_repo)
            if quota_msg:
                names = ", ".join(sorted(failed))
                raise QuotaBlocked(f"PR #{pr_num} ({names}): {quota_msg} {pr_url}")
            by_run: dict[int | None, dict[str, dict]] = {}
            for name, item in failed.items():
                by_run.setdefault(_extract_run_id(item), {})[name] = item
            retried_any = False
            permanent_failed: list[str] = []
            for run_id, items in by_run.items():
                if run_id is not None and str(run_id) not in retried_runs:
                    try:
                        if is_default:
                            rerun_failed_workflow(run_id)
                        else:
                            rerun_failed_workflow(run_id, gh_repo=gh_repo)
                        retried_runs[str(run_id)] = {
                            "at": time.time(),
                            "snapshots": {n: _snapshot_key(it) for n, it in items.items()},
                        }
                        _write_json(prs_file(), prs)
                        log(f"{branch}: PR #{pr_num} CI lỗi lần 1 ({', '.join(sorted(items))}) — tự rerun run {run_id} để loại flake")
                        retried_any = True
                    except Exception as exc:  # noqa: BLE001
                        log(f"{branch}: PR #{pr_num} rerun run {run_id} hỏng: {exc}")
                        permanent_failed.extend(sorted(items))
                else:
                    permanent_failed.extend(sorted(items))
            if permanent_failed or not retried_any:
                names = ", ".join(permanent_failed or sorted(failed))
                return f"PR #{pr_num} ({names}) {pr_url}"

        if time.monotonic() >= deadline:
            waiting = ", ".join(missing + pending) or "chờ CI"
            raise Busy(f"PR #{pr_num} CI đang chạy ({waiting}) — gọi lại vdt-gate.sh sau")
        if poll_interval > 0:
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))


def settle_file(path: Path, verdict: dict, outcome: str, note: str, extra: dict | None = None) -> None:
    done = STATE / "done"
    done.mkdir(parents=True, exist_ok=True)
    record = dict(verdict)
    if extra:
        record.update(extra)
    record["gate"] = {"outcome": outcome, "note": note, "at": f"{datetime.now():%Y-%m-%d %H:%M}"}
    (done / f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}.{outcome}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=1)
    )
    path.unlink(missing_ok=True)


def _cleanup_sidecars(filename: str) -> None:
    (TEST_VERDICTS / filename).unlink(missing_ok=True)
    (COUNTERSIGNS / filename).unlink(missing_ok=True)


def watch_file() -> Path:
    return STATE / "watch.json"


def prs_file() -> Path:
    return STATE / "prs.json"


def _json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(path)


def _pr_title_and_body(
    branch: str,
    push_sha: str,
    verdict: dict,
    test_verdict: str,
    changed: list[str],
    repo: R.RepoConfig | None = None,
) -> tuple[str, str]:
    cwd = _repo_cwd(repo)
    subject = git("log", "-1", "--format=%s", push_sha, cwd=cwd, check=False) or f"feat: {branch}"
    task_id = str(verdict.get("task") or "")
    if UUID_RE.match(task_id):
        task_line = f"https://www.vyductan.dev/projects/vyductan?task={task_id}"
    elif task_id:
        task_line = f"Retro auto-fix (`{task_id}`)"
    else:
        task_line = branch
    files_md = "\n".join(f"- `{p}`" for p in changed[:20])
    if len(changed) > 20:
        files_md += f"\n- ... (+{len(changed) - 20} files)"
    repo_line = f"Repo: `{repo.slug}`\n" if repo is not None and repo.slug != R.DEFAULT_REPO else ""
    body = (
        f"Task: {task_line}\n"
        f"{repo_line}"
        f"Branch: `{branch}` (`{push_sha}`)\n"
        f"Review: `pass` (`{verdict.get('sha', '')[:9]}`) · Tester pre-merge: `{test_verdict}`\n\n"
        f"### Changed files ({len(changed)})\n{files_md}\n"
    )
    return subject[:120], body


def cleanup_deployed_worktree(branch: str, repo: R.RepoConfig | None = None) -> None:
    """Archive `.audit/agent__<id8>.tsv` and remove per-task worktree + local branch after merge."""
    cwd = _repo_cwd(repo)
    id8 = branch.split("/", 1)[1]
    wt = WT_ROOT / f"wt-{id8}"
    if wt.is_dir() and not wt.is_symlink():
        audit_src = wt / ".audit" / f"agent__{id8}.tsv"
        if audit_src.is_file() and not audit_src.is_symlink():
            audit_dir = STATE / "audit"
            audit_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(audit_src, audit_dir / audit_src.name)
        git("worktree", "remove", "--force", str(wt), cwd=cwd, check=False)
    git("branch", "-D", branch, cwd=cwd, check=False)


def _format_cmd_failure(cmd: list[str], done: subprocess.CompletedProcess) -> str:
    lines = ((done.stderr or "") + "\n" + (done.stdout or "")).strip().splitlines()
    tail = " | ".join(line.strip() for line in lines[-6:] if line.strip())
    summary = f"{' '.join(cmd)} exit {done.returncode}"
    return f"{summary}: {tail[:240]}" if tail else summary


def run_local_checks(repo: R.RepoConfig, push_sha: str) -> str | None:
    """Run repo.check_steps in a clean detached worktree at push_sha. Return None on pass else error."""
    tmp = Path(tempfile.mkdtemp(prefix="vdt-local-check-")).resolve()
    work = tmp / "wt"
    store_dir = PNPM_STORE / "store"
    for folder in (store_dir, PNPM_STORE / "cache", PNPM_STORE / "state", PNPM_STORE / "data"):
        folder.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "CI": "1",
        "PATH": f"{GATE_PATH}:{os.environ.get('PATH', '')}".strip(":"),
        "pnpm_config_store_dir": str(store_dir),
        "XDG_CACHE_HOME": str(PNPM_STORE / "cache"),
        "XDG_STATE_HOME": str(PNPM_STORE / "state"),
        "XDG_DATA_HOME": str(PNPM_STORE / "data"),
    }
    if repo.has_cargo:
        cargo_target = STATE / "cargo-target" / repo.slug
        cargo_target.mkdir(parents=True, exist_ok=True)
        env["CARGO_TARGET_DIR"] = str(cargo_target)
    try:
        git("worktree", "add", "-q", "--detach", str(work), push_sha, cwd=repo.path)
        for sib in repo.sibling_links:
            sib_src = repo.path.parent / sib
            if not sib_src.is_dir():
                return f"missing sibling repo {sib_src}"
            (tmp / sib).symlink_to(sib_src)

        if repo.pnpm_dir:
            pnpm_cwd = work if repo.pnpm_dir == "." else (work / repo.pnpm_dir)
            install_cmd = ["pnpm", "install", "--frozen-lockfile", "--prefer-offline", "--store-dir", str(store_dir)]
            done = subprocess.run(
                install_cmd,
                cwd=str(pnpm_cwd),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if done.returncode != 0:
                return _format_cmd_failure(install_cmd, done)

        for step in repo.check_steps:
            cmd = list(step)
            if cmd[0].startswith("./"):
                cmd[0] = str((work / cmd[0]).resolve())
            done = subprocess.run(
                cmd,
                cwd=str(work),
                env=env,
                capture_output=True,
                text=True,
                timeout=LOCAL_CHECK_TIMEOUT_S,
            )
            if done.returncode != 0:
                return _format_cmd_failure(list(step), done)
    except subprocess.TimeoutExpired as exc:
        return f"check timed out: {exc.cmd}"
    finally:
        git("worktree", "remove", "--force", str(work), cwd=repo.path, check=False)
        shutil.rmtree(tmp, ignore_errors=True)
    return None


def parse_migration_list(output: str) -> tuple[list[str], list[str]]:
    """Return (local_only_versions, remote_versions) from `supabase migration list --linked`.

    Supports both JSON output (Supabase CLI non-TTY) and legacy pipe-delimited table output.
    Raises ValueError if the output cannot be parsed into at least one migration row.
    """
    local_only: list[str] = []
    remote_versions: list[str] = []
    parsed_rows = 0

    for line in output.splitlines():
        s = line.strip()
        if s.startswith("{") and '"migrations"' in s:
            try:
                payload = json.loads(s)
            except ValueError:
                continue
            rows = payload.get("migrations")
            if isinstance(rows, list):
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    loc = str(row.get("local") or "").strip()
                    rem = str(row.get("remote") or "").strip()
                    if loc or rem:
                        parsed_rows += 1
                    if loc and not rem:
                        local_only.append(loc)
                    if rem:
                        remote_versions.append(rem)
                return local_only, remote_versions

    for line in output.splitlines():
        m = MIGRATION_ROW_RE.match(line)
        if not m:
            continue
        loc, rem = m.group(1) or "", m.group(2) or ""
        if loc or rem:
            parsed_rows += 1
        if loc and not rem:
            local_only.append(loc)
        if rem:
            remote_versions.append(rem)

    if parsed_rows == 0:
        raise ValueError("could not parse any migration rows from supabase migration list output")
    return local_only, remote_versions


def run_supabase_cmd(args: list[str], cwd: Path, timeout: int = LOCAL_MIGRATE_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, CI="1", PATH=GATE_PATH)
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _changed_migration_statuses(branch_sha: str, main_sha: str, cwd: Path) -> list[tuple[str, str]]:
    out = git(*NO_HOOKS, "diff", "--name-status", f"{main_sha}..{branch_sha}", cwd=cwd)
    rows: list[tuple[str, str]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            rows.append((parts[0].strip(), parts[-1].strip()))
    return rows


def _process_supabase_migrate(
    path: Path,
    verdict: dict,
    branch: str,
    push_sha: str,
    main_sha: str,
    changed: list[str],
    test_verdict: str,
    repo: R.RepoConfig,
    check_only: bool,
) -> None:
    if check_only:
        log(
            f"{branch} ({repo.slug}): sẽ kiểm check-migrations + migration list + db push --dry-run/--yes "
            f"+ local-merge {push_sha[:9]} -> {repo.default_branch} ({len(changed)} file, test={test_verdict})"
        )
        return

    cur_br = git("branch", "--show-current", cwd=repo.path)
    if cur_br != repo.default_branch:
        raise Busy(f"{repo.slug} đang ở nhánh '{cur_br}', không phải '{repo.default_branch}'")
    if git("status", "--porcelain", cwd=repo.path):
        raise Busy(f"{repo.slug} working tree đang bẩn — chờ sạch rồi gọi lại vdt-gate.sh")

    statuses = _changed_migration_statuses(push_sha, main_sha, cwd=repo.path)
    our_versions: list[str] = []
    for status, rel in statuses:
        if status != "A":
            raise Refuse(f"{repo.slug}: chỉ cho phép thêm file migration mới (A), không sửa/xoá ({status} {rel})")
        m = MIGRATION_FILE_RE.match(rel)
        if not m:
            raise Refuse(f"{repo.slug}: tên file migration không hợp lệ: {rel}")
        our_versions.append(m.group(1))
    if not our_versions:
        raise Refuse(f"{repo.slug}: không có file migration mới nào")
    if len(our_versions) != len(set(our_versions)):
        raise Refuse(f"{repo.slug}: trùng timestamp trong chính nhánh ({', '.join(our_versions)})")

    log(f"{branch} ({repo.slug}): đang chạy check cục bộ @ {push_sha[:9]} ({len(changed)} file, test={test_verdict})")
    check_err = run_local_checks(repo, push_sha)
    if check_err:
        log(f"{branch} ({repo.slug}): CI THẤT BẠI: {check_err}")
        settle_file(
            path,
            verdict,
            "ci_failed",
            check_err,
            extra={"repo": repo.slug, "sha_checked": push_sha, "test_verdict": test_verdict},
        )
        ping(f"{repo.slug} gate: check lỗi", f"{branch}: {check_err}")
        return

    # 1. Inspect live migration list BEFORE merging so foreign pending migrations never get pushed.
    list_res = run_supabase_cmd(["pnpm", "supabase:migration:list"], cwd=repo.path)
    if list_res.returncode != 0:
        raise Busy(f"supabase:migration:list lỗi: {_format_cmd_failure(['pnpm', 'supabase:migration:list'], list_res)}")
    try:
        local_only, remote_versions = parse_migration_list(f"{list_res.stdout}\n{list_res.stderr}")
    except ValueError as exc:
        raise Busy(f"không đọc được output supabase:migration:list: {exc}") from None
    if local_only:
        raise Busy(f"{repo.slug} đang có migration local chưa áp dụng ({', '.join(local_only)}) — tránh push nhầm")
    remote_set = set(remote_versions)
    collisions = sorted(v for v in our_versions if v in remote_set)
    if collisions:
        raise Refuse(f"{repo.slug}: timestamp trùng với prod ({', '.join(collisions)}) — hãy đổi timestamp mới hơn")
    if remote_versions:
        newest_remote = max(remote_versions)
        older = sorted(v for v in our_versions if v <= newest_remote)
        if older:
            raise Refuse(
                f"{repo.slug}: migration {', '.join(older)} cũ hơn bản mới nhất trên prod ({newest_remote}) — hãy đổi timestamp mới hơn"
            )

    if git("branch", "--show-current", cwd=repo.path) != repo.default_branch:
        raise Busy(f"{repo.slug} đã đổi nhánh trong lúc kiểm — gọi lại vdt-gate.sh")
    if git("status", "--porcelain", cwd=repo.path):
        raise Busy(f"{repo.slug} working tree vừa bẩn trong lúc kiểm — gọi lại vdt-gate.sh")
    if git("rev-parse", f"refs/heads/{repo.default_branch}", cwd=repo.path) != main_sha:
        raise Busy(f"{repo.slug} {repo.default_branch} vừa thay đổi trong lúc kiểm — gọi lại vdt-gate.sh")

    git("merge", "--ff-only", push_sha, cwd=repo.path)
    merged_sha = git("rev-parse", "HEAD", cwd=repo.path)
    if merged_sha != push_sha:
        raise Refuse(f"xác nhận local merge {repo.slug} thất bại (HEAD={merged_sha[:9]} != {push_sha[:9]})")

    # 2. Dry-run first (safe rollback to main_sha if dry-run fails).
    dry_cmd = ["pnpm", "supabase:db:push", "--dry-run"]
    dry_res = run_supabase_cmd(dry_cmd, cwd=repo.path)
    if dry_res.returncode != 0:
        git("reset", "--keep", main_sha, cwd=repo.path, check=False)
        err = _format_cmd_failure(dry_cmd, dry_res)
        log(f"{branch} ({repo.slug}): CI THẤT BẠI (dry-run): {err}")
        settle_file(
            path,
            verdict,
            "ci_failed",
            f"dry-run failed: {err}",
            extra={"repo": repo.slug, "sha_checked": push_sha, "test_verdict": test_verdict},
        )
        ping(f"{repo.slug} gate: dry-run lỗi", f"{branch}: {err}")
        return

    # 3. Apply migration to prod.
    push_cmd = ["pnpm", "supabase:db:push", "--yes"]
    push_res = run_supabase_cmd(push_cmd, cwd=repo.path)
    if push_res.returncode != 0:
        err = _format_cmd_failure(push_cmd, push_res)
        log(f"{branch} ({repo.slug}): DEPLOY LỖI (db push): {err}")
        settle_file(
            path,
            verdict,
            "deploy_failed",
            err,
            extra={"repo": repo.slug, "merge_sha": merged_sha, "test_verdict": test_verdict},
        )
        ping(f"{repo.slug} gate: migration LỖI", f"{branch}: {err}")
        return

    # 4. Best-effort E2E schema refresh in vyductan.dev.
    refresh_note = ""
    vdt_app = repo.path.parent / "apps" / "vyductan.dev"
    if vdt_app.is_dir():
        try:
            ref_res = run_supabase_cmd(["pnpm", "-F", "e2e", "db:refresh-schema"], cwd=vdt_app, timeout=E2E_REFRESH_TIMEOUT_S)
            if ref_res.returncode == 0:
                log(f"{branch} ({repo.slug}): đã làm mới schema E2E")
            else:
                refresh_note = f"Cảnh báo: db:refresh-schema lỗi ({_format_cmd_failure(['pnpm', '-F', 'e2e', 'db:refresh-schema'], ref_res)}) — chạy lại tay nếu cần."
        except Exception as exc:  # noqa: BLE001 - prod migration already succeeded
            refresh_note = f"Cảnh báo: db:refresh-schema lỗi ({type(exc).__name__}: {exc}) — chạy lại tay nếu cần."

    settle_file(
        path,
        verdict,
        "deployed",
        f"prod migrated ({', '.join(our_versions)}) & merged -> {repo.default_branch} = {merged_sha}",
        extra={"repo": repo.slug, "merge_sha": merged_sha, "migrations": our_versions, "test_verdict": test_verdict},
    )
    _cleanup_sidecars(path.name)
    cleanup_deployed_worktree(branch, repo=repo)
    log(f"{branch} ({repo.slug}): LOCAL MERGED ({merged_sha[:9]}, {len(changed)} file, test={test_verdict})")
    if repo.post_merge_note:
        log(f"{branch} ({repo.slug}): NHẮC NGƯỜI DÙNG: {repo.post_merge_note}")
    if refresh_note:
        log(f"{branch} ({repo.slug}): NHẮC NGƯỜI DÙNG: {refresh_note}")
    ping(f"{repo.slug}: migration đã lên prod", f"{branch} ({', '.join(our_versions)}) merged -> {repo.default_branch}")


def _process_local_merge(
    path: Path,
    verdict: dict,
    branch: str,
    push_sha: str,
    main_sha: str,
    changed: list[str],
    test_verdict: str,
    repo: R.RepoConfig,
    check_only: bool,
) -> None:
    if check_only:
        log(
            f"{branch} ({repo.slug}): sẽ chạy check + local-merge {push_sha[:9]} "
            f"-> {repo.default_branch} ({len(changed)} file, test={test_verdict})"
        )
        return

    cur_br = git("branch", "--show-current", cwd=repo.path)
    if cur_br != repo.default_branch:
        raise Busy(f"{repo.slug} đang ở nhánh '{cur_br}', không phải '{repo.default_branch}'")
    if git("status", "--porcelain", cwd=repo.path):
        raise Busy(f"{repo.slug} working tree đang bẩn — chờ sạch rồi gọi lại vdt-gate.sh")

    log(f"{branch} ({repo.slug}): đang chạy check cục bộ @ {push_sha[:9]} ({len(changed)} file, test={test_verdict})")
    check_err = run_local_checks(repo, push_sha)
    if check_err:
        log(f"{branch} ({repo.slug}): CI THẤT BẠI: {check_err}")
        settle_file(
            path,
            verdict,
            "ci_failed",
            check_err,
            extra={"repo": repo.slug, "sha_checked": push_sha, "test_verdict": test_verdict},
        )
        ping(f"{repo.slug} gate: check lỗi", f"{branch}: {check_err}")
        return

    if git("branch", "--show-current", cwd=repo.path) != repo.default_branch:
        raise Busy(f"{repo.slug} đã đổi nhánh trong lúc chạy check — gọi lại vdt-gate.sh")
    if git("status", "--porcelain", cwd=repo.path):
        raise Busy(f"{repo.slug} working tree vừa bẩn trong lúc chạy check — gọi lại vdt-gate.sh")
    if git("rev-parse", f"refs/heads/{repo.default_branch}", cwd=repo.path) != main_sha:
        raise Busy(f"{repo.slug} {repo.default_branch} vừa thay đổi trong lúc chạy check — gọi lại vdt-gate.sh")

    git("merge", "--ff-only", push_sha, cwd=repo.path)
    merged_sha = git("rev-parse", "HEAD", cwd=repo.path)
    if merged_sha != push_sha:
        raise Refuse(f"xác nhận local merge {repo.slug} thất bại (HEAD={merged_sha[:9]} != {push_sha[:9]})")

    settle_file(
        path,
        verdict,
        "deployed",
        f"local merge -> {repo.default_branch} = {merged_sha}",
        extra={"repo": repo.slug, "merge_sha": merged_sha, "test_verdict": test_verdict},
    )
    _cleanup_sidecars(path.name)
    cleanup_deployed_worktree(branch, repo=repo)
    log(f"{branch} ({repo.slug}): LOCAL MERGED ({merged_sha[:9]}, {len(changed)} file, test={test_verdict})")
    if repo.post_merge_note:
        log(f"{branch} ({repo.slug}): NHẮC NGƯỜI DÙNG: {repo.post_merge_note}")
    ping(f"{repo.slug}: local merged", f"{branch} ({merged_sha[:9]}) đã merge vào {repo.default_branch}")


def _watch_one_deploy(sha: str, branch: str, pr_num: int, pr_url: str, test_verdict: str, deploy_timeout: float, poll_interval: float) -> None:
    watch = _json(watch_file(), {})
    watch[sha] = {"branch": branch, "pr": pr_num, "pr_url": pr_url, "at": time.time()}
    _write_json(watch_file(), watch)
    deadline = time.monotonic() + deploy_timeout
    while True:
        state = deploy_state(sha)
        if state == "success":
            log(f"{branch}: DEPLOY READY: PR #{pr_num} ({sha[:9]}) test={test_verdict} {pr_url}")
            ping("vyductan: deploy READY", f"PR #{pr_num} {branch} ({sha[:9]}) đã lên production")
            watch.pop(sha, None)
            _write_json(watch_file(), watch)
            return
        if state in ("failure", "error"):
            log(f"{branch}: DEPLOY LỖI: PR #{pr_num} ({sha[:9]}): Vercel build hỏng {pr_url}")
            ping("vyductan: deploy LỖI", f"PR #{pr_num} {branch} ({sha[:9]}): build/deploy hỏng, production giữ bản cũ")
            watch.pop(sha, None)
            _write_json(watch_file(), watch)
            return
        if time.monotonic() >= deadline:
            log(f"{branch}: ĐÃ MERGE (Vercel đang deploy): PR #{pr_num} ({sha[:9]}) test={test_verdict} {pr_url}")
            ping("vyductan gate: đã merge PR", f"PR #{pr_num} {branch} ({sha[:9]}) — Vercel đang deploy")
            return
        if poll_interval > 0:
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))


def process(
    path: Path,
    check_only: bool,
    ci_timeout: float | None = None,
    deploy_timeout: float | None = None,
    poll_interval: float | None = None,
    *,
    fetched_repos: set[str] | None = None,
) -> None:
    if ci_timeout is None:
        ci_timeout = CI_WAIT_LIMIT_S
    if deploy_timeout is None:
        deploy_timeout = DEPLOY_WAIT_LIMIT_S
    if poll_interval is None:
        poll_interval = CI_POLL_INTERVAL_S
    try:
        verdict = json.loads(path.read_text())
    except (OSError, ValueError):
        if not check_only:
            settle_file(path, {"file": path.name}, "invalid", "không đọc được JSON")
        return
    if verdict.get("verdict") != "pass":
        return  # fail: CoS sends it back to Dev
    branch = str(verdict.get("branch", "?"))
    prs = _json(prs_file(), {})
    try:
        repo = resolve_repo(verdict, branch, check_wt=True)
        if repo.ship_mode.startswith("github-pr") and repo.has_remote and not check_only and (fetched_repos is None or repo.slug not in fetched_repos):
            try:
                git("fetch", "-q", "origin", repo.default_branch, cwd=repo.path)
            except RuntimeError as exc:
                raise Busy(f"git fetch {repo.slug} lỗi tạm thời: {exc}") from None
            if fetched_repos is not None:
                fetched_repos.add(repo.slug)

        push_sha, changed, test_verdict, main_sha = checks(verdict, path.name, repo)

        if repo.ship_mode == "supabase-migrate":
            _process_supabase_migrate(
                path,
                verdict,
                branch,
                push_sha,
                main_sha,
                changed,
                test_verdict,
                repo,
                check_only,
            )
            return

        if repo.ship_mode == "local-merge":
            _process_local_merge(
                path,
                verdict,
                branch,
                push_sha,
                main_sha,
                changed,
                test_verdict,
                repo,
                check_only,
            )
            return

        if check_only:
            label = "" if repo.slug == R.DEFAULT_REPO else f" ({repo.slug})"
            log(f"{branch}{label}: sẽ đẩy {push_sha[:9]} -> mở PR + chờ CI + squash-merge ({len(changed)} file, test={test_verdict})")
            return

        is_default_gh = (repo.gh_repo or GH_REPO) == GH_REPO
        saved = prs.get(branch) or {}
        remote_sha = ls_remote_head(branch, cwd=repo.path)
        if remote_sha is not None and remote_sha != push_sha:
            if saved.get("sha") != remote_sha:
                raise Refuse(f"nhánh remote origin/{branch} đang ở {remote_sha[:9]}, không phải SHA gate đã đẩy")
            push_branch(branch, push_sha, expected_remote_sha=remote_sha, cwd=repo.path)
        elif remote_sha != push_sha:
            push_branch(branch, push_sha, expected_remote_sha=None, cwd=repo.path)

        pr = find_open_pr(branch) if is_default_gh else find_open_pr(branch, gh_repo=repo.gh_repo)
        if pr is None:
            title, body = _pr_title_and_body(branch, push_sha, verdict, test_verdict, changed, repo)
            pr = create_pr(branch, title, body) if is_default_gh else create_pr(branch, title, body, gh_repo=repo.gh_repo)
        pr_num = int(pr["number"])
        pr_url = str(pr["url"])
        if saved.get("sha") != push_sha:
            prs[branch] = {
                "pr": pr_num,
                "url": pr_url,
                "sha": push_sha,
                "task": verdict.get("task"),
                "repo": repo.slug,
                "retried_runs": {},
            }
        else:
            prs[branch]["pr"] = pr_num
            prs[branch]["url"] = pr_url
        _write_json(prs_file(), prs)
        repo_tag = "" if repo.slug == R.DEFAULT_REPO else f" ({repo.slug})"
        log(f"{branch}{repo_tag}: PR #{pr_num} ({push_sha[:9]}, {len(changed)} file, test={test_verdict}) — chờ CI {pr_url}")

        try:
            if is_default_gh:
                ci_fail = wait_for_ci(
                    branch,
                    pr_num,
                    pr_url,
                    push_sha,
                    prs,
                    ci_timeout,
                    poll_interval,
                    required_checks=repo.required_ci_checks,
                )
            else:
                ci_fail = wait_for_ci(
                    branch,
                    pr_num,
                    pr_url,
                    push_sha,
                    prs,
                    ci_timeout,
                    poll_interval,
                    gh_repo=repo.gh_repo,
                    required_checks=repo.required_ci_checks,
                )
        except QuotaBlocked as why:
            log(f"{branch}{repo_tag}: CI BỊ CHẶN QUOTA: {why}")
            settle_file(
                path,
                verdict,
                "ci_quota",
                str(why),
                extra={"pr": pr_num, "pr_url": pr_url, "sha_pushed": push_sha, "test_verdict": test_verdict, "repo": repo.slug},
            )
            prs.pop(branch, None)
            _write_json(prs_file(), prs)
            ping(f"{repo.slug} gate: hết quota GitHub Actions", f"{branch}: {why}")
            return
        if ci_fail:
            log(f"{branch}{repo_tag}: CI THẤT BẠI: {ci_fail}")
            settle_file(
                path,
                verdict,
                "ci_failed",
                ci_fail,
                extra={"pr": pr_num, "pr_url": pr_url, "sha_pushed": push_sha, "test_verdict": test_verdict, "repo": repo.slug},
            )
            prs.pop(branch, None)
            _write_json(prs_file(), prs)
            ping(f"{repo.slug} gate: CI lỗi", f"{branch}: {ci_fail}")
            return

        view = get_pr_view(pr_num) if is_default_gh else get_pr_view(pr_num, gh_repo=repo.gh_repo)
        if view.get("state") != "OPEN" or view.get("headRefOid") != push_sha:
            raise Refuse(f"PR #{pr_num} thay đổi (state={view.get('state')}, head={str(view.get('headRefOid', ''))[:9]})")
        if view.get("mergeable") == "CONFLICTING":
            raise Refuse(f"PR #{pr_num} bị conflict với main — cần Dev rebase và Review lại")

        if is_default_gh:
            merge_pr(pr_num, push_sha)
            merged = get_pr_view(pr_num)
        else:
            merge_pr(pr_num, push_sha, gh_repo=repo.gh_repo)
            merged = get_pr_view(pr_num, gh_repo=repo.gh_repo)
        merge_sha = str((merged.get("mergeCommit") or {}).get("oid", ""))
        if merged.get("state") != "MERGED" or merged.get("baseRefName") != "main" or not SHA.match(merge_sha):
            raise Refuse(f"xác nhận merge PR #{pr_num} thất bại (state={merged.get('state')}, base={merged.get('baseRefName')})")

        settle_file(
            path,
            verdict,
            "deployed",
            f"PR #{pr_num} merged -> main = {merge_sha}",
            extra={"pr": pr_num, "pr_url": pr_url, "merge_sha": merge_sha, "test_verdict": test_verdict, "repo": repo.slug},
        )
        _cleanup_sidecars(path.name)
        cleanup_deployed_worktree(branch, repo=repo)
        prs.pop(branch, None)
        _write_json(prs_file(), prs)
    except Busy as why:
        log(f"{branch}: chờ ({why})")
        return
    except Exception as e:  # noqa: BLE001 - one bad verdict must not stop the pass
        why = e if isinstance(e, Refuse) else Refuse(f"lỗi khi xét: {type(e).__name__}: {str(e)[:160]}")
        log(f"{branch}: TỪ CHỐI: {why}")
        if not check_only:
            settle_file(path, verdict, "refused", str(why))
            _cleanup_sidecars(path.name)
            prs.pop(branch, None)
            _write_json(prs_file(), prs)
            ping("vyductan gate: không đẩy", f"{branch}: {why}")
        return

    if repo.ship_mode == "github-pr-vercel":
        _watch_one_deploy(merge_sha, branch, pr_num, pr_url, test_verdict, deploy_timeout, poll_interval)
    else:
        log(f"{branch} ({repo.slug}): MERGED: PR #{pr_num} ({merge_sha[:9]}) test={test_verdict} {pr_url}")
        if repo.post_merge_note:
            log(f"{branch} ({repo.slug}): NHẮC NGƯỜI DÙNG: {repo.post_merge_note}")
        ping(f"{repo.slug}: PR merged", f"PR #{pr_num} {branch} ({merge_sha[:9]}) đã merge")


def watch_deploys() -> None:
    watch = _json(watch_file(), {})
    for sha, info in list(watch.items()):
        state = deploy_state(sha)
        branch = info.get("branch", "?")
        pr_label = f"PR #{info['pr']} " if info.get("pr") else ""
        if state == "success":
            ping("vyductan: deploy READY", f"{pr_label}{branch} ({sha[:9]}) đã lên production")
            log(f"{branch}: DEPLOY READY: {pr_label}({sha[:9]})")
        elif state in ("failure", "error"):
            ping("vyductan: deploy LỖI", f"{pr_label}{branch} ({sha[:9]}): build/deploy hỏng, production giữ bản cũ — xem Vercel")
            log(f"{branch}: DEPLOY LỖI: {pr_label}({sha[:9]})")
        elif time.time() - info.get("at", 0) > WATCH_LIMIT_S:
            ping("vyductan: deploy chưa xong", f"{pr_label}{branch} ({sha[:9]}) quá 45 phút chưa có trạng thái — xem Vercel")
            log(f"{branch}: DEPLOY TIMEOUT: {pr_label}({sha[:9]})")
        else:
            continue
        del watch[sha]
    if watch_file().exists() or watch:
        _write_json(watch_file(), watch)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="vyductan multi-repo merge-and-deploy gate")
    p.add_argument("--check", action="store_true", help="say what would be run, push nothing")
    p.add_argument("--validate-e2e", nargs=2, metavar=("BRANCH", "SHA"), help="validate branch/sha for e2e-stack")
    args = p.parse_args(argv)
    if args.validate_e2e:
        try:
            changed = validate_branch_for_e2e(args.validate_e2e[0], args.validate_e2e[1])
            print(f"e2e validate ok: {args.validate_e2e[0]} @ {args.validate_e2e[1][:9]} ({len(changed)} file)")
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"e2e validate refused: {exc}", file=sys.stderr)
            return 2
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "gate.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("gate đang chạy ở lượt khác — chờ")
            return 0
        fetched_repos: set[str] = set()
        for path in sorted(VERDICTS.glob("*.json")) if VERDICTS.is_dir() else []:
            process(path, args.check, fetched_repos=fetched_repos)
        if not args.check:
            watch_deploys()
    return 0


if __name__ == "__main__":
    sys.exit(main())
