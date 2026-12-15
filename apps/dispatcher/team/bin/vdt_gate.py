#!/usr/bin/env python3
"""Merge-and-deploy gate for vyductan.dev (CoS runs via team/bin/vdt-gate.sh).

    python3 team/bin/vdt_gate.py                         # one pass: PR -> CI -> merge -> deploy
    python3 team/bin/vdt_gate.py --check                 # say what would run, touch nothing
    python3 team/bin/vdt_gate.py --validate-e2e <br> <sha>  # pre-merge e2e-stack allowlist check

Inputs:
- `~/.vyductan-team/verdicts/<branch>.json` written ONLY by `review-verdict.sh` (`verdict == "pass"`).
- `~/.vyductan-team/verdicts/test/<branch>.json` written ONLY by `tester-verdict.sh` (`pass` or `cannot`).
- `~/.vyductan-team/countersign/<branch>.json` written ONLY by `vdt-countersign.sh` when existing
  test files (`apps/web/tests/**` or `*.test.*`/`*.spec.*`) are modified or deleted.

Pipeline for a passed branch:
1. Verify `agent/<8 hex>`, exact SHA (or byte-exact Dev rebase), allowlist (`ALLOWED_PREFIX` minus
   `FORBIDDEN_IN_ALLOWED`), regular files only, Tester verdict (`pass` or `cannot`), and CoS
   countersign when modifying/deleting existing tests.
2. Replay commits cleanly onto `origin/main` in a temp worktree if `main` moved in OTHER files.
3. Push `refs/heads/<branch>` to `origin` (non-force, or `--force-with-lease` if rebased over a SHA
   this gate itself previously pushed), create or reuse GitHub PR against `main`.
4. Wait for all 5 required GitHub Actions jobs (`lint`, `format`, `typecheck`, `test-web`, `test-ui`);
   auto-rerun failed workflow run ONCE to clear transient flakes; on repeat failure, settle `ci_failed`.
5. Confirm PR OPEN + mergeable + exact head SHA, squash-merge with `--match-head-commit`, read back
   `state == "MERGED"` + `mergeCommit.oid`, and watch Vercel production deploy `READY`/`failure`.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path.home()
REPO = HOME / "Developer" / "vyductan" / "apps" / "vyductan.dev"
WT_ROOT = HOME / "Developer" / "vyductan-wt"
VERDICTS = HOME / ".vyductan-team" / "verdicts"
TEST_VERDICTS = VERDICTS / "test"
COUNTERSIGNS = HOME / ".vyductan-team" / "countersign"
STATE = HOME / ".vyductan-team" / "gate"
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
WATCH_LIMIT_S = 45 * 60
CI_WAIT_LIMIT_S = 20 * 60
DEPLOY_WAIT_LIMIT_S = 10 * 60
CI_POLL_INTERVAL_S = 20.0
RERUN_PROPAGATION_GRACE_S = 45.0

REQUIRED_CI_CHECKS = ("lint", "format", "typecheck", "test-web", "test-ui")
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


def forbidden(path: str) -> bool:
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


def deploy_state(sha: str) -> str:
    """Combined GitHub commit status (Vercel posts it): success, failure, error or pending."""
    done = gh_run("api", f"repos/{GH_REPO}/commits/{sha}/status", "--jq", ".state", timeout=30)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else "pending"


def change(base: str, tip: str) -> dict[str, str | None]:
    """What base..tip leaves behind, exactly: {path: "<mode> <blob>"} (None = deleted)."""
    paths = [p for p in git("diff", "--name-only", "-z", "--no-renames", base, tip).split("\0") if p]
    out: dict[str, str | None] = dict.fromkeys(paths)
    if paths:
        for row in git("ls-tree", "-z", tip, "--", *paths).split("\0"):
            if row:
                meta, path = row.split("\t", 1)
                mode, _kind, blob = meta.split()
                out[path] = f"{mode} {blob}"
    return out


def _test_diff_requires_countersign(base: str, tip: str, path: str) -> bool:
    """Return True when a modified existing test deletes lines or adds test-loosening constructs."""
    raw = subprocess.run(
        ["git", *NO_HOOKS, "-C", str(REPO), "diff", "--unified=0", "--no-renames", base, tip, "--", path],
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


def modified_existing_tests(base: str, tip: str) -> list[str]:
    """Existing test files deleted, losing lines, or adding test-loosening constructs."""
    raw = subprocess.run(
        ["git", *NO_HOOKS, "-C", str(REPO), "diff", "--name-status", "-z", "--no-renames", base, tip],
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
        if status.startswith("A") or not TEST_FILE_RE.search(path):
            continue
        if status.startswith("D") or not status.startswith("M") or _test_diff_requires_countersign(base, tip, path):
            out.append(path)
    return out


def same_change(main: str, a: str, b: str) -> bool:
    """b is a rebase of reviewed a onto main that leaves the same bytes and keeps main's work."""
    base_a = git("merge-base", main, a)
    approved = change(base_a, a)
    if set(approved) & set(change(base_a, main)):
        return False
    return approved == change(git("merge-base", main, b), b)


def rebase_exact(main: str, sha: str) -> str:
    """The reviewed commits replayed on main in a temp worktree, byte for byte, or Refuse."""
    base = git("merge-base", main, sha)
    approved = change(base, sha)
    if touched := sorted(set(approved) & set(change(base, main))):
        raise Refuse(f"main cũng sửa {', '.join(touched[:3])} — cần Dev rebase và Review lại")
    tmp = Path(tempfile.mkdtemp(prefix="vdt-gate-")).resolve()
    work = tmp / "wt"
    try:
        git("worktree", "add", "-q", "--detach", str(work), sha)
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
        git("worktree", "remove", "--force", str(work), check=False)
        shutil.rmtree(tmp, ignore_errors=True)
    if change(main, new) != approved:
        raise Refuse("rebase không ra đúng các file đã duyệt — cần Review lại")
    return new


def _validate_tree_changes(main: str, sha: str) -> list[str]:
    changed_map = change(git("merge-base", main, sha), sha)
    changed = list(changed_map)
    if not changed:
        raise Refuse("nhánh không đổi file nào")
    if bad := [p for p in changed if forbidden(p)]:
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
    if git("cat-file", "-t", sha, check=False) != "commit":
        raise Refuse(f"không tìm thấy commit {sha[:9]} trong repo")
    head = git("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", check=False)
    if head != sha:
        raise Refuse(f"đầu nhánh là {head[:9] or 'không có'}, không khớp {sha[:9]}")
    main = git("rev-parse", "origin/main")
    return _validate_tree_changes(main, sha)


def read_tester_verdict(filename: str, branch: str, reviewed_sha: str, head_sha: str) -> str:
    """Require Tester verdict `pass` or `cannot` matching branch & reviewed/head SHA."""
    tpath = TEST_VERDICTS / filename
    try:
        tv = json.loads(tpath.read_text())
    except OSError:
        raise Busy("chờ Tester chấm nhánh") from None
    except ValueError:
        raise Refuse("verdict của Tester hỏng JSON") from None
    if tv.get("branch") != branch or tv.get("sha") not in (reviewed_sha, head_sha):
        raise Busy("chờ Tester chấm đúng commit hiện tại")
    kind = str(tv.get("verdict", ""))
    if kind in ("fail", "env"):
        raise Refuse(f"Tester báo {kind} — không merge")
    if kind not in ("pass", "cannot"):
        raise Refuse(f"verdict Tester không hợp lệ: {kind}")
    return kind


def require_countersign_if_needed(filename: str, branch: str, reviewed_sha: str, main: str, sha: str) -> None:
    base = git("merge-base", main, sha)
    mod_tests = modified_existing_tests(base, sha)
    if not mod_tests:
        return
    cpath = COUNTERSIGNS / filename
    try:
        cs = json.loads(cpath.read_text())
    except (OSError, ValueError):
        cs = {}
    if cs.get("branch") == branch and cs.get("sha") == reviewed_sha and cs.get("countersign") is True:
        return
    raise Busy(
        f"CHỜ COS KÝ: sửa/xóa test cũ ({', '.join(mod_tests[:4])}) — kiểm lý do của Review rồi chạy vdt-countersign.sh"
    )


def checks(verdict: dict, filename: str) -> tuple[str, list[str], str]:
    """Return (push_sha, changed paths, test_verdict) or raise Busy/Refuse."""
    branch, reviewed_sha = str(verdict.get("branch", "")), str(verdict.get("sha", ""))
    if not BRANCH.match(branch) or not SHA.match(reviewed_sha):
        raise Refuse("phán quyết thiếu nhánh agent/<8 hex> hoặc sha 40 ký tự")
    main = git("rev-parse", "origin/main")
    head = git("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", check=False)
    sha = reviewed_sha
    if head != reviewed_sha:
        if not (head and git("cat-file", "-t", reviewed_sha, check=False) == "commit" and same_change(main, reviewed_sha, head)):
            raise Refuse(f"đầu nhánh là {head[:9] or 'không có'}, Review duyệt {reviewed_sha[:9]}")
        sha = head
    test_verdict = read_tester_verdict(filename, branch, reviewed_sha, sha)
    changed = _validate_tree_changes(main, sha)
    require_countersign_if_needed(filename, branch, reviewed_sha, main, sha)
    if subprocess.run(["git", "-C", str(REPO), "merge-base", "--is-ancestor", main, sha]).returncode != 0:
        new = rebase_exact(main, sha)
        log(f"  rebase {sha[:9]} lên origin/main {main[:9]} -> {new[:9]} (đúng từng byte)")
        sha = new
    return sha, changed, test_verdict


def ls_remote_head(branch: str) -> str | None:
    out = git("ls-remote", "origin", f"refs/heads/{branch}", check=False)
    if not out:
        return None
    sha = out.split()[0]
    return sha if SHA.match(sha) else None


def push_branch(branch: str, push_sha: str, expected_remote_sha: str | None) -> None:
    args = ["push", "-q"]
    if expected_remote_sha:
        args.append(f"--force-with-lease=refs/heads/{branch}:{expected_remote_sha}")
    args.extend(["origin", f"{push_sha}:refs/heads/{branch}"])
    done = subprocess.run(["git", *NO_HOOKS, "-C", str(REPO), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise Refuse(f"git push nhánh {branch} hỏng: {done.stderr.strip()[:160]}")


def find_open_pr(branch: str) -> dict | None:
    done = gh_run(
        "pr", "list", "--repo", GH_REPO, "--head", branch, "--base", "main", "--state", "open",
        "--json", "number,url,headRefOid",
    )
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list: {done.stderr.strip()[:200]}")
    items = json.loads(done.stdout or "[]")
    return items[0] if items else None


def create_pr(branch: str, title: str, body: str) -> dict:
    done = gh_run(
        "pr", "create", "--repo", GH_REPO, "--base", "main", "--head", branch,
        "--title", title, "--body", body,
    )
    if done.returncode != 0:
        raise Refuse(f"gh pr create hỏng: {done.stderr.strip()[:200]}")
    pr = find_open_pr(branch)
    if pr:
        return pr
    url = done.stdout.strip().splitlines()[-1]
    m = re.search(r"/pull/(\d+)$", url)
    if not m:
        raise RuntimeError(f"gh pr create output unexpected: {done.stdout[:200]}")
    return {"number": int(m.group(1)), "url": url}


def get_ci_checks(sha: str) -> list[dict]:
    done = gh_run("api", f"repos/{GH_REPO}/commits/{sha}/check-runs", "--paginate", timeout=30)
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


def rerun_failed_workflow(run_id: int) -> None:
    done = gh_run("run", "rerun", str(run_id), "--repo", GH_REPO, "--failed", timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"gh run rerun {run_id}: {done.stderr.strip()[:200]}")


def get_pr_view(pr_num: int) -> dict:
    done = gh_run(
        "pr", "view", str(pr_num), "--repo", GH_REPO,
        "--json", "number,url,state,headRefOid,mergeable,baseRefName,mergeCommit",
    )
    if done.returncode != 0:
        raise RuntimeError(f"gh pr view #{pr_num}: {done.stderr.strip()[:200]}")
    return json.loads(done.stdout)


def merge_pr(pr_num: int, head_sha: str) -> None:
    done = gh_run(
        "pr", "merge", str(pr_num), "--repo", GH_REPO, "--squash", "--delete-branch",
        "--match-head-commit", head_sha,
    )
    if done.returncode != 0:
        raise Refuse(f"gh pr merge #{pr_num} hỏng: {done.stderr.strip()[:200]}")


def _latest_required_checks(raw_runs: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for item in raw_runs:
        name = item.get("name")
        if name not in REQUIRED_CI_CHECKS:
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
) -> str | None:
    """Wait until all 5 REQUIRED_CI_CHECKS pass. Return None on green, else failure reason."""
    deadline = time.monotonic() + ci_timeout
    retried_runs: dict = prs.setdefault(branch, {}).setdefault("retried_runs", {})
    while True:
        latest = _latest_required_checks(get_ci_checks(push_sha))
        missing = [c for c in REQUIRED_CI_CHECKS if c not in latest]
        pending: list[str] = []
        failed: dict[str, dict] = {}
        for name in REQUIRED_CI_CHECKS:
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
            by_run: dict[int | None, dict[str, dict]] = {}
            for name, item in failed.items():
                by_run.setdefault(_extract_run_id(item), {})[name] = item
            retried_any = False
            permanent_failed: list[str] = []
            for run_id, items in by_run.items():
                if run_id is not None and str(run_id) not in retried_runs:
                    try:
                        rerun_failed_workflow(run_id)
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


def _pr_title_and_body(branch: str, push_sha: str, verdict: dict, test_verdict: str, changed: list[str]) -> tuple[str, str]:
    subject = git("log", "-1", "--format=%s", push_sha, check=False) or f"feat: {branch}"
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
    body = (
        f"Task: {task_line}\n"
        f"Branch: `{branch}` (`{push_sha}`)\n"
        f"Review: `pass` (`{verdict.get('sha', '')[:9]}`) · Tester pre-merge: `{test_verdict}`\n\n"
        f"### Changed files ({len(changed)})\n{files_md}\n"
    )
    return subject[:120], body


def cleanup_deployed_worktree(branch: str) -> None:
    """Archive `.audit/agent__<id8>.tsv` and remove per-task worktree + local branch after merge."""
    id8 = branch.split("/", 1)[1]
    wt = WT_ROOT / f"wt-{id8}"
    if wt.is_dir() and not wt.is_symlink():
        audit_src = wt / ".audit" / f"agent__{id8}.tsv"
        if audit_src.is_file() and not audit_src.is_symlink():
            audit_dir = STATE / "audit"
            audit_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(audit_src, audit_dir / audit_src.name)
        git("worktree", "remove", "--force", str(wt), check=False)
    git("branch", "-D", branch, check=False)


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
        push_sha, changed, test_verdict = checks(verdict, path.name)
        if check_only:
            log(f"{branch}: sẽ đẩy {push_sha[:9]} -> mở PR + chờ CI + squash-merge ({len(changed)} file, test={test_verdict})")
            return

        saved = prs.get(branch) or {}
        remote_sha = ls_remote_head(branch)
        if remote_sha is not None and remote_sha != push_sha:
            if saved.get("sha") != remote_sha:
                raise Refuse(f"nhánh remote origin/{branch} đang ở {remote_sha[:9]}, không phải SHA gate đã đẩy")
            push_branch(branch, push_sha, expected_remote_sha=remote_sha)
        elif remote_sha != push_sha:
            push_branch(branch, push_sha, expected_remote_sha=None)

        pr = find_open_pr(branch)
        if pr is None:
            title, body = _pr_title_and_body(branch, push_sha, verdict, test_verdict, changed)
            pr = create_pr(branch, title, body)
        pr_num = int(pr["number"])
        pr_url = str(pr["url"])
        if saved.get("sha") != push_sha:
            prs[branch] = {"pr": pr_num, "url": pr_url, "sha": push_sha, "task": verdict.get("task"), "retried_runs": {}}
        else:
            prs[branch]["pr"] = pr_num
            prs[branch]["url"] = pr_url
        _write_json(prs_file(), prs)
        log(f"{branch}: PR #{pr_num} ({push_sha[:9]}, {len(changed)} file, test={test_verdict}) — chờ CI {pr_url}")

        ci_fail = wait_for_ci(branch, pr_num, pr_url, push_sha, prs, ci_timeout, poll_interval)
        if ci_fail:
            log(f"{branch}: CI THẤT BẠI: {ci_fail}")
            settle_file(
                path,
                verdict,
                "ci_failed",
                ci_fail,
                extra={"pr": pr_num, "pr_url": pr_url, "sha_pushed": push_sha, "test_verdict": test_verdict},
            )
            prs.pop(branch, None)
            _write_json(prs_file(), prs)
            ping("vyductan gate: CI lỗi", f"{branch}: {ci_fail}")
            return

        view = get_pr_view(pr_num)
        if view.get("state") != "OPEN" or view.get("headRefOid") != push_sha:
            raise Refuse(f"PR #{pr_num} thay đổi (state={view.get('state')}, head={str(view.get('headRefOid', ''))[:9]})")
        if view.get("mergeable") == "CONFLICTING":
            raise Refuse(f"PR #{pr_num} bị conflict với main — cần Dev rebase và Review lại")

        merge_pr(pr_num, push_sha)
        merged = get_pr_view(pr_num)
        merge_sha = str((merged.get("mergeCommit") or {}).get("oid", ""))
        if merged.get("state") != "MERGED" or merged.get("baseRefName") != "main" or not SHA.match(merge_sha):
            raise Refuse(f"xác nhận merge PR #{pr_num} thất bại (state={merged.get('state')}, base={merged.get('baseRefName')})")

        settle_file(
            path,
            verdict,
            "deployed",
            f"PR #{pr_num} merged -> main = {merge_sha}",
            extra={"pr": pr_num, "pr_url": pr_url, "merge_sha": merge_sha, "test_verdict": test_verdict},
        )
        _cleanup_sidecars(path.name)
        cleanup_deployed_worktree(branch)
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

    _watch_one_deploy(merge_sha, branch, pr_num, pr_url, test_verdict, deploy_timeout, poll_interval)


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
    p = argparse.ArgumentParser(description="vyductan.dev PR + CI + Vercel merge-and-deploy gate")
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
        git("fetch", "-q", "origin", "main")
        for path in sorted(VERDICTS.glob("*.json")) if VERDICTS.is_dir() else []:
            process(path, args.check)
        if not args.check:
            watch_deploys()
    return 0


if __name__ == "__main__":
    sys.exit(main())
