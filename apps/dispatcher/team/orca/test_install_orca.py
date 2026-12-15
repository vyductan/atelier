"""Unit tests for team/orca/install-orca.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parent / "install-orca.py"
SPEC = importlib.util.spec_from_file_location("install_orca", PATH)
assert SPEC and SPEC.loader
install_orca = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(install_orca)


def test_dev_settings_subfences_vyductan_team_for_outbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team_root = tmp_path / ".vyductan-team"
    dev_root = team_root / "dev"
    (dev_root / "outbox").mkdir(parents=True)
    (dev_root / "install.log").write_text("log\n")
    (team_root / "custom-sibling").mkdir()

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
        "~/.vyductan-team/custom-sibling",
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
    assert "Edit(~/.vyductan-team/dev/outbox)" not in deny
    assert "Read(~/.vyductan-team/dev/outbox)" not in deny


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
