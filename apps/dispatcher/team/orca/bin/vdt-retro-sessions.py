#!/usr/bin/env python3
"""Read-only retrospective helper to locate and summarize session logs for a task.

Discovers participating sessions across Claude Code (~/.claude/projects/*),
Antigravity (~/Library/Application Support/orca/agy-sessions), and Codex
(~/.codex/sessions) for a vyductan task id, redacts credential-shaped tokens,
windows long transcripts around the task, and prints errors/tool timelines.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import sys
from typing import Any

CLAUDE_PROJECTS_ROOT = Path.home() / ".claude" / "projects"
AGY_SESSIONS_ROOT = Path.home() / "Library" / "Application Support" / "orca" / "agy-sessions"
CODEX_SESSIONS_ROOT = Path.home() / ".codex" / "sessions"


def _load_vdt_repos():
    path = Path(__file__).resolve().parents[2] / "bin" / "vdt_repos.py"
    spec = importlib.util.spec_from_file_location("vdt_repos_retro", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_REPOS = _load_vdt_repos()

_STATIC_CLAUDE_PROJECT_ROLES: tuple[tuple[str, str], ...] = (
    ("-Users-vyductan--orca-bots-cos", "cos"),
    ("-Users-vyductan--orca-bots-dev", "dev"),
    ("-Users-vyductan--orca-bots-review", "review"),
    ("-Users-vyductan--orca-bots-tester", "qa"),
    ("-Users-vyductan--orca-bots-qa", "qa"),
    ("-Users-vyductan--orca-bots-intake", "intake"),
    ("-Users-vyductan--orca-bots-ops", "ops"),
    ("-Users-vyductan-Developer-vyductan", "handoff"),
)


def _build_claude_project_roles() -> tuple[tuple[str, str], ...]:
    roles: list[tuple[str, str]] = list(_STATIC_CLAUDE_PROJECT_ROLES)
    seen = {subdir for subdir, _ in roles}
    try:
        repos = _REPOS.load_repos()
    except (OSError, ValueError):
        repos = {}
    for repo in repos.values():
        subdir = _REPOS.claude_project_subdir(repo.raw_path)
        if subdir not in seen:
            roles.append((subdir, "handoff"))
            seen.add(subdir)
    return tuple(roles)


# Never list ~/.claude or scan -Users-vyductan--orca-bots-retro: Retro's Seatbelt sandbox
# grants allowRead only on these exact project subdirectories.
CLAUDE_PROJECT_ROLES: tuple[tuple[str, str], ...] = _build_claude_project_roles()

ROLE_ORDER: dict[str, int] = {
    "handoff": 0,
    "cos": 1,
    "dev": 2,
    "review": 3,
    "qa": 4,
    "intake": 5,
    "ops": 6,
    "unknown": 7,
}

CLAUDE_NOISE_TYPES = frozenset({
    "api-request-blob",
    "api-request",
    "api-request-shape",
    "api-request-route",
    "attachment",
    "queue-operation",
    "atis-latch",
    "tools-used",
    "session-owner",
    "last-prompt",
    "file-history-snapshot",
    "progress",
    "system",
})

ERROR_MARKERS: tuple[str, ...] = (
    "Refused:",
    "Permission denied",
    "Exit code",
    "STOP:",
    "Traceback",
    "Error:",
)

TASK_ID8_RE = re.compile(r"^[0-9a-f]{8}$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
MAIL_SENDER_RE = re.compile(
    r"From:\s*ORCA_SESSION_ID:[0-9a-f-]{36}\s*\(orca_session_id:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)",
    re.IGNORECASE,
)
AGY_EXIT_RE = re.compile(r"Command exited with code ([1-9][0-9]*)")
CODEX_EXIT_RE = re.compile(r"(?:Exit code:|Process exited with code )\s*([1-9][0-9]*)")

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}"), "Bearer [REDACTED]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "[REDACTED]"),
    (re.compile(r"sbp_[A-Za-z0-9]{20,}"), "[REDACTED]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED]"),
    (re.compile(r"vdt-bot:[A-Za-z0-9._-]+"), "[REDACTED]"),
)

MAX_SCAN_CLAUDE = 40
MAX_SCAN_AGY = 30
MAX_SCAN_CODEX = 40
MAX_WORKER_MATCHES = 5


@dataclass
class SessionEvent:
    idx: int
    ts: str
    kind: str
    summary: str
    detail: str = ""
    is_error: bool = False


@dataclass
class ParsedSession:
    path: Path
    runtime: str
    role: str
    session_id: str
    model: str
    title: str
    events: list[SessionEvent]


@dataclass
class DiscoveredFile:
    path: Path
    runtime: str
    role: str
    session_id: str
    mtime: float


def normalize_task_id8(raw: str) -> str | None:
    candidate = raw.strip().split("-")[0].lower()
    if TASK_ID8_RE.match(candidate):
        return candidate
    return None


def scrub_secrets(text: str) -> str:
    cleaned = text
    for pattern, repl in SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def _one_line(text: str, limit: int = 180) -> str:
    collapsed = " ".join(scrub_secrets(text).split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(0, limit - 3)] + "..."


def _unquote_agy_arg(value: Any) -> str:
    if not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
        try:
            decoded = json.loads(stripped)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
    return value


def _compact_tool_call(name: str, raw_args: Any) -> tuple[str, str]:
    args: dict[str, Any] = {}
    if isinstance(raw_args, dict):
        args = {k: _unquote_agy_arg(v) for k, v in raw_args.items()}
    elif isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                args = {k: _unquote_agy_arg(v) for k, v in parsed.items()}
            else:
                args = {"input": str(parsed)}
        except json.JSONDecodeError:
            args = {"input": raw_args}

    low_name = name.lower()
    key_arg = ""
    if low_name in ("bash", "run_command"):
        key_arg = str(args.get("command") or args.get("CommandLine") or args.get("cmd") or "")
    elif low_name in ("read", "edit", "write", "read_file", "edit_file", "write_file"):
        path_val = str(args.get("file_path") or args.get("Path") or args.get("path") or "")
        start = args.get("StartLine") or args.get("offset")
        end = args.get("EndLine") or args.get("limit")
        if start is not None and end is not None:
            key_arg = f"{path_val}:{start}-{end}"
        else:
            key_arg = path_val
    elif low_name in ("grep", "glob"):
        pattern = str(args.get("pattern") or "")
        path_val = str(args.get("path") or "")
        key_arg = f"{pattern} {path_val}".strip()
    elif low_name == "skill":
        key_arg = str(args.get("skill") or "")
    elif args:
        pairs = [f"{k}={_one_line(str(v), 70)}" for k, v in list(args.items())[:2]]
        key_arg = ", ".join(pairs)

    label = f"{name}({_one_line(key_arg, 130)})" if key_arg else f"{name}()"
    detail = scrub_secrets(json.dumps(args, ensure_ascii=False)) if args else ""
    return label, detail


def _extract_claude_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = item.get("text")
                if isinstance(txt, str):
                    parts.append(txt)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content) if content is not None else ""


def _short_ts(ts: Any) -> str:
    if not isinstance(ts, str) or not ts:
        return "-"
    if "T" in ts:
        time_part = ts.split("T", 1)[1]
        return time_part.rstrip("Z").split("+")[0].split(".")[0][:8]
    return ts[:19]


def parse_claude_jsonl(
    path: Path,
    role: str = "unknown",
    *,
    include_outputs: bool = False,
) -> ParsedSession:
    events: list[SessionEvent] = []
    tool_map: dict[str, str] = {}
    session_id = path.stem
    model = ""
    title = ""
    idx = 0

    for raw_line in path.read_text(errors="replace").splitlines():
        if not raw_line.strip():
            continue
        try:
            rec = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        rtype = rec.get("type")
        if rtype in ("custom-title", "agent-name"):
            t_val = rec.get("customTitle") or rec.get("agentName")
            if isinstance(t_val, str) and t_val:
                title = t_val
            continue
        if isinstance(rec.get("sessionId"), str) and rec["sessionId"]:
            session_id = rec["sessionId"]
        if rtype in CLAUDE_NOISE_TYPES or rtype not in ("user", "assistant"):
            continue

        ts = _short_ts(rec.get("timestamp"))
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        if rtype == "assistant" and isinstance(msg.get("model"), str) and msg["model"]:
            model = msg["model"]

        content = msg.get("content")
        if rtype == "user":
            if isinstance(content, str):
                if content.strip():
                    events.append(
                        SessionEvent(idx=idx, ts=ts, kind="USER", summary=_one_line(content), detail=scrub_secrets(content))
                    )
                    idx += 1
            elif isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    itype = item.get("type")
                    if itype == "text":
                        txt = str(item.get("text") or "")
                        if txt.strip():
                            events.append(
                                SessionEvent(idx=idx, ts=ts, kind="USER", summary=_one_line(txt), detail=scrub_secrets(txt))
                            )
                            idx += 1
                    elif itype == "tool_result":
                        tid = str(item.get("tool_use_id") or "")
                        tool_label = tool_map.get(tid, "tool")
                        res_text = _extract_claude_text(item.get("content"))
                        is_err = bool(item.get("is_error")) or any(
                            marker in res_text for marker in ERROR_MARKERS
                        )
                        if is_err or include_outputs:
                            kind = "ERROR" if is_err else "OUTPUT"
                            summary = f"{tool_label} -> {_one_line(res_text, 140)}"
                            events.append(
                                SessionEvent(
                                    idx=idx,
                                    ts=ts,
                                    kind=kind,
                                    summary=summary,
                                    detail=scrub_secrets(res_text),
                                    is_error=is_err,
                                )
                            )
                            idx += 1
        elif rtype == "assistant" and isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                itype = item.get("type")
                if itype == "tool_use":
                    name = str(item.get("name") or "tool")
                    label, detail = _compact_tool_call(name, item.get("input"))
                    tid = str(item.get("id") or "")
                    if tid:
                        tool_map[tid] = label
                    events.append(
                        SessionEvent(idx=idx, ts=ts, kind="TOOL", summary=label, detail=detail)
                    )
                    idx += 1
                elif itype == "text":
                    txt = str(item.get("text") or "")
                    if txt.strip():
                        events.append(
                            SessionEvent(
                                idx=idx,
                                ts=ts,
                                kind="ASSISTANT",
                                summary=_one_line(txt),
                                detail=scrub_secrets(txt),
                            )
                        )
                        idx += 1

    return ParsedSession(
        path=path,
        runtime="claude",
        role=role,
        session_id=session_id,
        model=model,
        title=title,
        events=events,
    )


def _strip_user_request_tags(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("<USER_REQUEST>"):
        cleaned = cleaned[len("<USER_REQUEST>"):].strip()
    if cleaned.endswith("</USER_REQUEST>"):
        cleaned = cleaned[: -len("</USER_REQUEST>")].strip()
    return cleaned


def _is_agy_error(rec: dict[str, Any], content: str) -> bool:
    exit_code = rec.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return True
    status = str(rec.get("status") or "").upper()
    if status in ("ERROR", "FAILED"):
        return True
    if AGY_EXIT_RE.search(content):
        return True
    if "Encountered error in step execution" in content:
        return True
    # Only flag STOP:/Refused: when command did not succeed with exit 0 and not a file read dump.
    if exit_code != 0 and "\nShowing lines " not in content and ("STOP:" in content or "Refused:" in content):
        return True
    return False


def parse_agy_jsonl(
    path: Path,
    role: str = "unknown",
    session_id: str = "",
    *,
    include_outputs: bool = False,
) -> ParsedSession:
    events: list[SessionEvent] = []
    model = ""
    conv_id = path.parent.parent.parent.name
    title = conv_id
    resolved_sid = session_id or conv_id
    idx = 0

    for raw_line in path.read_text(errors="replace").splitlines():
        if not raw_line.strip():
            continue
        try:
            rec = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        rtype = rec.get("type")
        ts = _short_ts(rec.get("created_at"))
        if rtype == "USER_INPUT":
            raw_content = str(rec.get("content") or "")
            cleaned = _strip_user_request_tags(raw_content)
            if cleaned:
                events.append(
                    SessionEvent(
                        idx=idx,
                        ts=ts,
                        kind="USER",
                        summary=_one_line(cleaned),
                        detail=scrub_secrets(cleaned),
                    )
                )
                idx += 1
        elif rtype == "PLANNER_RESPONSE":
            if isinstance(rec.get("model"), str) and rec["model"]:
                model = rec["model"]
            tool_calls = rec.get("tool_calls") or []
            if isinstance(tool_calls, list) and tool_calls:
                for tc in tool_calls:
                    if not isinstance(tc, dict):
                        continue
                    name = str(tc.get("name") or "tool")
                    label, detail = _compact_tool_call(name, tc.get("args"))
                    events.append(
                        SessionEvent(idx=idx, ts=ts, kind="TOOL", summary=label, detail=detail)
                    )
                    idx += 1
            else:
                txt = str(rec.get("content") or rec.get("response") or rec.get("text") or "").strip()
                if txt:
                    events.append(
                        SessionEvent(
                            idx=idx,
                            ts=ts,
                            kind="ASSISTANT",
                            summary=_one_line(txt),
                            detail=scrub_secrets(txt),
                        )
                    )
                    idx += 1
        elif rtype == "GENERIC":
            content = str(rec.get("content") or "")
            is_err = _is_agy_error(rec, content)
            if is_err or include_outputs:
                events.append(
                    SessionEvent(
                        idx=idx,
                        ts=ts,
                        kind="ERROR" if is_err else "OUTPUT",
                        summary=_one_line(content, 160),
                        detail=scrub_secrets(content),
                        is_error=is_err,
                    )
                )
                idx += 1

    return ParsedSession(
        path=path,
        runtime="antigravity",
        role=role,
        session_id=resolved_sid,
        model=model,
        title=title,
        events=events,
    )


def _is_codex_error(output: str) -> bool:
    if CODEX_EXIT_RE.search(output):
        return True
    return any(marker in output for marker in ERROR_MARKERS)


def parse_codex_jsonl(
    path: Path,
    role: str = "unknown",
    *,
    include_outputs: bool = False,
) -> ParsedSession:
    events: list[SessionEvent] = []
    tool_map: dict[str, str] = {}
    session_id = path.stem
    model = ""
    title = ""
    idx = 0

    for raw_line in path.read_text(errors="replace").splitlines():
        if not raw_line.strip():
            continue
        try:
            rec = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        rtype = rec.get("type")
        ts = _short_ts(rec.get("timestamp"))
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            continue
        if rtype == "session_meta":
            if isinstance(payload.get("id"), str) and payload["id"]:
                session_id = payload["id"]
            if isinstance(payload.get("cwd"), str) and payload["cwd"]:
                title = Path(payload["cwd"]).name
            continue
        if rtype == "turn_context":
            if isinstance(payload.get("model"), str) and payload["model"]:
                model = payload["model"]
            continue
        if rtype != "response_item":
            continue

        ptype = payload.get("type")
        if ptype == "message":
            msg_role = str(payload.get("role") or "assistant").lower()
            kind = "USER" if msg_role == "user" else "ASSISTANT"
            text_parts: list[str] = []
            for item in payload.get("content") or []:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    text_parts.append(item["text"])
            combined = "\n".join(text_parts).strip()
            if combined:
                events.append(
                    SessionEvent(
                        idx=idx,
                        ts=ts,
                        kind=kind,
                        summary=_one_line(combined),
                        detail=scrub_secrets(combined),
                    )
                )
                idx += 1
        elif ptype in ("function_call", "custom_tool_call"):
            name = str(payload.get("name") or "tool")
            raw_args = payload.get("arguments") if "arguments" in payload else payload.get("input")
            label, detail = _compact_tool_call(name, raw_args)
            call_id = str(payload.get("call_id") or "")
            if call_id:
                tool_map[call_id] = label
            events.append(SessionEvent(idx=idx, ts=ts, kind="TOOL", summary=label, detail=detail))
            idx += 1
        elif ptype in ("function_call_output", "custom_tool_call_output"):
            output = str(payload.get("output") or "")
            is_err = _is_codex_error(output)
            if is_err or include_outputs:
                call_id = str(payload.get("call_id") or "")
                label = tool_map.get(call_id, "tool")
                events.append(
                    SessionEvent(
                        idx=idx,
                        ts=ts,
                        kind="ERROR" if is_err else "OUTPUT",
                        summary=f"{label} -> {_one_line(output, 140)}",
                        detail=scrub_secrets(output),
                        is_error=is_err,
                    )
                )
                idx += 1

    return ParsedSession(
        path=path,
        runtime="codex",
        role=role,
        session_id=session_id,
        model=model,
        title=title,
        events=events,
    )


def _parse_session_args(values: list[str]) -> tuple[dict[str, str], list[tuple[str, str]]]:
    uuid_to_role: dict[str, str] = {}
    ordered: list[tuple[str, str]] = []
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        if "=" in item:
            role_part, uid_part = item.split("=", 1)
            role = role_part.strip().lower() or "unknown"
            uid = uid_part.strip().lower()
        else:
            role = "unknown"
            uid = item.lower()
        if uid:
            uuid_to_role[uid] = role
            ordered.append((role, uid))
    return uuid_to_role, ordered


def _classify_mail_sender(body: str) -> str:
    low = body.lower()
    if "handoff from interactive session" in low:
        return "handoff"
    if re.search(r"(?im)^verdict:\s*(?:pass|fail)\b", body):
        return "review"
    if re.search(r"(?im)^test:\s*(?:pass|fail|cannot|env)\b", body):
        return "qa"
    if re.search(r"(?im)^(?:ready|stuck|env:)\b", body) or "agent/" in low:
        return "dev"
    return "unknown"


def _extract_cos_participants(
    cos_paths: list[Path],
    task_id8: str,
    cos_session: str | None,
) -> dict[str, str]:
    extracted: dict[str, str] = {}
    cos_low = cos_session.lower() if cos_session else ""
    for path in cos_paths:
        parsed = parse_claude_jsonl(path, role="cos")
        for ev in parsed.events:
            if ev.kind != "USER":
                continue
            body = ev.detail or ev.summary
            low_body = body.lower()
            if task_id8 not in low_body and "handoff from interactive session" not in low_body:
                continue
            m = MAIL_SENDER_RE.search(body)
            if not m:
                continue
            sender_uid = m.group(1).lower()
            if cos_low and sender_uid == cos_low:
                continue
            role = _classify_mail_sender(body)
            if sender_uid not in extracted or (extracted[sender_uid] == "unknown" and role != "unknown"):
                extracted[sender_uid] = role
    return extracted


def _infer_role_from_prompt(text: str) -> str:
    head = text.lstrip()
    if "RETRO RUN" in head[:600]:
        return "retro"
    low = head[:1200].lower()
    if "orca orchestration send --to bot:cos" in low or "handoff from interactive session" in low:
        return "handoff"
    if "subject: task " in low:
        after_subject = head[head.lower().find("subject: task "):]
        body_low = after_subject[:500].lower()
        if "\nnew task" in body_low or "\nrework" in body_low:
            return "dev"
        if "\nreview" in body_low:
            return "review"
        if "\nverify branch" in body_low or "\ntest task" in body_low:
            return "qa"
    if "new task" in low or "\nrework\n" in low:
        return "dev"
    if "\nreview\n" in low or "review round" in low:
        return "review"
    if "verify branch" in low or "test task" in low:
        return "qa"
    return "unknown"


def _is_retro_text(text: str) -> bool:
    return "RETRO RUN" in text[:4000] and ("Subject: Task " in text[:4000] or "<USER_REQUEST>" in text[:4000])


def _agy_user_input_has_task_link(path: Path, task_id8: str, cos_low: str) -> bool:
    for raw_line in path.read_text(errors="replace").splitlines()[:5]:
        if not raw_line.strip():
            continue
        try:
            rec = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if rec.get("type") != "USER_INPUT":
            continue
        content_low = str(rec.get("content") or "").lower()
        if f"subject: task {task_id8}" in content_low:
            return True
        if cos_low and cos_low in content_low and task_id8 in content_low:
            return True
    return False


LOOK_AROUND_RE = re.compile(r'"(?:customtitle|agentname)"\s*:\s*"look around"', re.IGNORECASE)


def _is_look_around_claude(text: str) -> bool:
    return bool(LOOK_AROUND_RE.search(text[:1000]))
def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _recent_files(paths: list[Path], limit: int) -> list[tuple[Path, float]]:
    with_mtime = [(p, _safe_mtime(p)) for p in paths if p.is_file()]
    with_mtime.sort(key=lambda item: item[1], reverse=True)
    return with_mtime[:limit]


def _matching_known_uuid(text_low: str, stem_low: str, known_uuids: dict[str, str]) -> str | None:
    for uid in known_uuids:
        if uid in text_low or stem_low == uid:
            return uid
    return None


def _is_handoff_claude_match(text_low: str, stem_low: str, task_id8: str, known_uuids: dict[str, str]) -> bool:
    if task_id8 not in text_low:
        return False
    if "orca orchestration send" in text_low or "handoff" in text_low or "hand-to-team" in text_low:
        return True
    for uid, role in known_uuids.items():
        if role == "handoff" and (uid in text_low or stem_low == uid):
            return True
    return False


def discover_sessions(
    task_id8: str,
    *,
    cos_session: str | None = None,
    session_args: list[str] | None = None,
    claude_root: Path | None = None,
    agy_root: Path | None = None,
    codex_root: Path | None = None,
) -> list[DiscoveredFile]:
    c_root = CLAUDE_PROJECTS_ROOT if claude_root is None else claude_root
    a_root = AGY_SESSIONS_ROOT if agy_root is None else agy_root
    x_root = CODEX_SESSIONS_ROOT if codex_root is None else codex_root

    explicit_map, _ = _parse_session_args(session_args or [])
    known_uuids: dict[str, str] = dict(explicit_map)
    cos_low = cos_session.strip().lower() if cos_session else ""
    if cos_low:
        known_uuids.setdefault(cos_low, "cos")

    seen_paths: set[Path] = set()
    discovered: list[DiscoveredFile] = []

    def add_match(path: Path, runtime: str, role: str, sid: str, mtime: float) -> None:
        resolved = path.resolve()
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        discovered.append(
            DiscoveredFile(path=path, runtime=runtime, role=role, session_id=sid, mtime=mtime)
        )

    # 1. Scan CoS Claude folder first so we can auto-extract worker/handoff session IDs.
    cos_dir = c_root / "-Users-vyductan--orca-bots-cos"
    cos_candidates: list[tuple[Path, float, str]] = []
    if cos_dir.is_dir():
        for p, mtime in _recent_files(list(cos_dir.glob("*.jsonl")), MAX_SCAN_CLAUDE):
            text = p.read_text(errors="replace")
            if _is_look_around_claude(text):
                continue
            if task_id8 in text.lower():
                cos_candidates.append((p, mtime, text))

    if cos_candidates:
        if cos_low:
            pinned = [c for c in cos_candidates if cos_low in c[2].lower() or c[0].stem.lower() == cos_low]
            if pinned:
                cos_candidates = pinned
        elif explicit_map:
            hinted = [
                c
                for c in cos_candidates
                if any(uid in c[2].lower() for uid in explicit_map)
            ]
            if hinted:
                cos_candidates = hinted
        cos_paths = [c[0] for c in cos_candidates[:MAX_WORKER_MATCHES]]
        extracted = _extract_cos_participants(cos_paths, task_id8, cos_low or None)
        for uid, role in extracted.items():
            known_uuids.setdefault(uid, role)
        for p, mtime, _ in cos_candidates[:MAX_WORKER_MATCHES]:
            add_match(p, "claude", "cos", cos_low or p.stem, mtime)

    # 2. Scan other explicit Claude project directories (never list CLAUDE_PROJECTS_ROOT itself).
    for subdir, role in CLAUDE_PROJECT_ROLES:
        if role == "cos":
            continue
        pdir = c_root / subdir
        if not pdir.is_dir():
            continue
        matches: list[tuple[Path, float, str]] = []
        for p, mtime in _recent_files(list(pdir.glob("*.jsonl")), MAX_SCAN_CLAUDE):
            text = p.read_text(errors="replace")
            text_low = text.lower()
            if task_id8 not in text_low:
                continue
            if role == "handoff" and not _is_handoff_claude_match(text_low, p.stem.lower(), task_id8, known_uuids):
                continue
            if _is_retro_text(text):
                continue
            matches.append((p, mtime, text_low))

        if not matches:
            continue

        if role != "handoff" and cos_low:
            pinned = [m for m in matches if cos_low in m[2]]
            if pinned:
                matches = pinned
        if explicit_map:
            role_uids = [u for u, r in explicit_map.items() if r == role]
            if role_uids:
                uid_pinned = [m for m in matches if any(u in m[2] or m[0].stem.lower() == u for u in role_uids)]
                if uid_pinned:
                    matches = uid_pinned

        for p, mtime, text_low in matches[:MAX_WORKER_MATCHES]:
            matched_uid = _matching_known_uuid(text_low, p.stem.lower(), known_uuids)
            add_match(p, "claude", role, matched_uid or p.stem, mtime)

    # 3. Antigravity: exact sha256(uuid)[:32] lookups for all known UUIDs first.
    if a_root.is_dir():
        for uid, role in known_uuids.items():
            hashed = hashlib.sha256(uid.lower().encode("utf-8")).hexdigest()[:32]
            brain_dir = a_root / hashed / "brain"
            if not brain_dir.is_dir():
                continue
            for tpath in sorted(brain_dir.glob("*/.system_generated/logs/transcript.jsonl")):
                resolved = tpath.resolve()
                if resolved in seen_paths or not tpath.is_file():
                    continue
                text = tpath.read_text(errors="replace")
                if task_id8 not in text.lower():
                    continue
                if _is_retro_text(text):
                    continue
                inferred = _infer_role_from_prompt(text)
                if inferred == "retro":
                    continue
                final_role = inferred if inferred in ("dev", "review", "qa") else role
                if final_role == "unknown":
                    final_role = inferred
                add_match(tpath, "antigravity", final_role, uid, _safe_mtime(tpath))

        # Fallback scan of recent AGY transcripts when UUID wasn't provided/extracted.
        all_agy = list(a_root.glob("*/brain/*/.system_generated/logs/transcript.jsonl"))
        for tpath, mtime in _recent_files(all_agy, MAX_SCAN_AGY):
            if tpath.resolve() in seen_paths:
                continue
            text = tpath.read_text(errors="replace")
            text_low = text.lower()
            if task_id8 not in text_low:
                continue
            if _is_retro_text(text):
                continue
            if not _agy_user_input_has_task_link(tpath, task_id8, cos_low):
                continue
            inferred = _infer_role_from_prompt(text)
            if inferred == "retro":
                continue
            add_match(tpath, "antigravity", inferred, tpath.parent.parent.parent.name, mtime)

    # 4. Codex sessions under ~/.codex/sessions.
    if x_root.is_dir():
        all_codex = list(x_root.rglob("*.jsonl"))
        for cpath, mtime in _recent_files(all_codex, MAX_SCAN_CODEX):
            if cpath.resolve() in seen_paths:
                continue
            text = cpath.read_text(errors="replace")
            text_low = text.lower()
            if task_id8 not in text_low:
                continue
            has_task_subject = f"subject: task {task_id8}" in text_low
            has_cos = bool(cos_low and cos_low in text_low)
            matched_uid = _matching_known_uuid(text_low, cpath.stem.lower(), known_uuids)
            if not (has_task_subject or has_cos or matched_uid):
                continue
            if _is_retro_text(text):
                continue
            parsed_preview = parse_codex_jsonl(cpath, role="unknown")
            opening = parsed_preview.events[0].detail if parsed_preview.events else text[:1200]
            inferred = _infer_role_from_prompt(opening)
            if inferred == "retro":
                continue
            role = known_uuids.get(matched_uid, inferred) if matched_uid else inferred
            if role == "unknown":
                role = inferred
            add_match(cpath, "codex", role, matched_uid or parsed_preview.session_id, mtime)

    discovered.sort(key=lambda d: (ROLE_ORDER.get(d.role, 7), d.mtime))
    return discovered


def parse_file_by_runtime(
    path: Path,
    runtime: str,
    role: str = "unknown",
    session_id: str = "",
    *,
    include_outputs: bool = False,
) -> ParsedSession:
    if runtime == "antigravity":
        return parse_agy_jsonl(path, role=role, session_id=session_id, include_outputs=include_outputs)
    if runtime == "codex":
        return parse_codex_jsonl(path, role=role, include_outputs=include_outputs)
    return parse_claude_jsonl(path, role=role, include_outputs=include_outputs)


def detect_runtime_for_path(
    path: Path,
    *,
    claude_root: Path | None = None,
    agy_root: Path | None = None,
    codex_root: Path | None = None,
) -> str | None:
    resolved = path.resolve()
    c_root = (CLAUDE_PROJECTS_ROOT if claude_root is None else claude_root).resolve()
    a_root = (AGY_SESSIONS_ROOT if agy_root is None else agy_root).resolve()
    x_root = (CODEX_SESSIONS_ROOT if codex_root is None else codex_root).resolve()

    if _is_within(resolved, a_root):
        return "antigravity"
    if _is_within(resolved, x_root):
        return "codex"
    for subdir, _ in CLAUDE_PROJECT_ROLES:
        if _is_within(resolved, c_root / subdir):
            return "claude"
    return None


def _is_within(target: Path, root: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def _window_events(
    events: list[SessionEvent],
    task_id8: str,
    max_steps: int,
) -> tuple[list[SessionEvent], list[SessionEvent], str | None]:
    total = len(events)
    if total <= max_steps:
        errors = [e for e in events if e.is_error]
        return events, errors, None

    hits = [
        i
        for i, e in enumerate(events)
        if task_id8 in (e.summary + "\n" + e.detail).lower()
    ]
    if hits:
        win_start = max(0, hits[0] - 15)
        win_end = min(total, hits[-1] + 15)
        errors = [e for e in events[win_start:win_end] if e.is_error]
        if win_end - win_start > max_steps:
            win_start = win_end - max_steps
        shown = events[win_start:win_end]
        note = (
            f"(windowed to steps {shown[0].idx}..{shown[-1].idx} of {total}; "
            f"use --inspect {{path}} --steps A:B for more)"
        )
        return shown, errors, note

    win_start = max(0, total - max_steps)
    shown = events[win_start:]
    errors = [e for e in shown if e.is_error]
    note = (
        f"(windowed to last {len(shown)} steps {shown[0].idx}..{shown[-1].idx} of {total}; "
        f"use --inspect {{path}} --steps A:B for more)"
    )
    return shown, errors, note


def format_session_summary(
    session: ParsedSession,
    task_id8: str,
    *,
    errors_only: bool = False,
    max_steps: int = 80,
) -> str:
    shown, errors, win_note = _window_events(session.events, task_id8, max_steps)
    model_str = session.model or "unknown"
    lines = [
        f"## [{session.role}] {session.runtime} | session={session.session_id} | model={model_str} | events={len(session.events)}",
        f"Path: {session.path}",
    ]
    if session.title:
        lines.append(f"Title: {_one_line(session.title, 120)}")
    if win_note:
        lines.append(win_note.format(path=session.path))

    lines.append("### Errors & Refusals")
    if errors:
        for ev in errors:
            detail_line = _one_line(ev.detail or ev.summary, 300)
            lines.append(f"- [{ev.idx}] ({ev.ts}) {ev.kind}: {detail_line}")
    else:
        lines.append("- None")

    if not errors_only:
        lines.append("### Timeline")
        for ev in shown:
            tag = f"{ev.kind}!" if ev.is_error else ev.kind
            lines.append(f"- [{ev.idx}] ({ev.ts}) {tag}: {ev.summary}")
    lines.append("")
    return "\n".join(lines)


def _parse_steps_slice(raw: str | None) -> tuple[int, int]:
    if not raw:
        return 0, 30
    text = raw.strip()
    if ":" in text:
        left, right = text.split(":", 1)
        start = int(left) if left.strip() else 0
        end = int(right) if right.strip() else start + 30
        if start < 0 or end < start:
            raise ValueError(f"invalid --steps range: {raw}")
        return start, end
    idx = int(text)
    if idx < 0:
        raise ValueError(f"invalid --steps index: {raw}")
    return idx, idx + 1


def format_inspect_output(
    session: ParsedSession,
    start: int,
    end: int,
    max_chars: int,
) -> str:
    slice_events = session.events[start:end]
    lines = [
        f"Inspect: {session.path} (runtime={session.runtime}, model={session.model or 'unknown'}, total_events={len(session.events)}, slice={start}:{end})",
        "",
    ]
    for ev in slice_events:
        header = f"--- [{ev.idx}] ({ev.ts}) {'ERROR' if ev.is_error else ev.kind} ---"
        lines.append(header)
        lines.append(f"Summary: {ev.summary}")
        if ev.detail:
            detail = scrub_secrets(ev.detail)
            if len(detail) > max_chars:
                detail = detail[:max_chars] + f"\n... [truncated {len(detail) - max_chars} chars]"
            lines.append(detail)
        lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect session transcripts for a vyductan task.")
    parser.add_argument("--task", help="Task UUID or 8-char hex prefix")
    parser.add_argument("--cos-session", help="CoS orca_session_id UUID")
    parser.add_argument(
        "--session",
        action="append",
        default=[],
        help="Explicit role=uuid (or bare uuid) participating in this run",
    )
    parser.add_argument(
        "--errors-only",
        action="store_true",
        help="Show only session metadata and errors/refusals",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=80,
        help="Max timeline steps shown per session (default: 80)",
    )
    parser.add_argument("--inspect", help="Inspect detailed events from a specific transcript path")
    parser.add_argument("--steps", help="Step slice start:end or index for --inspect (default: 0:30)")
    parser.add_argument(
        "--max-chars",
        type=int,
        default=2000,
        help="Max detail chars per event in --inspect mode (default: 2000)",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    claude_root: Path | None = None,
    agy_root: Path | None = None,
    codex_root: Path | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.inspect:
        target = Path(args.inspect).expanduser()
        runtime = detect_runtime_for_path(
            target, claude_root=claude_root, agy_root=agy_root, codex_root=codex_root
        )
        if runtime is None:
            print(
                f"Refused: {args.inspect} is outside allowed session log directories.",
                file=sys.stderr,
            )
            return 2
        if not target.is_file():
            print(f"Not found: {target}", file=sys.stderr)
            return 2
        try:
            start, end = _parse_steps_slice(args.steps)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        parsed = parse_file_by_runtime(target, runtime, include_outputs=True)
        print(format_inspect_output(parsed, start, end, args.max_chars))
        return 0

    if not args.task:
        print("Error: --task <id8-or-uuid> is required unless --inspect is used.", file=sys.stderr)
        return 2
    task_id8 = normalize_task_id8(args.task)
    if task_id8 is None:
        print(f"Error: invalid task id {args.task!r} (expected 8 hex chars or UUID).", file=sys.stderr)
        return 2

    matches = discover_sessions(
        task_id8,
        cos_session=args.cos_session,
        session_args=args.session,
        claude_root=claude_root,
        agy_root=agy_root,
        codex_root=codex_root,
    )

    if not matches:
        print(f"No session logs found for task {task_id8}.")
        return 0

    print(
        f"# Session Context for Task {task_id8} ({len(matches)} session(s), generated {datetime.now().strftime('%Y-%m-%d %H:%M')})\n"
    )
    for item in matches:
        parsed = parse_file_by_runtime(
            item.path, item.runtime, role=item.role, session_id=item.session_id
        )
        print(
            format_session_summary(
                parsed,
                task_id8,
                errors_only=args.errors_only,
                max_steps=max(1, args.max_steps),
            )
        )
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sys.exit(main())
