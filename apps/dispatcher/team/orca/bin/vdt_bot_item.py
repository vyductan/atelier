#!/usr/bin/env python3
"""Strict JSON-stdin wrapper around `orca bot item` for CoS on Orca.

Reads a single JSON object from stdin, validates every field against a strict
schema/allowlist (no remote environments/pairing codes, no cross-bot `--for` /
`--chat` / `reassign`, no local `--file` attachments, no leading `-` flags on
single-line options), writes multi-line markdown fields into `0600` temporary
files passed via `--*-file`, strips remote pairing environment variables so Orca
always talks to the local runtime, and runs `orca bot item ...` with `shell=False`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Mapping

MAX_PAYLOAD_BYTES = 65536
MAX_TEXT_LEN = 12000
MAX_SHORT_LEN = 200
MAX_LINKS = 10
MAX_QUESTIONS = 5
MAX_OPTIONS = 8

VALID_STATUSES = frozenset(
    {"planned", "in-progress", "waiting", "needs-you", "done", "canceled"}
)
ADD_STATUSES = frozenset({"planned", "in-progress"})
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}\Z")
SAFE_LINK_RE = re.compile(
    r"^(?:https://[^\s\x00-\x1f\x7f]{1,500}|pr:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]{1,7})\Z"
)
ORCA_BIN_CANDIDATES = (
    "/usr/local/bin/orca",
    "/Applications/Orca.app/Contents/Resources/bin/orca",
)
STRIPPED_ENV_VARS = ("ORCA_PAIRING_CODE", "ORCA_REMOTE_PAIRING", "ORCA_ENVIRONMENT")

LIST_KEYS = frozenset({"action", "status", "all", "here", "link", "limit", "json"})
SHOW_KEYS = frozenset({"action", "id", "after", "json"})
ADD_KEYS = frozenset(
    {"action", "title", "description", "done_means", "status", "links", "json"}
)
SET_MUTATION_KEYS = frozenset(
    {
        "title",
        "description",
        "done_means",
        "status",
        "comment",
        "questions",
        "note",
        "reason",
        "force",
    }
)
SET_KEYS = frozenset({"action", "id", "expected_version", "json"}) | SET_MUTATION_KEYS
QUESTION_KEYS = frozenset({"ask", "options", "recommended", "multi"})
COMMENT_KEYS = frozenset({"action", "id", "text", "json"})
LINK_KEYS = frozenset({"action", "id", "links", "json"})
DONE_KEYS = frozenset({"action", "id", "note", "reason", "force", "json"})
CANCEL_KEYS = frozenset({"action", "id", "reason", "force", "json"})


def _check_keys(payload: dict, allowed: frozenset[str], action: str) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(f"{action}: unsupported field(s): {', '.join(unknown)}")


def _require_id(value: object, field: str = "id") -> str:
    if isinstance(value, bool):
        raise ValueError(f"{field}: must be an item id, not a boolean")
    if isinstance(value, int):
        if value < 1:
            raise ValueError(f"{field}: numeric id must be >= 1")
        return str(value)
    if isinstance(value, str) and SAFE_ID_RE.match(value):
        return value
    raise ValueError(f"{field}: invalid item id")


def _require_short_text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: must be a string")
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError(f"{field}: must be single-line without newlines")
    text = value.strip()
    if not text or len(text) > MAX_SHORT_LEN:
        raise ValueError(f"{field}: length must be 1..{MAX_SHORT_LEN}")
    if text.startswith("-"):
        raise ValueError(f"{field}: must not start with '-'")
    return text


def _require_long_text(
    value: object, field: str, *, allow_empty: bool = False
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: must be a string")
    if "\x00" in value:
        raise ValueError(f"{field}: null byte is not allowed")
    if len(value) > MAX_TEXT_LEN:
        raise ValueError(f"{field}: exceeds {MAX_TEXT_LEN} characters")
    if not allow_empty and not value.strip():
        raise ValueError(f"{field}: must not be empty")
    return value


def _validate_link(value: object) -> str:
    if not isinstance(value, str) or not SAFE_LINK_RE.match(value):
        raise ValueError(
            "link: only https:// URLs or pr:owner/repo#N references are allowed"
        )
    return value


def _validate_links(value: object, *, min_count: int = 0) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("links: must be a list")
    if len(value) < min_count or len(value) > MAX_LINKS:
        raise ValueError(f"links: count must be {min_count}..{MAX_LINKS}")
    return [_validate_link(item) for item in value]


def _validate_bool(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field}: must be a boolean")
    return value


def _validate_pos_int(
    value: object, field: str, min_val: int = 1, max_val: int | None = None
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: must be an integer")
    if value < min_val or (max_val is not None and value > max_val):
        bound = f"{min_val}..{max_val}" if max_val is not None else f">= {min_val}"
        raise ValueError(f"{field}: must be {bound}")
    return value


def _write_temp_text(tmp_dir: Path, name: str, content: str) -> str:
    path = tmp_dir / name
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    return str(path)


def _append_json_flag(args: list[str], payload: dict) -> None:
    if "json" in payload and _validate_bool(payload["json"], "json"):
        args.append("--json")


def _build_list(payload: dict) -> list[str]:
    _check_keys(payload, LIST_KEYS, "list")
    args = ["list"]
    if "status" in payload:
        raw_status = payload["status"]
        if isinstance(raw_status, str):
            statuses = [raw_status]
        elif isinstance(raw_status, list) and raw_status:
            statuses = raw_status
        else:
            raise ValueError("list: status must be a non-empty string or list")
        validated: list[str] = []
        for s in statuses:
            if not isinstance(s, str) or s not in VALID_STATUSES:
                raise ValueError(f"list: invalid status {s!r}")
            validated.append(s)
        args.extend(["--status", ",".join(validated)])
    if "all" in payload and _validate_bool(payload["all"], "all"):
        args.append("--all")
    if "here" in payload and _validate_bool(payload["here"], "here"):
        args.append("--here")
    if "link" in payload:
        args.extend(["--link", _validate_link(payload["link"])])
    if "limit" in payload:
        limit = _validate_pos_int(payload["limit"], "limit", min_val=1, max_val=100)
        args.extend(["--limit", str(limit)])
    _append_json_flag(args, payload)
    return args


def _build_show(payload: dict) -> list[str]:
    _check_keys(payload, SHOW_KEYS, "show")
    if "id" not in payload:
        raise ValueError("show: missing required field 'id'")
    args = ["show", _require_id(payload["id"], "id")]
    if "after" in payload:
        after = payload["after"]
        if not isinstance(after, str) or not SAFE_ID_RE.match(after):
            raise ValueError("show: invalid 'after' cursor")
        args.extend(["--after", after])
    _append_json_flag(args, payload)
    return args


def _build_add(payload: dict, tmp_dir: Path) -> list[str]:
    _check_keys(payload, ADD_KEYS, "add")
    if "title" not in payload:
        raise ValueError("add: missing required field 'title'")
    args = ["add", "--title", _require_short_text(payload["title"], "title")]
    if "description" in payload:
        text = _require_long_text(payload["description"], "description")
        args.extend(["--description-file", _write_temp_text(tmp_dir, "description.txt", text)])
    if "done_means" in payload:
        text = _require_long_text(payload["done_means"], "done_means")
        args.extend(["--done-means-file", _write_temp_text(tmp_dir, "done_means.txt", text)])
    if "status" in payload:
        status = payload["status"]
        if not isinstance(status, str) or status not in ADD_STATUSES:
            raise ValueError("add: status must be 'planned' or 'in-progress'")
        args.extend(["--status", status])
    if "links" in payload:
        for link in _validate_links(payload["links"], min_count=0):
            args.extend(["--link", link])
    _append_json_flag(args, payload)
    return args


def _build_questions(raw_questions: object) -> list[str]:
    if not isinstance(raw_questions, list) or not (1 <= len(raw_questions) <= MAX_QUESTIONS):
        raise ValueError(f"set: questions must be a list of 1..{MAX_QUESTIONS} item(s)")
    out: list[str] = []
    for idx, q in enumerate(raw_questions):
        if not isinstance(q, dict):
            raise ValueError(f"set: questions[{idx}] must be an object")
        _check_keys(q, QUESTION_KEYS, f"questions[{idx}]")
        if "ask" not in q:
            raise ValueError(f"set: questions[{idx}] missing 'ask'")
        out.extend(["--ask", _require_short_text(q["ask"], f"questions[{idx}].ask")])
        options: list[str] = []
        if "options" in q:
            raw_opts = q["options"]
            if not isinstance(raw_opts, list) or len(raw_opts) > MAX_OPTIONS:
                raise ValueError(
                    f"set: questions[{idx}].options must have at most {MAX_OPTIONS} items"
                )
            for opt_i, opt in enumerate(raw_opts):
                opt_text = _require_short_text(opt, f"questions[{idx}].options[{opt_i}]")
                options.append(opt_text)
                out.extend(["--option", opt_text])
        if "recommended" in q:
            if not options:
                raise ValueError(
                    f"set: questions[{idx}].recommended requires non-empty options"
                )
            rec = _validate_pos_int(
                q["recommended"],
                f"questions[{idx}].recommended",
                min_val=1,
                max_val=len(options),
            )
            out.extend(["--recommended", str(rec)])
        if "multi" in q and _validate_bool(q["multi"], f"questions[{idx}].multi"):
            if not options:
                raise ValueError(
                    f"set: questions[{idx}].multi requires non-empty options"
                )
            out.append("--multi")
    return out


def _build_set(payload: dict, tmp_dir: Path) -> list[str]:
    _check_keys(payload, SET_KEYS, "set")
    if "id" not in payload:
        raise ValueError("set: missing required field 'id'")
    if not any(k in payload for k in SET_MUTATION_KEYS):
        raise ValueError("set: requires at least one mutation field")
    args = ["set", _require_id(payload["id"], "id")]
    if "expected_version" in payload:
        ver = _validate_pos_int(payload["expected_version"], "expected_version", min_val=1)
        args.extend(["--expected-version", str(ver)])
    if "title" in payload:
        args.extend(["--title", _require_short_text(payload["title"], "title")])
    if "description" in payload:
        desc = _require_long_text(
            payload["description"], "description", allow_empty=True
        )
        args.extend(["--description-file", _write_temp_text(tmp_dir, "description.txt", desc)])
    if "done_means" in payload:
        dm = _require_long_text(payload["done_means"], "done_means")
        args.extend(["--done-means-file", _write_temp_text(tmp_dir, "done_means.txt", dm)])
    if "status" in payload:
        status = payload["status"]
        if not isinstance(status, str) or status not in VALID_STATUSES:
            raise ValueError(f"set: invalid status {status!r}")
        args.extend(["--status", status])
    if "comment" in payload:
        comment = _require_long_text(payload["comment"], "comment")
        args.extend(["--comment-file", _write_temp_text(tmp_dir, "comment.txt", comment)])
    if "questions" in payload:
        args.extend(_build_questions(payload["questions"]))
    if "note" in payload:
        note = _require_long_text(payload["note"], "note")
        args.extend(["--note-file", _write_temp_text(tmp_dir, "note.txt", note)])
    if "reason" in payload:
        reason = _require_long_text(payload["reason"], "reason")
        args.extend(["--reason-file", _write_temp_text(tmp_dir, "reason.txt", reason)])
    if "force" in payload and _validate_bool(payload["force"], "force"):
        args.append("--force")
    _append_json_flag(args, payload)
    return args


def _build_comment(payload: dict, tmp_dir: Path) -> list[str]:
    _check_keys(payload, COMMENT_KEYS, "comment")
    if "id" not in payload or "text" not in payload:
        raise ValueError("comment: requires 'id' and 'text'")
    args = ["comment", _require_id(payload["id"], "id")]
    text = _require_long_text(payload["text"], "text")
    args.extend(["--text-file", _write_temp_text(tmp_dir, "comment.txt", text)])
    _append_json_flag(args, payload)
    return args


def _build_link(payload: dict) -> list[str]:
    _check_keys(payload, LINK_KEYS, "link")
    if "id" not in payload or "links" not in payload:
        raise ValueError("link: requires 'id' and 'links'")
    args = ["link", _require_id(payload["id"], "id")]
    args.extend(_validate_links(payload["links"], min_count=1))
    _append_json_flag(args, payload)
    return args


def _build_done(payload: dict, tmp_dir: Path) -> list[str]:
    _check_keys(payload, DONE_KEYS, "done")
    if "id" not in payload:
        raise ValueError("done: missing required field 'id'")
    args = ["done", _require_id(payload["id"], "id")]
    if "note" in payload:
        note = _require_long_text(payload["note"], "note")
        args.extend(["--note-file", _write_temp_text(tmp_dir, "note.txt", note)])
    if "reason" in payload:
        reason = _require_long_text(payload["reason"], "reason")
        args.extend(["--reason-file", _write_temp_text(tmp_dir, "reason.txt", reason)])
    if "force" in payload and _validate_bool(payload["force"], "force"):
        args.append("--force")
    _append_json_flag(args, payload)
    return args


def _build_cancel(payload: dict, tmp_dir: Path) -> list[str]:
    _check_keys(payload, CANCEL_KEYS, "cancel")
    if "id" not in payload or "reason" not in payload:
        raise ValueError("cancel: requires 'id' and 'reason'")
    args = ["cancel", _require_id(payload["id"], "id")]
    reason = _require_long_text(payload["reason"], "reason")
    args.extend(["--reason-file", _write_temp_text(tmp_dir, "reason.txt", reason)])
    if "force" in payload and _validate_bool(payload["force"], "force"):
        args.append("--force")
    _append_json_flag(args, payload)
    return args


def build_command(payload: dict, tmp_dir: Path) -> list[str]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    action = payload.get("action")
    if action == "list":
        return _build_list(payload)
    if action == "show":
        return _build_show(payload)
    if action == "add":
        return _build_add(payload, tmp_dir)
    if action == "set":
        return _build_set(payload, tmp_dir)
    if action == "comment":
        return _build_comment(payload, tmp_dir)
    if action == "link":
        return _build_link(payload)
    if action == "done":
        return _build_done(payload, tmp_dir)
    if action == "cancel":
        return _build_cancel(payload, tmp_dir)
    raise ValueError(f"unsupported action: {action!r}")


def resolve_orca_bin() -> str:
    for candidate in ORCA_BIN_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError("orca binary not found at expected system paths")


def clean_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    for var in STRIPPED_ENV_VARS:
        env.pop(var, None)
    return env


def run_payload(raw_stdin: str, *, runner=subprocess.run, orca_bin: str | None = None) -> int:
    raw_bytes = raw_stdin.encode("utf-8")
    if len(raw_bytes) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON on stdin: {exc.msg}") from None
    binary = orca_bin or resolve_orca_bin()
    env = clean_env()
    with tempfile.TemporaryDirectory(prefix="vdt-bot-item-") as tmp:
        args = build_command(payload, Path(tmp))
        done = runner([binary, "bot", "item", *args], env=env, check=False)
        return int(done.returncode)


def main() -> int:
    raw = sys.stdin.read(MAX_PAYLOAD_BYTES + 1)
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        print(
            f"vdt-bot-item: payload exceeds {MAX_PAYLOAD_BYTES} bytes",
            file=sys.stderr,
        )
        return 2
    try:
        return run_payload(raw)
    except (ValueError, RuntimeError) as exc:
        print(f"vdt-bot-item: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
