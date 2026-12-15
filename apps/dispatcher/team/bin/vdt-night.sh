#!/bin/zsh -f
# Manages vyductan's night cutoff (02:00) check and sleep-coordination flag (`vyductan.json`).
#
# Usage:
#     /bin/zsh -f .../team/bin/vdt-night.sh <check|done|status>
emulate -L zsh
umask 077

if [[ $# -ne 1 ]] || [[ "$1" != (check|done|status) ]]; then
  print -u2 'usage: vdt-night.sh <check|done|status>'
  exit 2
fi

/usr/bin/python3 -I - "$1" <<'PY'
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

DEFAULT_NIGHT_DIR = Path("/Users/vyductan/.local/state/vyductan-night")


def parse_now() -> dt.datetime:
    raw = os.environ.get("VDT_NOW", "").strip()
    if raw:
        return dt.datetime.strptime(raw, "%Y-%m-%d %H:%M").astimezone()
    return dt.datetime.now().astimezone()


def night_id_for(now: dt.datetime) -> str:
    if now.hour < 12:
        return (now.date() - dt.timedelta(days=1)).isoformat()
    return now.date().isoformat()


def in_cutoff(now: dt.datetime) -> bool:
    return 2 <= now.hour < 6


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


def main() -> int:
    cmd = sys.argv[1]
    now = parse_now()
    night = night_id_for(now)
    hhmm = now.strftime("%H:%M")

    raw_dir = os.environ.get("VDT_NIGHT_DIR", "").strip()
    night_dir = Path(raw_dir) if raw_dir else DEFAULT_NIGHT_DIR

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
        if night_dir.is_symlink() or (night_dir.exists() and not night_dir.is_dir()):
            print(f"refused invalid night dir: {night_dir}", file=sys.stderr)
            return 2
        night_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(night_dir, 0o700)

        target = night_dir / "vyductan.json"
        if target.is_symlink() or (target.exists() and not target.is_file()):
            print(f"refused invalid flag path: {target}", file=sys.stderr)
            return 2

        reason = "cos-cutoff-02:00" if in_cutoff(now) else "cos-done"
        payload = {
            "night": night,
            "done": True,
            "at": now.isoformat(timespec="seconds"),
            "reason": reason,
        }
        tmp = night_dir / f"vyductan.json.tmp.{os.getpid()}"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)

        bl3q_ok, _ = read_flag(night_dir / "bl3q.json", night)
        bl3q_str = "true" if bl3q_ok else "false"
        print(f"night {night}: vyductan=true ({reason}), bl3q={bl3q_str}")
        return 0

    if cmd == "status":
        v_ok, v_reason = read_flag(night_dir / "vyductan.json", night)
        b_ok, b_reason = read_flag(night_dir / "bl3q.json", night)
        v_str = "true" if v_ok else "false"
        b_str = "true" if b_ok else "false"
        print(f"night {night}: vyductan={v_str}({v_reason}) bl3q={b_str}({b_reason})")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
PY
