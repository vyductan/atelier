#!/usr/bin/env python3
"""Multi-repo registry loader, allowlist checks, and CLI helper for the vyductan bot team."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Pattern

DEFAULT_REPO = "vyductan.dev"
REPOS_FILE = Path(__file__).resolve().parent.parent / "repos.json"

REPO_SLUG_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}\Z")
REF_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}\Z")
GH_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z")

FORBIDDEN_SLUGS = frozenset({"atelier", "scripts"})
VALID_SHIP_MODES = frozenset({"github-pr-vercel", "github-pr", "local-merge", "supabase-migrate"})
VALID_QA_MODES = frozenset({"vyductan-e2e", "check-only"})

UNIVERSAL_FORBIDDEN_RE = re.compile(
    r"(^|/)\.env"
    r"|(^|/)\.(claude|git|github)(/|$)"
    r"|(^|/)[^/]*\.config\.[a-z]+$"
    r"|(^|/)tsconfig[^/]*\.json$"
    r"|(^|/)package\.json$"
    r"|(^|/)pnpm-lock\.yaml$"
    r"|(^|/)pnpm-workspace\.yaml$"
    r"|(^|/)cargo\.toml$"
    r"|(^|/)cargo\.lock$"
    r"|(^|/)\.pnpmfile\.cjs$"
    r"|(^|/)vercel\.ts$"
    r"|(^|/)\.vercelignore$",
    re.IGNORECASE,
)
MIGRATIONS_DIR_RE = re.compile(r"(^|/)migrations(/|$)", re.IGNORECASE)

_GIT_BIN = "/usr/bin/git" if os.path.exists("/usr/bin/git") else "git"


@dataclass(frozen=True)
class RepoConfig:
    slug: str
    raw_path: str
    path: Path
    default_branch: str
    base_ref: str
    has_remote: bool
    gh_repo: str | None
    ship_mode: str
    qa_mode: str
    allow_prefix: tuple[str, ...]
    forbidden_regex: Pattern[str] | None
    test_file_regex: Pattern[str] | None
    pnpm_dir: str
    has_cargo: bool
    sibling_links: tuple[str, ...]
    required_ci_checks: tuple[str, ...]
    check_steps: tuple[tuple[str, ...], ...]
    post_merge_note: str


def _expand_repo_path(raw_path: str, home: Path) -> Path:
    if not raw_path or ".." in Path(raw_path).parts:
        raise ValueError(f"invalid repo path: {raw_path!r}")
    if raw_path == "~":
        return home.resolve()
    if raw_path.startswith("~/"):
        return (home / raw_path[2:]).resolve()
    return Path(raw_path).expanduser().resolve()


def _validate_path_safety(slug: str, raw_path: str, repo_path: Path, home: Path) -> None:
    resolved_home = home.resolve()
    if repo_path == resolved_home or repo_path == Path("/"):
        raise ValueError(f"repo {slug!r} cannot target home or filesystem root")
    norm_parts = [p.lower() for p in repo_path.parts]
    if any(part in {".orca", ".atelier", ".vyductan-team"} for part in norm_parts):
        raise ValueError(f"repo {slug!r} cannot target protected tool folder: {raw_path!r}")
    if repo_path.name.lower() in FORBIDDEN_SLUGS:
        raise ValueError(f"repo {slug!r} targets forbidden repo {repo_path.name!r}")
    for i in range(len(norm_parts) - 1):
        if norm_parts[i] == "apps" and norm_parts[i + 1] == "atelier":
            raise ValueError(f"repo {slug!r} cannot target apps/atelier")

    forbidden_roots = (
        (resolved_home / "Developer" / "vyductan" / "apps" / "atelier").resolve(),
        (resolved_home / "Developer" / "vyductan" / "scripts").resolve(),
        (resolved_home / ".orca").resolve(),
        (resolved_home / ".atelier").resolve(),
        (resolved_home / ".vyductan-team").resolve(),
    )
    for root in forbidden_roots:
        if repo_path == root or root in repo_path.parents or repo_path in root.parents:
            raise ValueError(f"repo {slug!r} overlaps forbidden root {root}")


def _compile_optional_regex(expr: str, *, slug: str, field: str) -> Pattern[str] | None:
    if not expr:
        return None
    try:
        return re.compile(expr, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"repo {slug!r} invalid {field}: {exc}") from exc


def _parse_repo_entry(slug: str, raw: object, home: Path) -> RepoConfig:
    if not REPO_SLUG_ID_RE.match(slug) or slug in FORBIDDEN_SLUGS:
        raise ValueError(f"invalid or forbidden repo slug: {slug!r}")
    if not isinstance(raw, dict):
        raise ValueError(f"repo {slug!r} must be a JSON object")

    raw_path = str(raw.get("path") or "").strip()
    repo_path = _expand_repo_path(raw_path, home)
    _validate_path_safety(slug, raw_path, repo_path, home)

    default_branch = str(raw.get("default_branch") or "main").strip()
    base_ref = str(raw.get("base_ref") or default_branch).strip()
    for name, val in (("default_branch", default_branch), ("base_ref", base_ref)):
        if not REF_NAME_RE.match(val) or ".." in val:
            raise ValueError(f"repo {slug!r} invalid {name}: {val!r}")

    has_remote = bool(raw.get("has_remote", False))
    gh_repo_raw = raw.get("gh_repo")
    gh_repo = str(gh_repo_raw).strip() if gh_repo_raw else None
    if gh_repo is not None and not GH_REPO_RE.match(gh_repo):
        raise ValueError(f"repo {slug!r} invalid gh_repo: {gh_repo!r}")

    ship_mode = str(raw.get("ship_mode") or "").strip()
    qa_mode = str(raw.get("qa_mode") or "").strip()
    if ship_mode not in VALID_SHIP_MODES:
        raise ValueError(f"repo {slug!r} invalid ship_mode: {ship_mode!r}")
    if qa_mode not in VALID_QA_MODES:
        raise ValueError(f"repo {slug!r} invalid qa_mode: {qa_mode!r}")
    if ship_mode.startswith("github-pr"):
        if not has_remote or not gh_repo:
            raise ValueError(f"repo {slug!r} ({ship_mode}) requires has_remote=true and gh_repo")
    elif ship_mode == "local-merge":
        if has_remote:
            raise ValueError(f"repo {slug!r} (local-merge) requires has_remote=false")

    prefixes_raw = raw.get("allow_prefix")
    if not isinstance(prefixes_raw, list) or not prefixes_raw:
        raise ValueError(f"repo {slug!r} requires non-empty allow_prefix list")
    allow_prefix: list[str] = []
    for p in prefixes_raw:
        ps = str(p).strip()
        if not ps or not ps.endswith("/") or ps.startswith("/") or ".." in ps.split("/"):
            raise ValueError(f"repo {slug!r} invalid allow_prefix entry: {p!r}")
        allow_prefix.append(ps)

    forbidden_regex = _compile_optional_regex(str(raw.get("forbidden_regex") or "").strip(), slug=slug, field="forbidden_regex")
    test_file_regex = _compile_optional_regex(str(raw.get("test_file_regex") or "").strip(), slug=slug, field="test_file_regex")

    pnpm_dir = str(raw.get("pnpm_dir") if raw.get("pnpm_dir") is not None else ".").strip()
    if pnpm_dir and (pnpm_dir.startswith("/") or ".." in Path(pnpm_dir).parts):
        raise ValueError(f"repo {slug!r} invalid pnpm_dir: {pnpm_dir!r}")

    has_cargo = bool(raw.get("has_cargo", False))

    sibs_raw = raw.get("sibling_links") or []
    if not isinstance(sibs_raw, list):
        raise ValueError(f"repo {slug!r} sibling_links must be a list")
    sibling_links: list[str] = []
    for sib in sibs_raw:
        ss = str(sib).strip()
        if not REPO_SLUG_ID_RE.match(ss) or ss in FORBIDDEN_SLUGS or ss == slug:
            raise ValueError(f"repo {slug!r} invalid sibling link: {sib!r}")
        sibling_links.append(ss)

    ci_raw = raw.get("required_ci_checks") or []
    if not isinstance(ci_raw, list):
        raise ValueError(f"repo {slug!r} required_ci_checks must be a list")
    required_ci_checks = tuple(str(c).strip() for c in ci_raw if str(c).strip())

    steps_raw = raw.get("check_steps") or []
    if not isinstance(steps_raw, list):
        raise ValueError(f"repo {slug!r} check_steps must be a list")
    check_steps: list[tuple[str, ...]] = []
    for cmd in steps_raw:
        if not isinstance(cmd, list) or not cmd or not all(isinstance(tok, str) and tok for tok in cmd):
            raise ValueError(f"repo {slug!r} invalid check_steps command: {cmd!r}")
        check_steps.append(tuple(cmd))
    if ship_mode in ("local-merge", "supabase-migrate") and not check_steps:
        raise ValueError(f"repo {slug!r} ({ship_mode}) requires non-empty check_steps")

    post_merge_note = str(raw.get("post_merge_note") or "").strip()

    return RepoConfig(
        slug=slug,
        raw_path=raw_path,
        path=repo_path,
        default_branch=default_branch,
        base_ref=base_ref,
        has_remote=has_remote,
        gh_repo=gh_repo,
        ship_mode=ship_mode,
        qa_mode=qa_mode,
        allow_prefix=tuple(allow_prefix),
        forbidden_regex=forbidden_regex,
        test_file_regex=test_file_regex,
        pnpm_dir=pnpm_dir,
        has_cargo=has_cargo,
        sibling_links=tuple(sibling_links),
        required_ci_checks=required_ci_checks,
        check_steps=tuple(check_steps),
        post_merge_note=post_merge_note,
    )


def load_repos(config_path: Path | None = None, *, home: Path | None = None) -> dict[str, RepoConfig]:
    cfg_file = config_path or REPOS_FILE
    base_home = home or Path.home()
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("repos.json root must be an object")
    default_slug = str(data.get("default") or DEFAULT_REPO)
    repos_raw = data.get("repos")
    if not isinstance(repos_raw, dict) or not repos_raw:
        raise ValueError("repos.json missing non-empty 'repos' map")
    repos = {
        slug: _parse_repo_entry(slug, entry, base_home)
        for slug, entry in repos_raw.items()
    }
    if default_slug not in repos:
        raise ValueError(f"default repo {default_slug!r} missing from repos.json")
    for cfg in repos.values():
        for sib in cfg.sibling_links:
            if sib not in repos:
                raise ValueError(f"repo {cfg.slug!r} sibling link {sib!r} is not in repos.json")
    return repos


def get_repo(
    slug: str | None = None,
    config_path: Path | None = None,
    *,
    home: Path | None = None,
) -> RepoConfig:
    target = slug or DEFAULT_REPO
    if not REPO_SLUG_ID_RE.match(target) or target in FORBIDDEN_SLUGS:
        raise KeyError(f"invalid or forbidden repo slug: {target!r}")
    repos = load_repos(config_path, home=home)
    if target not in repos:
        raise KeyError(f"unknown repo slug: {target!r}")
    return repos[target]


def is_forbidden_path(repo: RepoConfig, rel_path: str) -> bool:
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path:
        return True
    p = rel_path.lower()
    if ".." in p.split("/"):
        return True
    prefixes = tuple(pref.lower() for pref in repo.allow_prefix)
    if not p.startswith(prefixes):
        return True
    if UNIVERSAL_FORBIDDEN_RE.search(p):
        return True
    if repo.ship_mode != "supabase-migrate" and MIGRATIONS_DIR_RE.search(p):
        return True
    if repo.forbidden_regex is not None and repo.forbidden_regex.search(p):
        return True
    return False


def is_test_file(repo: RepoConfig, rel_path: str) -> bool:
    if repo.test_file_regex is None:
        return False
    return bool(repo.test_file_regex.search(rel_path))


def claude_project_subdir(raw_path: str, *, soul_home: str = "/Users/vyductan") -> str:
    if raw_path == "~":
        expanded = soul_home
    elif raw_path.startswith("~/"):
        expanded = f"{soul_home}/{raw_path[2:]}"
    else:
        expanded = raw_path
    return re.sub(r"[/.]", "-", expanded)


def detect_repo_for_worktree(wt: Path, repos: dict[str, RepoConfig]) -> RepoConfig | None:
    if not wt.exists():
        return None
    done = subprocess.run(
        [
            _GIT_BIN,
            "-c",
            "core.fsmonitor=",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(wt),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        return None
    raw_dir = done.stdout.strip()
    if not raw_dir:
        return None
    common_dir = Path(raw_dir).resolve()
    for repo in repos.values():
        if common_dir == (repo.path / ".git").resolve():
            return repo
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="vyductan multi-repo registry helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list")
    p_list.add_argument("--config", type=Path, default=None)

    p_get = sub.add_parser("get")
    p_get.add_argument("slug")
    p_get.add_argument("--config", type=Path, default=None)

    p_det = sub.add_parser("detect-wt")
    p_det.add_argument("wt_path", type=Path)
    p_det.add_argument("--config", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "list":
            repos = load_repos(args.config)
            print(json.dumps(list(repos.keys())))
            return 0
        if args.cmd == "get":
            repo = get_repo(args.slug, args.config)
            payload = {
                "slug": repo.slug,
                "path": str(repo.path),
                "default_branch": repo.default_branch,
                "base_ref": repo.base_ref,
                "has_remote": repo.has_remote,
                "gh_repo": repo.gh_repo,
                "ship_mode": repo.ship_mode,
                "qa_mode": repo.qa_mode,
                "pnpm_dir": repo.pnpm_dir,
                "has_cargo": repo.has_cargo,
                "sibling_links": list(repo.sibling_links),
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        if args.cmd == "detect-wt":
            repos = load_repos(args.config)
            matched = detect_repo_for_worktree(args.wt_path, repos)
            if matched is not None:
                print(matched.slug)
            return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
