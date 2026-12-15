"""Tests for team/bin/vdt-night.sh."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "vdt-night.sh"


def _run(arg: str, night_dir: Path, now: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "VDT_NIGHT_DIR": str(night_dir),
    }
    if now is not None:
        env["VDT_NOW"] = now
    else:
        env.pop("VDT_NOW", None)
    args = ["/bin/zsh", "-f", str(SCRIPT)]
    if arg:
        args.append(arg)
    return subprocess.run(args, env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    ("now", "expected_night"),
    [
        ("2026-12-14 20:30", "2026-12-14"),
        ("2026-12-15 01:59", "2026-12-14"),
        ("2026-12-15 06:00", "2026-12-14"),
    ],
)
def test_check_before_cutoff_or_at_morning_boundary(tmp_path: Path, now: str, expected_night: str) -> None:
    res = _run("check", tmp_path / "night", now=now)
    assert res.returncode == 0
    assert res.stdout.startswith("OK:")
    assert f"night {expected_night}" in res.stdout


@pytest.mark.parametrize(
    ("now", "expected_night"),
    [
        ("2026-12-15 02:00", "2026-12-14"),
        ("2026-12-15 03:45", "2026-12-14"),
        ("2026-12-15 05:59", "2026-12-14"),
    ],
)
def test_check_during_cutoff_window(tmp_path: Path, now: str, expected_night: str) -> None:
    res = _run("check", tmp_path / "night", now=now)
    assert res.returncode == 0
    assert res.stdout.startswith("STOP_CUTOFF:")
    assert f"night {expected_night}" in res.stdout


def test_done_writes_vyductan_flag_and_reads_bl3q_state(tmp_path: Path) -> None:
    night_dir = tmp_path / "night"
    res = _run("done", night_dir, now="2026-12-14 21:15")
    assert res.returncode == 0
    assert "night 2026-12-14: vyductan=true (cos-done), bl3q=false" in res.stdout

    data = json.loads((night_dir / "vyductan.json").read_text(encoding="utf-8"))
    assert data["night"] == "2026-12-14"
    assert data["done"] is True
    assert data["reason"] == "cos-done"

    (night_dir / "bl3q.json").write_text(
        json.dumps({"night": "2026-12-14", "done": True, "reason": "bl3q-quiet"}),
        encoding="utf-8",
    )
    res2 = _run("done", night_dir, now="2026-12-15 02:05")
    assert res2.returncode == 0
    assert "night 2026-12-14: vyductan=true (cos-cutoff-02:00), bl3q=true" in res2.stdout
    data2 = json.loads((night_dir / "vyductan.json").read_text(encoding="utf-8"))
    assert data2["reason"] == "cos-cutoff-02:00"


def test_done_treats_stale_bl3q_flag_as_false(tmp_path: Path) -> None:
    night_dir = tmp_path / "night"
    night_dir.mkdir()
    (night_dir / "bl3q.json").write_text(
        json.dumps({"night": "2026-12-13", "done": True, "reason": "bl3q-quiet"}),
        encoding="utf-8",
    )
    res = _run("done", night_dir, now="2026-12-14 23:50")
    assert res.returncode == 0
    assert "bl3q=false" in res.stdout


def test_status_reports_flags_without_modifying_files(tmp_path: Path) -> None:
    night_dir = tmp_path / "night"
    res = _run("status", night_dir, now="2026-12-15 00:30")
    assert res.returncode == 0
    assert "night 2026-12-14: vyductan=false(missing) bl3q=false(missing)" in res.stdout
    assert not night_dir.exists()


def test_refuses_symlinks_for_dir_or_flag_file(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link-dir"
    link_dir.symlink_to(real_dir)
    res_dir = _run("done", link_dir, now="2026-12-14 22:00")
    assert res_dir.returncode != 0

    night_dir = tmp_path / "night"
    night_dir.mkdir()
    target_file = tmp_path / "outside.json"
    target_file.write_text("{}")
    (night_dir / "vyductan.json").symlink_to(target_file)
    res_file = _run("done", night_dir, now="2026-12-14 22:00")
    assert res_file.returncode != 0


def test_invalid_subcommand_exits_2(tmp_path: Path) -> None:
    res = _run("bogus", tmp_path / "night")
    assert res.returncode == 2
    res_empty = _run("", tmp_path / "night")
    assert res_empty.returncode == 2
