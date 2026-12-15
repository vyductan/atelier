#!/usr/bin/env python3
"""Shared night cutoff (02:00) and dual sleep-flag helpers for vyductan dispatcher."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

DEFAULT_NIGHT_DIR = Path.home() / ".local" / "state" / "vyductan-night"
OWNER_NIGHT_DIR = Path("/Users/vyductan/.local/state/vyductan-night")
TZ_VN = dt.timezone(dt.timedelta(hours=7))
VALID_FLAG_NAMES = frozenset({"vyductan", "bl3q"})


def parse_now(raw: str | None = None) -> dt.datetime:
    value = (os.environ.get("VDT_NOW", "") if raw is None else raw).strip()
    if value:
        return dt.datetime.strptime(value, "%Y-%m-%d %H:%M").astimezone()
    return dt.datetime.now().astimezone()


def night_id_for(now: dt.datetime) -> str:
    if now.hour < 12:
        return (now.date() - dt.timedelta(days=1)).isoformat()
    return now.date().isoformat()


def in_cutoff(now: dt.datetime) -> bool:
    return 2 <= now.hour < 6


def resolve_night_dir(
    night_dir: Path | None = None,
    *,
    default_dir: Path | None = None,
) -> Path:
    if night_dir is not None:
        return night_dir
    raw_dir = os.environ.get("VDT_NIGHT_DIR", "").strip()
    if raw_dir:
        return Path(raw_dir)
    return default_dir or DEFAULT_NIGHT_DIR


def read_flag(path: Path, night: str) -> tuple[bool, str]:
    if path.is_symlink():
        return False, "symlink"
    if not path.exists():
        return False, "missing"
    if not path.is_file():
        return False, "not-file"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "invalid"
    if not isinstance(data, dict):
        return False, "invalid"
    f_night = data.get("night")
    if f_night != night:
        return False, f"stale:{f_night}"
    reason = str(data.get("reason") or "-")
    if data.get("done") is True:
        return True, reason
    return False, reason


def write_flag(
    name: str,
    done: bool,
    reason: str,
    night_dir: Path | None = None,
    now: dt.datetime | None = None,
    *,
    default_dir: Path | None = None,
) -> dict[str, Any]:
    if name not in VALID_FLAG_NAMES:
        raise ValueError(f"invalid night flag name: {name!r}")
    cur = now or parse_now()
    target_dir = resolve_night_dir(night_dir, default_dir=default_dir)
    if target_dir.is_symlink() or (target_dir.exists() and not target_dir.is_dir()):
        raise OSError(f"refused invalid night dir: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(target_dir, 0o700)

    target = target_dir / f"{name}.json"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise OSError(f"refused invalid flag path: {target}")

    payload: dict[str, Any] = {
        "night": night_id_for(cur),
        "done": done,
        "at": cur.isoformat(timespec="seconds"),
        "reason": reason,
    }
    tmp = target_dir / f"{name}.json.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    return payload


def read_pair(
    night_dir: Path | None = None,
    now: dt.datetime | None = None,
    *,
    default_dir: Path | None = None,
) -> tuple[str, tuple[bool, str], tuple[bool, str]]:
    cur = now or parse_now()
    night = night_id_for(cur)
    target_dir = resolve_night_dir(night_dir, default_dir=default_dir)
    return (
        night,
        read_flag(target_dir / "vyductan.json", night),
        read_flag(target_dir / "bl3q.json", night),
    )


def cli(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in ("check", "done", "status"):
        print("usage: vdt-night.sh <check|done|status>", file=sys.stderr)
        return 2

    cmd = args[0]
    now = parse_now()
    night = night_id_for(now)
    hhmm = now.strftime("%H:%M")

    if cmd == "check":
        if in_cutoff(now):
            print(
                f"STOP_CUTOFF: {hhmm} >= 02:00 (night {night}) — không nhận task mới nữa; "
                "chốt báo cáo và gọi vdt-night.sh done."
            )
        else:
            print(f"OK: {hhmm} (trước 02:00, night {night}) — được nhận task mới.")
        return 0

    if cmd == "done":
        reason = "cos-cutoff-02:00" if in_cutoff(now) else "cos-done"
        try:
            write_flag("vyductan", done=True, reason=reason, now=now, default_dir=OWNER_NIGHT_DIR)
        except OSError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        _, _, (bl3q_ok, _) = read_pair(now=now, default_dir=OWNER_NIGHT_DIR)
        bl3q_str = "true" if bl3q_ok else "false"
        print(f"night {night}: vyductan=true ({reason}), bl3q={bl3q_str}")
        return 0

    _, (v_ok, v_reason), (b_ok, b_reason) = read_pair(now=now, default_dir=OWNER_NIGHT_DIR)
    v_str = "true" if v_ok else "false"
    b_str = "true" if b_ok else "false"
    print(f"night {night}: vyductan={v_str}({v_reason}) bl3q={b_str}({b_reason})")
    return 0


if __name__ == "__main__":
    sys.exit(cli())
