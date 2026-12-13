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


@pytest.mark.parametrize("bot", ["review", "tester"])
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
    assert "coordinate_bots" not in install_orca.adapt_soul("cos")


def test_build_settings_all_bots() -> None:
    for bot in install_orca.OLD_HOME:
        cfg = install_orca.build_settings(bot, [])
        assert "permissions" in cfg


def test_check_souls_cli() -> None:
    assert install_orca.main(check=False, check_souls=True) == 0
