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
    assert "ADMIN_EMAIL_ADDRESS=" in text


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
