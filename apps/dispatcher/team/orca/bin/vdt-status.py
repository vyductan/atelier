#!/usr/bin/env python3
"""Read-only status summary for the vyductan Orca bot delivery pipeline.

Usage:
    /usr/bin/python3 .../team/orca/bin/vdt-status.py [--last-report | id8]
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


def _load_vdt_night():
    path = Path(__file__).resolve().parents[2] / "bin" / "vdt_night.py"
    spec = importlib.util.spec_from_file_location("vdt_night", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_NIGHT = _load_vdt_night()


def _load_vdt_repos():
    path = Path(__file__).resolve().parents[2] / "bin" / "vdt_repos.py"
    spec = importlib.util.spec_from_file_location("vdt_repos_status", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_REPOS = _load_vdt_repos()

TZ_VN = dt.timezone(dt.timedelta(hours=7))
COS_BOT_ID = "95cca24e-bf33-4816-95f4-3afd8d10d14a"
GH_REPO = "vyductan/vyductan.dev"
TEAM_STATE = Path.home() / ".vyductan-team"
NIGHT_DIR = Path.home() / ".local" / "state" / "vyductan-night"
BOTS_DIR = Path.home() / ".orca" / "bots"
COS_LOGS_DIR = Path.home() / ".claude" / "projects" / "-Users-vyductan--orca-bots-cos"
TEAM_BOT_SLUGS = ("cos", "dev", "review", "tester", "retro", "ops", "intake")
CLAUDE_SANDBOX_BOTS = frozenset({"cos", "tester", "retro", "ops"})
DEV_WORKTREE = Path.home() / "Developer" / "vyductan-agent"
WT_ROOT = Path.home() / "Developer" / "vyductan-wt"
ID8_RE = re.compile(r"^[0-9a-f]{8}$", re.IGNORECASE)
TASK_SUBJECT_RE = re.compile(r"^Task\s+([0-9a-f]{8})\b", re.IGNORECASE)
RUNTIME_PROC_RE = re.compile(
    r"/team/bin/(vdt_gate\.py|vdt-gate\.sh|e2e-stack\.sh|vdt-qa-browser\.sh|vdt_qa_browser\.py)(?:\s|$)"
)
LOOK_AROUND_RE = re.compile(r'"(?:customtitle|agentname)"\s*:\s*"look around"', re.IGNORECASE)


def fmt_ts(ms: int | float | None) -> str:
    if not ms:
        return "-"
    return dt.datetime.fromtimestamp(float(ms) / 1000.0, tz=TZ_VN).strftime("%Y-%m-%d %H:%M %z")


def truncate(text: str | None, limit: int = 120) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean or "-"
    return clean[: limit - 3] + "..."


def run_cmd(args: list[str], timeout: int = 10) -> tuple[int, str, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)


def format_cos_schedules(automations: list[dict[str, Any]]) -> list[str]:
    cos = [
        a
        for a in automations
        if (a.get("bot") or {}).get("botId") == COS_BOT_ID and a.get("enabled")
    ]
    if not cos:
        return ["CoS schedule: none enabled"]
    lines = []
    for a in cos:
        cmd = Path(str((a.get("precheck") or {}).get("command") or "-").split()[-1]).name
        lines.append(
            f"CoS schedule: {a.get('name')} ({a.get('id', '')[:8]}) "
            f"next={fmt_ts(a.get('nextRunAt'))} precheck={cmd}"
        )
    return lines


def format_cos_chat(chats: list[dict[str, Any]]) -> str:
    if not chats:
        return "Latest CoS chat: none"
    c = chats[0]
    snippet = truncate(c.get("lastSaid") or c.get("lastAsked"))
    chat_id = c.get("id") or "-"
    return f"Latest CoS chat: {chat_id} ({c.get('title', '-')}) @ {fmt_ts(c.get('lastActivityAt'))}: {snippet}"


def format_bots(bots_dir: Path = BOTS_DIR) -> str:
    parts: list[str] = []
    warns: list[str] = []
    for slug in TEAM_BOT_SLUGS:
        meta = bots_dir / slug / "bot.json"
        if not meta.is_file() and slug == "tester":
            meta = bots_dir / "qa" / "bot.json"
        if not meta.is_file():
            parts.append(f"{slug}(missing)")
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            parts.append(f"{slug}(invalid)")
            continue
        name = str(data.get("name") or slug).strip() or slug
        agent = str(data.get("agent") or "?").strip() or "?"
        parts.append(f"{name}({agent})")
        if slug in CLAUDE_SANDBOX_BOTS and agent != "claude":
            warns.append(f"{name} needs claude sandbox, got {agent}")
    warn_suffix = f" [WARN: {'; '.join(warns)}]" if warns else ""
    return f"Bots: {' '.join(parts)}{warn_suffix}"


def format_night_flags(night_dir: Path = NIGHT_DIR, now: dt.datetime | None = None) -> str:
    cur = now or dt.datetime.now(TZ_VN)
    night, (v_ok, v_reason), (b_ok, b_reason) = _NIGHT.read_pair(
        night_dir=night_dir, now=cur, default_dir=NIGHT_DIR
    )
    v_str = "true" if v_ok else "false"
    b_str = "true" if b_ok else "false"
    return f"Night flags ({night}): vyductan={v_str}({v_reason}) bl3q={b_str}({b_reason})"


def _display_path(path: Path) -> str:
    home = Path.home()
    try:
        rel = path.relative_to(home)
    except ValueError:
        return str(path)
    return "~" if str(rel) == "." else f"~/{rel}"


def format_queues(state_dir: Path = TEAM_STATE) -> list[str]:
    def list_names(sub: Path, limit: int | None = None) -> list[str]:
        if not sub.is_dir():
            return []
        entries = sorted((p for p in sub.iterdir() if not p.name.startswith(".") and p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
        names = [p.name for p in entries]
        return names[:limit] if limit is not None else names

    verdicts = list_names(state_dir / "verdicts")
    tests = list_names(state_dir / "verdicts" / "test")
    countersign = list_names(state_dir / "countersign")
    done = list_names(state_dir / "gate" / "done", limit=3)
    return [
        f"Queues ({_display_path(state_dir)}): verdicts={verdicts or ['-']} test={tests or ['-']} countersign={countersign or ['-']}",
        f"Recent done (3): {done or ['-']}",
    ]


def format_gate_tail(state_dir: Path = TEAM_STATE, n: int = 5) -> list[str]:
    log_file = state_dir / "gate" / "gate.log"
    if not log_file.is_file():
        return ["Gate log: (missing)"]
    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    tail = lines[-n:] if lines else ["(empty)"]
    return ["Gate log tail:", *[f"  {ln}" for ln in tail]]


def format_pr_rollups(prs: list[dict[str, Any]], id8: str | None = None) -> list[str]:
    filtered = [
        pr
        for pr in prs
        if str(pr.get("headRefName") or "").startswith("agent/")
        and (not id8 or pr.get("headRefName") == f"agent/{id8}")
    ]
    if not filtered:
        return [f"Open agent PRs: none{f' for agent/{id8}' if id8 else ''}"]
    lines = []
    for pr in filtered:
        checks = {}
        for item in pr.get("statusCheckRollup") or []:
            name = item.get("name") or item.get("context") or "?"
            if name == "Vercel Preview Comments":
                continue
            status = str(item.get("conclusion") or item.get("status") or item.get("state") or "?").lower()
            checks[name] = status
        summary = ", ".join(f"{k}={v}" for k, v in checks.items()) or "no-checks"
        lines.append(f"PR #{pr.get('number')} ({pr.get('headRefName')}): {pr.get('url')} [{summary}]")
    return lines


def format_worktree(worktree: Path = DEV_WORKTREE, id8: str | None = None) -> str:
    if not worktree.is_dir():
        return f"Dev worktree: missing ({worktree})"
    rc, head, _ = run_cmd(["git", "-C", str(worktree), "branch", "--show-current"])
    cur = head if rc == 0 and head else "detached"
    rc_st, st_out, _ = run_cmd(["git", "-C", str(worktree), "status", "--porcelain"])
    if rc_st == 0:
        dirty_lines = [ln.strip() for ln in st_out.splitlines() if ln.strip()]
        if not dirty_lines:
            dirty_str = "clean"
        else:
            sample = ", ".join(dirty_lines[:3]) + ("..." if len(dirty_lines) > 3 else "")
            dirty_str = f"DIRTY ({len(dirty_lines)}: {sample})"
    else:
        dirty_str = "status-unknown"
    extra = ""
    if id8:
        br = f"agent/{id8}"
        rc_ref, sha, _ = run_cmd(["git", "-C", str(worktree), "rev-parse", "--verify", f"refs/heads/{br}"])
        if rc_ref == 0:
            rc_anc, _, _ = run_cmd(["git", "-C", str(worktree), "merge-base", "--is-ancestor", "origin/main", f"refs/heads/{br}"])
            stale = "STALE: behind origin/main" if rc_anc != 0 else "based on origin/main"
            extra = f" | {br}={sha[:9]} ({stale})"
        else:
            extra = f" | {br}=none"
    return f"Dev worktree: {cur} | {dirty_str}{extra}"


def collect_parallel_wt_stats(
    wt_root: Path = WT_ROOT,
    id8: str | None = None,
    repos: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    if not wt_root.is_dir():
        return {}
    if repos is None:
        try:
            repos = _REPOS.load_repos()
        except (OSError, ValueError):
            repos = {}
    dirs = sorted(p for p in wt_root.iterdir() if p.is_dir() and not p.is_symlink() and p.name.startswith("wt-"))
    if id8:
        dirs = [p for p in dirs if p.name == f"wt-{id8}"]
    stats: dict[str, dict[str, Any]] = {}
    for p in dirs:
        tid = p.name[3:].lower()
        repo = _REPOS.detect_repo_for_worktree(p, repos) if repos else None
        base_ref = repo.base_ref if repo is not None else "origin/main"
        rc, head, _ = run_cmd(["git", "-C", str(p), "branch", "--show-current"])
        cur = head if rc == 0 and head else "detached"
        rc_st, st_out, _ = run_cmd(["git", "-C", str(p), "status", "--porcelain"])
        if rc_st == 0:
            dirty_lines = [ln.strip() for ln in st_out.splitlines() if ln.strip()]
            dirty = "clean" if not dirty_lines else f"DIRTY ({len(dirty_lines)})"
        else:
            dirty = "status-unknown"
        rc_cnt, cnt_out, _ = run_cmd(["git", "-C", str(p), "rev-list", "--count", f"{base_ref}..HEAD"])
        commits = int(cnt_out) if rc_cnt == 0 and cnt_out.isdigit() else 0
        stats[tid] = {
            "name": p.name,
            "branch": cur,
            "dirty": dirty,
            "commits": commits,
            "repo": repo.slug if repo is not None else None,
        }
    return stats


def _format_parallel_lines(wt_stats: dict[str, dict[str, Any]], id8: str | None = None) -> list[str]:
    if not wt_stats:
        return [f"Task worktrees: none{f' for wt-{id8}' if id8 else ''}"]
    lines: list[str] = []
    for info in wt_stats.values():
        repo = info.get("repo")
        repo_tag = f" [{repo}]" if repo and repo != _REPOS.DEFAULT_REPO else ""
        lines.append(f"Task worktree {info['name']}: {info['branch']}{repo_tag} | {info['dirty']}")
    return lines


def format_parallel_worktrees(wt_root: Path = WT_ROOT, id8: str | None = None) -> list[str]:
    return _format_parallel_lines(collect_parallel_wt_stats(wt_root, id8=id8), id8=id8)


def format_pending_handoffs(
    messages: list[dict[str, Any]],
    dev_chats: list[dict[str, Any]],
    wt_stats: dict[str, dict[str, Any]],
    id8: str | None = None,
) -> list[str]:
    if not wt_stats:
        return []
    replied_ids = {
        str((m.get("payload") or {}).get("requestId") or "")
        for m in messages
        if m.get("type") == "status"
    }
    dev_by_id = {str(c.get("id") or "").lower(): c for c in dev_chats}
    seen: set[tuple[str, str]] = set()
    lines: list[str] = []
    target_id8 = id8.lower() if id8 else None
    for m in messages:
        msg_id = str(m.get("id") or "")
        if m.get("type") != "handoff" or not msg_id or msg_id in replied_ids:
            continue
        match = TASK_SUBJECT_RE.match(str(m.get("subject") or ""))
        if not match:
            continue
        tid = match.group(1).lower()
        if tid not in wt_stats or (target_id8 and tid != target_id8):
            continue
        to_raw = str(m.get("to") or "")
        chat_id = (to_raw[len("orca_session_id:") :] if to_raw.startswith("orca_session_id:") else to_raw).lower()
        if (tid, chat_id) in seen:
            continue
        seen.add((tid, chat_id))
        st = wt_stats[tid]
        commits = st.get("commits", 0)
        dirty = st.get("dirty", "unknown")
        if chat_id in dev_by_id:
            last = fmt_ts(dev_by_id[chat_id].get("lastActivityAt"))
            lines.append(
                f"Pending handoff {tid}: bot:Dev chat:{chat_id} orig={msg_id} last={last} ({commits}c, {dirty})"
            )
        else:
            lines.append(f"Pending handoff {tid}: chat:{chat_id} orig={msg_id} ({commits}c, {dirty})")
    return lines or ["Pending handoffs: none"]


def parse_runtime_procs(ps_out: str) -> list[str]:
    pids: list[str] = []
    for line in ps_out.splitlines():
        if "vdt-status.py" in line:
            continue
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        m = RUNTIME_PROC_RE.search(parts[1])
        if m:
            pids.append(f"{parts[0]}:{m.group(1)}")
    return pids


def collect_runtime_lines() -> list[str]:
    rc_ps, ps_out, _ = run_cmd(["ps", "-Ao", "pid=,command="])
    pids = parse_runtime_procs(ps_out) if rc_ps == 0 else []
    rc_lsof, lsof_out, _ = run_cmd(["lsof", "-ti", "tcp:3100,3111,3112", "-sTCP:LISTEN"])
    ports = lsof_out.splitlines() if rc_lsof == 0 and lsof_out else []
    return [f"Runtime: procs={pids or ['-']} ports_3100_3112={ports or ['free']}"]


def read_latest_cos_report(logs_dir: Path | None = None) -> str:
    target_dir = COS_LOGS_DIR if logs_dir is None else logs_dir
    if not target_dir.is_dir():
        return "Latest CoS report: unavailable (no log dir)"
    candidates = [p for p in target_dir.glob("*.jsonl") if not p.is_symlink() and p.is_file()]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        last_text = ""
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if LOOK_AROUND_RE.search(raw_text):
            continue
        lines = raw_text.splitlines()
        for line in lines:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = str(item.get("text") or "").strip()
                    if text:
                        last_text = text
        if last_text:
            return f"=== {path.name} ===\n{last_text}"
    return "Latest CoS report: none"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--last-report"]:
        print(read_latest_cos_report())
        return 0
    if len(args) > 1 or (len(args) == 1 and not ID8_RE.match(args[0])):
        print("usage: vdt-status.py [--last-report | 8-char-hex-task-id]", file=sys.stderr)
        return 2
    id8 = args[0].lower() if args else None

    out: list[str] = []

    rc_auto, auto_raw, auto_err = run_cmd(["orca", "automations", "list", "--json"])
    if rc_auto == 0:
        out.extend(format_cos_schedules((json.loads(auto_raw).get("result") or {}).get("automations") or []))
    else:
        out.append(f"CoS schedule: unavailable ({auto_err or 'orca error'})")

    rc_chat, chat_raw, chat_err = run_cmd(["orca", "bot", "chats", "--bot", "CoS", "--json"])
    if rc_chat == 0:
        out.append(format_cos_chat((json.loads(chat_raw).get("result") or {}).get("chats") or []))
    else:
        out.append("Latest CoS chat: unavailable ({})".format(chat_err or "orca error"))

    out.append(format_bots())
    out.append(format_night_flags())
    out.extend(format_queues())
    out.extend(collect_runtime_lines())

    rc_gh, gh_raw, gh_err = run_cmd(
        ["gh", "pr", "list", "-R", GH_REPO, "--state", "open", "--json", "number,headRefName,url,statusCheckRollup"]
    )
    if rc_gh == 0:
        out.extend(format_pr_rollups(json.loads(gh_raw) or [], id8=id8))
    else:
        out.append(f"Open agent PRs: unavailable ({gh_err or 'gh error'})")

    try:
        repos = _REPOS.load_repos()
    except (OSError, ValueError):
        repos = {}
    seen_gh = {GH_REPO}
    for repo in repos.values():
        if not repo.gh_repo or repo.gh_repo in seen_gh:
            continue
        seen_gh.add(repo.gh_repo)
        rc_r, raw_r, err_r = run_cmd(
            ["gh", "pr", "list", "-R", repo.gh_repo, "--state", "open", "--json", "number,headRefName,url,statusCheckRollup"]
        )
        if rc_r == 0:
            rollups = format_pr_rollups(json.loads(raw_r) or [], id8=id8)
            if rollups and not rollups[0].startswith("Open agent PRs: none"):
                out.extend(f"[{repo.slug}] {ln}" for ln in rollups)
        else:
            out.append(f"Open agent PRs ({repo.slug}): unavailable ({err_r or 'gh error'})")

    out.append(format_worktree(id8=id8))
    wt_stats = collect_parallel_wt_stats(id8=id8)
    out.extend(_format_parallel_lines(wt_stats, id8=id8))
    if wt_stats:
        rc_in, in_raw, in_err = run_cmd(["orca", "orchestration", "inbox", "--limit", "50", "--json"])
        rc_dev, dev_raw, dev_err = run_cmd(["orca", "bot", "chats", "--bot", "Dev", "--json"])
        if rc_in == 0 and rc_dev == 0:
            msgs = (json.loads(in_raw).get("result") or {}).get("messages") or []
            chats = (json.loads(dev_raw).get("result") or {}).get("chats") or []
            out.extend(format_pending_handoffs(msgs, chats, wt_stats, id8=id8))
        else:
            err = in_err or dev_err or "orca error"
            out.append(f"Pending handoffs: unavailable ({err})")
    out.extend(format_gate_tail())

    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
