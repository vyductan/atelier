"""Tests for team/bin/vdt-countersign.sh."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _run_countersign(tmp_path: Path, *args: str, verdict_sha: str | None = None) -> subprocess.CompletedProcess[str]:
    if shutil.which("zsh") is None:
        pytest.skip("zsh not installed")

    verdicts = tmp_path / "verdicts"
    countersigns = tmp_path / "countersign"
    verdicts.mkdir(exist_ok=True)
    if verdict_sha is not None:
        (verdicts / "agent__0123abcd.json").write_text(
            json.dumps({"branch": "agent/0123abcd", "sha": verdict_sha, "verdict": "pass"})
        )

    src = (HERE / "vdt-countersign.sh").read_text(encoding="utf-8")
    src = src.replace("V=/Users/vyductan/.vyductan-team/verdicts", f"V={verdicts}")
    src = src.replace("C=/Users/vyductan/.vyductan-team/countersign", f"C={countersigns}")
    copy = tmp_path / "vdt-countersign.sh"
    copy.write_text(src, encoding="utf-8")
    return subprocess.run(["zsh", "-f", str(copy), *args], capture_output=True, text=True, check=False)


def test_accepts_normal_punctuation_in_reason(tmp_path: Path) -> None:
    sha = "a" * 40
    reason = "additions only (+406 -0), Review approved"
    res = _run_countersign(tmp_path, "agent/0123abcd", sha, reason, verdict_sha=sha)
    assert res.returncode == 0, res.stderr
    data = json.loads((tmp_path / "countersign" / "agent__0123abcd.json").read_text(encoding="utf-8"))
    assert data["countersign"] is True
    assert data["why"] == reason


@pytest.mark.parametrize(
    "bad_reason",
    [
        "$(x) test",
        "`id` test",
        r"a\b test",
        'a"b test',
    ],
)
def test_refuses_shell_metacharacters_in_reason(tmp_path: Path, bad_reason: str) -> None:
    sha = "a" * 40
    res = _run_countersign(tmp_path, "agent/0123abcd", sha, bad_reason, verdict_sha=sha)
    assert res.returncode == 2
    assert not (tmp_path / "countersign" / "agent__0123abcd.json").exists()


def test_refuses_mismatched_review_sha(tmp_path: Path) -> None:
    res = _run_countersign(
        tmp_path,
        "agent/0123abcd",
        "b" * 40,
        "additions only (+406 -0), Review approved",
        verdict_sha="a" * 40,
    )
    assert res.returncode == 2
    assert not (tmp_path / "countersign" / "agent__0123abcd.json").exists()


def test_countersign_reason_charset_synced_with_cos_bash_gate() -> None:
    sh_text = (HERE / "vdt-countersign.sh").read_text(encoding="utf-8")
    hook_text = (HERE.parent / "orca" / "hooks" / "cos-bash-gate.py").read_text(encoding="utf-8")

    sh_match = re.search(r"!\s+\"\$3\"\s+=~\s+'\^(\[[^\]]+\])\+\$'", sh_text)
    hook_match = re.search(
        r'COUNTERSIGN_CMD\s*=\s*re\.compile\([\s\S]*?"(\[[^\]]+\])\{5,160\}"\$',
        hook_text,
    )
    assert sh_match is not None, "Could not find reason charset regex in vdt-countersign.sh"
    assert hook_match is not None, "Could not find COUNTERSIGN_CMD reason charset in cos-bash-gate.py"
    assert sh_match.group(1) == hook_match.group(1)
