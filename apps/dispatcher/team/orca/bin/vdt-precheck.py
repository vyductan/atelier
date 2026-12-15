#!/usr/bin/env python3
"""Orca automation precheck for vyductan-tasks CoS schedules.

Usage:
    /usr/bin/python3 .../team/orca/bin/vdt-precheck.py <triage|dev|testing|all>

Exit codes:
    0  work is ready (run CoS)
    1  nothing ready (Orca skips scheduled run without launching an LLM)
    2  config / network / MCP error
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

MCP_CONFIG = Path.home() / ".orca" / "bots" / "cos" / ".mcp.json"
NIGHT_DIR = Path.home() / ".local" / "state" / "vyductan-night"
PROJECT_SLUG = "vyductan"
CONTAINERS = frozenset({"workspace", "module", "feature"})
BOT_RE = re.compile(r"^Bot:\s*(.+?)\s*$")
BOT_DEV_RE = re.compile(r"^Bot:\s*Dev\s*$")
TRIAGE_RE = re.compile(r"^Triage:\s*")
PLAN_RE = re.compile(r"^Plan:\s*")
BOT_TEST_RE = re.compile(r"^Bot-test:\s*")
DEPENDS_RE = re.compile(r"^Depends:\s*(.+)$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def parse_mcp_reply(content_type: str, raw: str, req_id: int) -> dict:
    if "text/event-stream" in content_type:
        messages = [
            json.loads(line[5:].strip())
            for line in raw.splitlines()
            if line.startswith("data:") and line[5:].strip()
        ]
    else:
        messages = [json.loads(raw)]
    reply = next((m for m in messages if isinstance(m, dict) and m.get("id") == req_id), None)
    if reply is None:
        raise RuntimeError("MCP reply missing matching id")
    if reply.get("error"):
        msg = reply["error"].get("message", "error")
        raise RuntimeError(f"MCP error: {msg}")
    result = reply.get("result") or {}
    text = ((result.get("content") or [{}])[0]).get("text")
    if result.get("isError"):
        raise RuntimeError(f"MCP tool error: {str(text)[:200]}")
    return json.loads(text) if isinstance(text, str) else result


def load_mcp_server(config_path: Path = MCP_CONFIG) -> tuple[str, dict[str, str]]:
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    srv = (cfg.get("mcpServers") or {}).get("vyductan-tasks") or {}
    url = str(srv.get("url") or "").strip()
    headers = {str(k): str(v) for k, v in (srv.get("headers") or {}).items()}
    if not url:
        raise RuntimeError("vyductan-tasks URL missing from CoS .mcp.json")
    return url, headers


def make_caller(url: str, headers: dict[str, str]) -> Callable[[str, dict], dict]:
    next_id = 0

    def call(name: str, arguments: dict) -> dict:
        nonlocal next_id
        next_id += 1
        req_id = next_id
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
                "user-agent": "vdt-precheck/1.0",
                **headers,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                ctype = resp.headers.get("content-type") or ""
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"MCP {name}: HTTP {exc.code}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"MCP {name}: network error ({exc.reason})") from None
        return parse_mcp_reply(ctype, body, req_id)

    return call


def _markers(task: dict) -> list[str]:
    return [str(m) for m in (task.get("markers") or [])]


def _non_container(tasks: list[dict]) -> list[dict]:
    return [t for t in tasks if (t.get("type_code") or "") not in CONTAINERS]


def has_triage_work(call: Callable[[str, dict], dict]) -> bool:
    triage_res = call(
        "list_tasks",
        {"projectSlug": PROJECT_SLUG, "status": "triage", "brief": True, "limit": 100},
    )
    if _non_container(triage_res.get("tasks") or []):
        return True
    todo_res = call(
        "list_tasks",
        {"projectSlug": PROJECT_SLUG, "status": "todo", "brief": True, "limit": 100},
    )
    for task in _non_container(todo_res.get("tasks") or []):
        markers = _markers(task)
        if not any(BOT_RE.match(m) or TRIAGE_RE.match(m) or PLAN_RE.match(m) for m in markers):
            return True
    return False


def has_dev_work(call: Callable[[str, dict], dict]) -> bool:
    todo_res = call(
        "list_tasks",
        {"projectSlug": PROJECT_SLUG, "status": "todo", "brief": True, "limit": 100},
    )
    candidates = []
    for task in _non_container(todo_res.get("tasks") or []):
        markers = _markers(task)
        if not any(BOT_DEV_RE.match(m) for m in markers):
            continue
        if any(TRIAGE_RE.match(m) or PLAN_RE.match(m) for m in markers):
            continue
        candidates.append(task)
    candidates.sort(key=lambda t: str(t.get("created_at") or ""))
    dep_cache: dict[str, str] = {}
    for task in candidates:
        dep_ids: list[str] = []
        for marker in _markers(task):
            if m := DEPENDS_RE.match(marker):
                dep_ids.extend(UUID_RE.findall(m.group(1)))
        ready = True
        for dep_id in dep_ids:
            status = dep_cache.get(dep_id)
            if status is None:
                got = call("get_task", {"taskId": dep_id})
                status = str(((got.get("task") or {}).get("status_code")) or "")
                dep_cache[dep_id] = status
            if status != "completed":
                ready = False
                break
        if ready:
            return True
    return False


def has_testing_work(call: Callable[[str, dict], dict]) -> bool:
    testing_res = call(
        "list_tasks",
        {"projectSlug": PROJECT_SLUG, "status": "testing", "brief": True, "limit": 100},
    )
    for task in _non_container(testing_res.get("tasks") or []):
        markers = _markers(task)
        if any(BOT_TEST_RE.match(m) or TRIAGE_RE.match(m) for m in markers):
            continue
        return True
    return False


def has_any_work(call: Callable[[str, dict], dict]) -> bool:
    return has_triage_work(call) or has_dev_work(call) or has_testing_work(call)


MODES: dict[str, Callable[[Callable[[str, dict], dict]], bool]] = {
    "triage": has_triage_work,
    "dev": has_dev_work,
    "testing": has_testing_work,
    "all": has_any_work,
}


def night_id_for(now: dt.datetime) -> str:
    if now.hour < 12:
        return (now.date() - dt.timedelta(days=1)).isoformat()
    return now.date().isoformat()


def write_night_flag(
    done: bool,
    reason: str,
    night_dir: Path | None = None,
    now: dt.datetime | None = None,
) -> None:
    cur = now or dt.datetime.now().astimezone()
    env_dir = os.environ.get("VDT_NIGHT_DIR", "").strip()
    target_dir = night_dir or (Path(env_dir) if env_dir else NIGHT_DIR)
    if target_dir.is_symlink() or (target_dir.exists() and not target_dir.is_dir()):
        raise OSError(f"refused invalid night dir: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(target_dir, 0o700)
    target = target_dir / "vyductan.json"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise OSError(f"refused invalid flag path: {target}")
    payload = {
        "night": night_id_for(cur),
        "done": done,
        "at": cur.isoformat(timespec="seconds"),
        "reason": reason,
    }
    tmp = target_dir / f"vyductan.json.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def main(
    argv: list[str] | None = None,
    config_path: Path = MCP_CONFIG,
    night_dir: Path | None = None,
    now: dt.datetime | None = None,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in MODES:
        print("usage: vdt-precheck.py <triage|dev|testing|all>", file=sys.stderr)
        return 2
    try:
        url, headers = load_mcp_server(config_path)
        call = make_caller(url, headers)
        ready = MODES[args[0]](call)
        if args[0] == "all":
            cur = now or dt.datetime.now().astimezone()
            if cur.hour >= 18 or cur.hour < 6:
                try:
                    write_night_flag(
                        done=not ready,
                        reason="precheck-ready" if ready else "precheck-no-work",
                        night_dir=night_dir,
                        now=cur,
                    )
                except OSError as exc:
                    print(f"vdt-precheck night-flag warning: {exc}", file=sys.stderr)
        return 0 if ready else 1
    except Exception as exc:  # noqa: BLE001
        print(f"vdt-precheck error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
