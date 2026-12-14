"""Unit tests for team/bin/fresh-worktree.sh and Review store alignment."""
from __future__ import annotations

import json
from pathlib import Path

TEAM = Path(__file__).resolve().parent.parent
FRESH_WORKTREE = TEAM / "bin" / "fresh-worktree.sh"
INSTALL_DEPS = TEAM / "skills" / "review" / "install-deps" / "SKILL.md"
REVIEW_SETTINGS = TEAM / "settings" / "review.json"


def test_fresh_worktree_uses_shared_team_pnpm_store() -> None:
    script = FRESH_WORKTREE.read_text()
    assert "REVIEW_PNPM=/Users/vyductan/.vyductan-team/review/pnpm" in script
    assert 'STORE_DIR="$REVIEW_PNPM/store"' in script
    assert 'pnpm_config_store_dir="$STORE_DIR"' in script
    assert '--store-dir "$STORE_DIR"' in script
    assert 'CI=1 pnpm_config_store_dir="$STORE_DIR"' in script


def test_fresh_worktree_heals_store_drift_and_removes_untracked_pnpm_store() -> None:
    script = FRESH_WORKTREE.read_text()
    assert '! /usr/bin/grep -qF "$STORE_DIR/v11" "$WT/node_modules/.modules.yaml"' in script
    assert '[[ -d "$WT/.pnpm-store" && ! -L "$WT/.pnpm-store" ]]' in script
    assert "! git ls-files --error-unmatch .pnpm-store" in script
    assert '/bin/rm -rf -- "$WT/.pnpm-store"' in script


def test_install_deps_matches_shared_store_and_forbids_worktree_store() -> None:
    doc = INSTALL_DEPS.read_text()
    assert "P=~/.vyductan-team/review/pnpm" in doc
    assert "CI=1 pnpm_config_store_dir=$P/store" in doc
    assert "--store-dir $P/store" in doc
    assert "Never point `--store-dir` or `pnpm_config_store_dir` inside `$W`" in doc


def test_review_sandbox_denies_worktree_pnpm_store_write() -> None:
    cfg = json.loads(REVIEW_SETTINGS.read_text())
    deny_write = cfg["sandbox"]["filesystem"]["denyWrite"]
    assert "~/Developer/vyductan-agent/.pnpm-store" in deny_write
