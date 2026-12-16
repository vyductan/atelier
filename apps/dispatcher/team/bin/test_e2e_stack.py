"""Static and syntax checks for e2e-stack.sh and team shell scripts."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

TEAM_DIR = Path(__file__).resolve().parent.parent
E2E_STACK = TEAM_DIR / "bin" / "e2e-stack.sh"


def test_e2e_stack_has_kiri_doctor_and_admin_env() -> None:
    text = E2E_STACK.read_text(encoding="utf-8")
    assert "/Users/vyductan/.kiri/bin" in text
    assert "kiri start" in text
    assert "orbctl start" in text
    assert "1:doctor)" in text
    assert "ADMIN_EMAIL_ADDRESS=e2e@vyductan.test" in text
    assert "LOCK_DIR=$RUN/qa.lock.d" in text
    assert "pnpm -s db:stop" in text
    assert "RAYON_NUM_THREADS=4 TOKIO_WORKER_THREADS=4" in text
    assert "AGENT_BROWSER=/Applications/Orca.app/Contents/Resources/agent-browser-darwin-arm64" in text
    assert "--remote-debugging-port=3112" in text
    assert "better-auth.session_token" in text
    assert "for p in 3100 3111 3112; do" in text


def test_e2e_stack_lease_lock_down_and_stale_reclaim(tmp_path: Path) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    run_dir = tmp_path / "run"
    src = E2E_STACK.read_text(encoding="utf-8")
    src = src.replace("RUN=/Users/vyductan/.vyductan-team/e2e-stack", f"RUN={run_dir}")
    src = src.replace("SRV=/Users/vyductan/Developer/vyductan-e2e", f"SRV={tmp_path / 'srv'}")
    src = src.replace("LOCK_WAIT_S=900", "LOCK_WAIT_S=1")
    src = src.replace("LOCK_STALE_S=1200", "LOCK_STALE_S=1")
    src = src.replace("LOCK_GRACE_S=180", "LOCK_GRACE_S=1")
    # Short-circuit right after acquire_lock so the test exercises lock behavior without Docker/git.
    marker = 'acquire_lock "${TARGET_BRANCH:-origin/main}" || exit 1'
    assert marker in src
    src = src.replace(marker, marker + '\nLOCK_HELD=0; print "e2e stack: ready"; exit 0')
    copy = tmp_path / "e2e-stack.sh"
    copy.write_text(src, encoding="utf-8")

    # 1. First acquire holds qa.lock.d
    r1 = subprocess.run(["zsh", "-f", str(copy)], capture_output=True, text=True, check=False)
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert (run_dir / "qa.lock.d" / "meta").is_file()

    # 2. Second concurrent acquire immediately fails on timeout when fresh
    r2 = subprocess.run(["zsh", "-f", str(copy), "branch", "agent/0123abcd", "a" * 40], capture_output=True, text=True, check=False)
    assert r2.returncode == 1
    assert "e2e stack busy (origin/main)" in r2.stdout + r2.stderr

    # 3. Stale lock (epoch older than LOCK_STALE_S=1) is reclaimed
    (run_dir / "qa.lock.d" / "meta").write_text("owner=crashed-qa\nepoch=100\n", encoding="utf-8")
    r3 = subprocess.run(["zsh", "-f", str(copy), "branch", "agent/0123abcd", "a" * 40], capture_output=True, text=True, check=False)
    assert r3.returncode == 0, r3.stdout + r3.stderr
    assert "reclaimed stale e2e lock (crashed-qa)" in r3.stdout
    assert "owner=agent/0123abcd" in (run_dir / "qa.lock.d" / "meta").read_text(encoding="utf-8")

    # 4. `down` removes qa.lock.d
    r_doc = subprocess.run(["zsh", "-f", str(copy), "doctor"], capture_output=True, text=True, check=False)
    assert "INFO: e2e lock held (agent/0123abcd)" in r_doc.stdout
    r_down = subprocess.run(["zsh", "-f", str(copy), "down"], capture_output=True, text=True, check=False)
    assert r_down.returncode == 0
    assert not (run_dir / "qa.lock.d").exists()


def test_e2e_stack_down_stops_only_srv_e2e_db(tmp_path: Path) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    run_dir = tmp_path / "run"
    srv_dir = tmp_path / "srv"
    e2e_dir = srv_dir / "apps" / "e2e"
    e2e_dir.mkdir(parents=True)
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    calls_log = tmp_path / "pnpm-calls.log"

    (fake_bin / "docker").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (fake_bin / "lsof").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (fake_bin / "pkill").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (fake_bin / "pnpm").write_text(
        f'#!/bin/sh\nprintf "%s|%s\\n" "$PWD" "$*" >> "{calls_log}"\n',
        encoding="utf-8",
    )
    for shim in ("docker", "lsof", "pkill", "pnpm"):
        (fake_bin / shim).chmod(0o755)

    src = E2E_STACK.read_text(encoding="utf-8")
    src = src.replace(
        "export PATH=/Users/vyductan/.kiri/bin:/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        f"export PATH={fake_bin}:/usr/bin:/bin",
    )
    src = src.replace("RUN=/Users/vyductan/.vyductan-team/e2e-stack", f"RUN={run_dir}")
    src = src.replace("SRV=/Users/vyductan/Developer/vyductan-e2e", f"SRV={srv_dir}")
    copy = tmp_path / "e2e-stack.sh"
    copy.write_text(src, encoding="utf-8")

    res = subprocess.run(["zsh", "-f", str(copy), "down"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "e2e stack: stopped" in res.stdout
    assert calls_log.read_text(encoding="utf-8").splitlines() == [f"{e2e_dir.resolve()}|-s db:stop"]


def test_team_shell_scripts_syntax() -> None:
    bash_script = TEAM_DIR / "bin" / "check-team.sh"
    res = subprocess.run(["bash", "-n", str(bash_script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    for sh in sorted(list((TEAM_DIR / "bin").glob("*.sh")) + list((TEAM_DIR / "orca" / "bin").glob("*.sh"))):
        if sh == bash_script:
            continue
        r = subprocess.run(["zsh", "-n", str(sh)], capture_output=True, text=True)
        assert r.returncode == 0, f"{sh.name}: {r.stderr}"
