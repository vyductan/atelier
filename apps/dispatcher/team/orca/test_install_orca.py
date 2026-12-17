"""Unit tests for team/orca/install-orca.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

import pytest

PATH = Path(__file__).resolve().parent / "install-orca.py"
SPEC = importlib.util.spec_from_file_location("install_orca", PATH)
assert SPEC and SPEC.loader
install_orca = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = install_orca
SPEC.loader.exec_module(install_orca)


def test_dev_settings_subfences_vyductan_team_for_outbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team_root = tmp_path / ".vyductan-team"
    dev_root = team_root / "dev"
    (dev_root / "outbox").mkdir(parents=True)
    (dev_root / "install.log").write_text("log\n")
    (dev_root / "install-deadbeef.log").write_text("ephemeral\n")
    (team_root / "custom-sibling").mkdir()
    (team_root / ".DS_Store").write_text("")

    monkeypatch.setattr(install_orca, "HOME", tmp_path)
    cfg = install_orca.build_settings("dev", [])

    perms = cfg["permissions"]
    deny = perms["deny"]
    fs = cfg["sandbox"]["filesystem"]

    for forbidden_coarse in (
        "Edit(~/.vyductan-team)",
        "Edit(~/.vyductan-team/**)",
        "Write(~/.vyductan-team)",
        "Write(~/.vyductan-team/**)",
        "Read(~/.vyductan-team)",
        "Read(~/.vyductan-team/**)",
    ):
        assert forbidden_coarse not in deny
    assert "~/.vyductan-team" not in fs["denyRead"]

    expected_protected = (
        "~/.vyductan-team/gate",
        "~/.vyductan-team/verdicts",
        "~/.vyductan-team/countersign",
        "~/.vyductan-team/review",
        "~/.vyductan-team/tester",
        "~/.vyductan-team/retro",
        "~/.vyductan-team/e2e-stack",
        "~/.vyductan-team/dev/git-worktree.lock",
        "~/.vyductan-team/dev/install.log",
    )
    for sub in expected_protected:
        assert f"Edit({sub})" in deny
        assert f"Edit({sub}/**)" in deny
        assert f"Read({sub})" in deny
        assert f"Read({sub}/**)" in deny
        assert sub in fs["denyRead"]
        assert sub in fs["denyWrite"]

    outbox = "~/.vyductan-team/dev/outbox"
    assert outbox in fs["allowWrite"]
    assert outbox in fs["allowRead"]
    assert outbox in perms["additionalDirectories"]
    assert "~/Developer/vyductan-agent" in perms["additionalDirectories"]
    assert "~/Developer/vyductan-wt" in perms["additionalDirectories"]
    assert "~/Developer/vyductan-wt" in fs["allowWrite"]
    assert "Edit(~/.vyductan-team/dev/outbox)" not in deny
    assert "Read(~/.vyductan-team/dev/outbox)" not in deny
    assert "~/.vyductan-team/dev/install-deadbeef.log" not in fs["denyRead"]
    assert "Read(~/.vyductan-team/dev/install-deadbeef.log)" not in deny
    assert "~/.vyductan-team/custom-sibling" not in fs["denyRead"]
    assert "Read(~/.vyductan-team/custom-sibling)" not in deny

    warnings = install_orca.check_untracked_team_entries(team_root)
    assert len(warnings) == 1
    assert "custom-sibling" in warnings[0]
    assert "outbox" not in warnings[0]
    assert "install-deadbeef.log" not in warnings[0]
    assert ".DS_Store" not in warnings[0]


def test_parallel_wt_root_and_isolation_rules_in_dev_review_retro() -> None:
    dev_cfg = install_orca.build_settings("dev", [])
    dev_deny = dev_cfg["permissions"]["deny"]
    dev_sb = dev_cfg["sandbox"]
    assert any("fresh-worktree.sh *" in cmd for cmd in dev_sb["excludedCommands"])
    assert "~/Developer/vyductan-wt" in dev_sb["filesystem"]["allowWrite"]
    assert "Edit(~/Developer/vyductan/apps/vyductan.dev/.git/worktrees/vyductan-e2e)" in dev_deny
    assert "Edit(~/Developer/vyductan/apps/vyductan.dev/.git/worktrees/vyductan-tester)" in dev_deny

    review_cfg = install_orca.build_settings("review", [])
    assert "~/Developer/vyductan-wt" in review_cfg["permissions"]["additionalDirectories"]
    assert "Read(~/Developer/vyductan-wt/**)" in review_cfg["permissions"]["allow"]
    assert "~/Developer/vyductan-wt/*/node_modules" in review_cfg["sandbox"]["filesystem"]["allowWrite"]
    assert "~/Developer/vyductan-wt/*/.pnpm-store" in review_cfg["sandbox"]["filesystem"]["denyWrite"]

    retro_cfg = install_orca.build_settings("retro", [])
    assert "~/Developer/vyductan-wt" in retro_cfg["permissions"]["additionalDirectories"]
    assert "Read(~/Developer/vyductan-wt/**)" in retro_cfg["permissions"]["allow"]
    assert "~/Developer/vyductan-wt" in retro_cfg["sandbox"]["filesystem"]["allowRead"]


def test_adapted_souls_reflect_parallel_worktrees_and_autonomous_retro() -> None:
    cos_soul = install_orca.adapt_soul("cos")
    assert "Đề xuất Retro (CoS đã tự duyệt)" in cos_soul
    assert "wt-<id8>" in cos_soul

    dev_soul = install_orca.adapt_soul("dev")
    assert "fresh-worktree.sh <id8>" in dev_soul
    assert "vyductan-wt/wt-<id8>" in dev_soul

    retro_soul = install_orca.adapt_soul("retro")
    assert "CoS autonomously reviews every proposal" in retro_soul
    assert "vyductan-wt/wt-<id8>" in retro_soul


def test_cos_soul_marks_deploy_ready_completed_on_pass_or_cannot() -> None:
    cos_soul = install_orca.adapt_soul("cos")
    assert '`DEPLOY READY` + (`TEST: pass` or `TEST: cannot`) -> `status: "completed"`' in cos_soul
    assert '`DEPLOY READY` + `TEST: cannot` -> `status: "testing"`' not in cos_soul


def test_cos_soul_documents_vdt_bot_item_needs_you_scope() -> None:
    cos_soul = install_orca.adapt_soul("cos")
    assert "vdt-bot-item.sh" in cos_soul
    assert "**Needs you**" in cos_soul
    assert "never call `orca bot item` directly" in cos_soul


def test_cos_and_dev_skill_cap_concurrent_builds() -> None:
    cos_soul = install_orca.adapt_soul("cos")
    assert "max 2 concurrent `Dev` tasks" in cos_soul
    assert "at most 1 task requiring `next build`" in cos_soul

    own_skill = (install_orca.TEAM / "skills" / "dev" / "own-the-item" / "SKILL.md").read_text()
    assert "RAYON_NUM_THREADS=4 TOKIO_WORKER_THREADS=4" in own_skill


@pytest.mark.parametrize("bot", ["review", "tester", "retro"])
def test_other_workers_keep_outbox_and_reply_command(bot: str) -> None:
    cfg = install_orca.build_settings(bot, [])
    sb = cfg["sandbox"]
    assert f"~/.vyductan-team/{bot}/outbox" in sb["filesystem"]["allowWrite"]
    assert (
        f"/bin/zsh -f {install_orca.TEAM}/orca/bin/orca-reply.sh {bot} *"
        in sb["excludedCommands"]
    )


def test_adapt_soul_all_bots() -> None:
    for bot in install_orca.OLD_HOME:
        adapted = install_orca.adapt_soul(bot)
        assert adapted.strip()
    cos_soul = install_orca.adapt_soul("cos")
    assert "coordinate_bots" not in cos_soul
    assert "vdt-night.sh check" in cos_soul
    assert "vdt-night.sh done" in cos_soul


def test_build_settings_all_bots() -> None:
    for bot in install_orca.OLD_HOME:
        cfg = install_orca.build_settings(bot, [])
        assert "permissions" in cfg


def test_check_souls_cli() -> None:
    assert install_orca.main(check=False, check_souls=True) == 0


def test_adapt_soul_cos_dynamic_qa_and_retro_flags() -> None:
    default_cos = install_orca.adapt_soul("cos")
    assert "`QA`" in default_cos
    assert "skip Step 8 Retro" not in default_cos

    compat_cos = install_orca.adapt_soul("cos", qa_bot_name="Tester", has_retro=False)
    assert "**Tester**" in compat_cos
    assert "**QA**" not in compat_cos
    assert "skip Step 8 Retro" in compat_cos


def test_resolve_bot_home_supports_qa_rename_and_missing_retro(tmp_path: Path) -> None:
    qa_dir = tmp_path / "qa"
    qa_dir.mkdir()
    (qa_dir / "bot.json").write_text('{"name": "QA", "agent": "claude"}')
    assert install_orca.resolve_bot_home("tester", bots_root=tmp_path) == qa_dir
    assert install_orca.resolve_bot_home("retro", bots_root=tmp_path) is None


@pytest.mark.parametrize("agent", ["antigravity", "codex"])
def test_install_skills_non_claude_preserves_symlinks(tmp_path: Path, agent: str) -> None:
    src_root = tmp_path / "src" / "code-review"
    src_root.mkdir(parents=True)
    (src_root / "SKILL.md").write_text("---\nname: code-review\n---\n")

    home = tmp_path / "bot-home"
    (home / "skills" / "stale").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "skills").symlink_to(home / "skills")

    target = install_orca.install_skills(home, [src_root], agent=agent)
    assert target == home / "skills"
    assert (home / "skills" / "code-review" / "SKILL.md").is_file()
    assert not (home / "skills" / "stale").exists()
    assert (home / ".claude" / "skills").is_symlink()
    assert (home / ".agents" / "skills").is_symlink()
    assert (home / ".agents" / "skills" / "code-review" / "SKILL.md").is_file()


def test_sandbox_agent_warning_flags_only_sandboxed_non_claude_bots() -> None:
    for bot in ("cos", "tester", "retro", "ops"):
        assert install_orca.sandbox_agent_warning(bot, "claude") is None
        warn = install_orca.sandbox_agent_warning(bot, "antigravity")
        assert warn is not None and "WARNING:" in warn and bot in warn
    for bot in ("dev", "review", "intake"):
        assert install_orca.sandbox_agent_warning(bot, "antigravity") is None
        assert install_orca.sandbox_agent_warning(bot, "codex") is None


def test_adapt_soul_succeeds_under_non_owner_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install_orca, "HOME", tmp_path)
    monkeypatch.setattr(install_orca, "BOTS", tmp_path / ".orca" / "bots")
    for bot in install_orca.OLD_HOME:
        adapted = install_orca.adapt_soul(bot)
        assert adapted.strip()


def test_retro_collects_workspace_skills_and_enables_model_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_skills = tmp_path / "Developer" / "vyductan" / ".agents" / "skills"
    retro_src = ws_skills / "retro"
    wfa_src = ws_skills / "writing-for-agents"
    retro_src.mkdir(parents=True)
    wfa_src.mkdir(parents=True)
    retro_content = (
        "---\n"
        'name: retro\n'
        'description: "Conduct a retrospective on a coding session."\n'
        "disable-model-invocation: true\n"
        "---\n\nBody.\n"
    )
    (retro_src / "SKILL.md").write_text(retro_content)
    (wfa_src / "SKILL.md").write_text("---\nname: writing-for-agents\n---\n\nGuide.\n")

    monkeypatch.setattr(install_orca, "HOME", tmp_path)
    collected = install_orca.collect_bot_skills("retro")
    assert [p.name for p in collected] == ["retro", "writing-for-agents"]

    bot_home = tmp_path / ".orca" / "bots" / "retro"
    target = install_orca.install_skills(
        bot_home, collected, agent="claude", enable_model_invocation=True
    )
    installed_retro_md = (target / "retro" / "SKILL.md").read_text()
    assert "disable-model-invocation" not in installed_retro_md
    assert 'name: retro\n' in installed_retro_md
    assert "\nBody.\n" in installed_retro_md
    # Source workspace file stays completely untouched.
    assert "disable-model-invocation: true" in (retro_src / "SKILL.md").read_text()


def test_retro_settings_allow_session_logs_and_guard_secrets() -> None:
    cfg = install_orca.build_settings("retro", [])
    deny = cfg["permissions"]["deny"]
    fs = cfg["sandbox"]["filesystem"]

    for denied_read in (
        "Read(~/.claude/**)",
        "Read(~/Library/**)",
        "Read(~/.codex/**)",
        "Read(~/.gemini/**)",
    ):
        assert denied_read in deny

    for denied_sbx in (
        "~/Library/Application Support/orca/orca-runtime.json",
        "~/.codex",
        "~/.gemini",
    ):
        assert denied_sbx in fs["denyRead"]

    for allowed in (
        "~/Developer/vyductan/.agents/skills",
        "~/.claude/projects/-Users-vyductan--orca-bots-cos",
        "~/Library/Application Support/orca/agy-sessions",
        "~/.codex/sessions",
    ):
        assert allowed in fs["allowRead"]


def test_retro_and_cos_souls_reference_retro_skill_and_sessions() -> None:
    retro_soul = install_orca.adapt_soul("retro")
    assert "retro-audit" not in retro_soul
    assert "`retro`" in retro_soul
    assert "vdt-retro-sessions.py" in retro_soul

    cos_soul = install_orca.adapt_soul("cos")
    assert "sessions:" in cos_soul


def test_retro_allow_read_matches_vdt_retro_sessions_claude_project_roles() -> None:
    retro_sessions_path = Path(__file__).resolve().parent / "bin" / "vdt-retro-sessions.py"
    spec = importlib.util.spec_from_file_location("vdt_retro_sessions_sync", retro_sessions_path)
    assert spec and spec.loader
    vrs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = vrs
    spec.loader.exec_module(vrs)

    cfg = install_orca.build_settings("retro", [])
    allow_read = set(cfg["sandbox"]["filesystem"]["allowRead"])

    expected_subdirs = {subdir for subdir, _role in vrs.CLAUDE_PROJECT_ROLES}
    assert "-Users-vyductan--orca-bots-retro" not in expected_subdirs
    for subdir in expected_subdirs:
        assert f"~/.claude/projects/{subdir}" in allow_read

    assert "~/Library/Application Support/orca/agy-sessions" in allow_read
    assert "~/.codex/sessions" in allow_read

    prefix = "~/.claude/projects/"
    configured_subdirs = {p[len(prefix):] for p in allow_read if p.startswith(prefix)}
    assert configured_subdirs == expected_subdirs


def test_check_workspace_skills_drift_detects_missing_or_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_skills = tmp_path / "Developer" / "vyductan" / ".agents" / "skills"
    retro_src = ws_skills / "retro"
    wfa_src = ws_skills / "writing-for-agents"
    retro_src.mkdir(parents=True)
    wfa_src.mkdir(parents=True)
    retro_raw = (
        "---\n"
        'name: retro\n'
        'description: "Retro."\n'
        "disable-model-invocation: true\n"
        "---\n\nBody v1.\n"
    )
    (retro_src / "SKILL.md").write_text(retro_raw)
    (wfa_src / "SKILL.md").write_text("---\nname: writing-for-agents\n---\n\nGuide.\n")

    bots_root = tmp_path / ".orca" / "bots"
    retro_bot = bots_root / "retro"
    retro_bot.mkdir(parents=True)
    (retro_bot / "bot.json").write_text('{"name": "Retro", "agent": "claude"}')

    monkeypatch.setattr(install_orca, "HOME", tmp_path)
    collected = install_orca.collect_bot_skills("retro")
    install_orca.install_skills(retro_bot, collected, agent="claude", enable_model_invocation=True)

    # Synced copy (with disable-model-invocation stripped) -> no warnings
    assert install_orca.check_workspace_skills_drift(bots_root=bots_root) == []

    # Updating workspace SKILL.md without re-running install-orca.py -> drift warning
    (retro_src / "SKILL.md").write_text(retro_raw.replace("Body v1.", "Body v2."))
    warnings = install_orca.check_workspace_skills_drift(bots_root=bots_root)
    assert len(warnings) == 1
    assert "retro" in warnings[0] and "install-orca.py" in warnings[0]

    # Syncing copy but leaving disable-model-invocation: true in installed copy -> drift warning
    (retro_bot / ".claude" / "skills" / "retro" / "SKILL.md").write_text(
        retro_raw.replace("Body v1.", "Body v2.")
    )
    warnings_raw = install_orca.check_workspace_skills_drift(bots_root=bots_root)
    assert len(warnings_raw) == 1
    assert "retro" in warnings_raw[0] and "install-orca.py" in warnings_raw[0]


def test_qa_and_cos_souls_enforce_non_blocking_preexisting_followups() -> None:
    tester_soul = install_orca.adapt_soul("tester")
    assert "**Blocking vs follow-up rule (do not block on pre-existing `origin/main` bugs)**:" in tester_soul
    assert "Do NOT block (`TEST: pass`)" in tester_soul
    assert "e2e-stack.sh down" in tester_soul
    assert "e2e-stack.sh` (`origin/main`)" in tester_soul
    assert "NEVER downgrade a failing stated acceptance criterion to a `Follow-up:` item" in tester_soul
    assert "under `**Proposals**` prefixed with `Follow-up:`" in tester_soul

    cos_soul = install_orca.adapt_soul("cos")
    assert "- `TEST: pass` with `Follow-up:` items under `**Proposals**`: proceed straight to step 6 (`vdt-gate.sh`)" in cos_soul
    assert "dedupe against open `vyductan` tasks" in cos_soul
    assert "`dueDate: null`" in cos_soul
    assert "`Source: chief`" in cos_soul
    assert "**YYYY-MM-DD:** CoS (QA follow-up):" in cos_soul

    compat_cos = install_orca.adapt_soul("cos", qa_bot_name="Tester")
    followup_lines = [line for line in compat_cos.splitlines() if "Follow-up:" in line]
    assert len(followup_lines) == 2
    assert "bug Tester reported" in followup_lines[0]
    assert "**YYYY-MM-DD:** CoS (Tester follow-up):" in followup_lines[0]
    assert "Tester's evidence" in followup_lines[0]
    assert "**QA**" not in compat_cos
    assert "QA" not in followup_lines[0]
    assert "QA" not in followup_lines[1]


def test_tester_settings_and_soul_support_interactive_vdt_qa_browser() -> None:
    cfg = install_orca.build_settings("tester", [])
    sb = cfg["sandbox"]
    assert (
        f"/bin/zsh -f {install_orca.TEAM}/bin/vdt-qa-browser.sh *"
        in sb["excludedCommands"]
    )
    assert "~/Developer/vyductan/apps/atelier/apps/dispatcher/team/bin/vdt-qa-browser.sh" in sb["filesystem"]["allowRead"]

    tester_soul = install_orca.adapt_soul("tester")
    assert "vdt-qa-browser.sh" in tester_soul
    assert ":3112" in tester_soul
    assert "screenshot --annotate" in tester_soul
    assert "AGENT_BROWSER_PAGE_CONTENT" in tester_soul
    assert "Playwright fallback (optional)" in tester_soul
    assert "**Blocking vs follow-up rule (do not block on pre-existing `origin/main` bugs)**:" in tester_soul
    assert "e2e-stack.sh` (`origin/main`)" in tester_soul
    assert "Mode 2 already runs directly on `origin/main`" in tester_soul
    assert "unrelated adjacent bug under `**Proposals**` prefixed with `Follow-up:`" in tester_soul

    cos_soul = install_orca.adapt_soul("cos")
    assert "If QA also reported verified `Follow-up:` items under `**Proposals**`" in cos_soul
    compat_cos = install_orca.adapt_soul("cos", qa_bot_name="Tester")
    mode2_followup_lines = [line for line in compat_cos.splitlines() if "If " in line and "Follow-up:" in line]
    assert len(mode2_followup_lines) == 1
    assert "If Tester also reported verified `Follow-up:` items" in mode2_followup_lines[0]
    assert "QA" not in mode2_followup_lines[0]


def test_cos_soul_uses_progress_based_rework_policy_with_5_round_fuse() -> None:
    cos_soul = install_orca.adapt_soul("cos")
    assert "max 2 rework rounds" not in cos_soul
    assert "1/3" not in cos_soul
    assert "progress-based rework policy" in cos_soul
    assert "max 5 rework rounds per task per run" in cos_soul
    assert "repeats 2 times in a row without progress" in cos_soul
    assert "rework rounds < 5" in cos_soul


def test_multi_repo_settings_and_souls_cover_all_8_repos() -> None:
    repos = install_orca._REPOS.load_repos(install_orca.TEAM / "repos.json", home=install_orca.HOME)
    assert len(repos) == 8

    dev_cfg = install_orca.build_settings("dev", [])
    dev_sb = dev_cfg["sandbox"]["filesystem"]
    dev_deny = set(dev_cfg["permissions"]["deny"])
    for r in repos.values():
        assert f"{r.raw_path}/.git/worktrees" in dev_sb["allowWrite"]
        assert f"{r.raw_path}/.git" in dev_sb["allowRead"]
        assert f"Edit({r.raw_path}/.git/refs/heads/{r.default_branch})" in dev_deny
        if r.slug != "vyductan.dev":
            assert r.raw_path in dev_sb["denyWrite"]
            assert f"Edit({r.raw_path})" in dev_deny
    assert "~/Developer/vyductan-wt/*/.env" in dev_sb["denyRead"]

    for bot in ("review", "tester"):
        cfg = install_orca.build_settings(bot, [])
        sb = cfg["sandbox"]["filesystem"]
        for r in repos.values():
            assert f"{r.raw_path}/.git" in sb["allowRead"]
            assert r.raw_path in sb["denyWrite"]
        for sib_tilde in ("~/Developer/vyductan/apps/vyductan.dev", "~/Developer/vyductan/apps/vyductan-react"):
            assert sib_tilde in sb["allowRead"]
            assert sib_tilde in sb["denyWrite"]
            assert f"{sib_tilde}/.env" in sb["denyRead"]
    tester_cfg = install_orca.build_settings("tester", [])
    assert "~/Developer/vyductan-wt" in tester_cfg["sandbox"]["filesystem"]["allowRead"]
    assert "~/Developer/vyductan-wt" in tester_cfg["sandbox"]["filesystem"]["denyWrite"]
    assert "~/Developer/vyductan-wt/*/.env" in tester_cfg["sandbox"]["filesystem"]["denyRead"]

    retro_cfg = install_orca.build_settings("retro", [])
    retro_allow = retro_cfg["sandbox"]["filesystem"]["allowRead"]
    for r in repos.values():
        assert r.raw_path in retro_allow
        assert f"{r.raw_path}/.env" in retro_cfg["sandbox"]["filesystem"]["denyRead"]
    assert "~/.claude/projects/-Users-vyductan-Developer-vyductan-apps-design-canvas" in retro_allow
    assert "~/.claude/projects/-Users-vyductan-Developer-vyductan-apps-vn-portfolio" in retro_allow

    assert "team/repos.json" in install_orca.adapt_soul("cos")
    assert "fresh-worktree.sh <repo> <id8>" in install_orca.adapt_soul("dev")
    assert "Mode 1b" in install_orca.adapt_soul("tester")
    assert "repos.json" in install_orca.adapt_soul("review")
    assert "repos.json" in install_orca.adapt_soul("retro")

