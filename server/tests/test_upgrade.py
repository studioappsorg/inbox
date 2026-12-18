"""Moving the mail server's data to Stalwart 1.x: when it's needed, and answering the tool's
questions. The whole move is rehearsed in CI (scripts/rehearse_upgrade.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from studioapps.inbox.config import Settings
from studioapps.inbox.stalwart import upgrade


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path)


def _store(folder: Path) -> None:
    folder.mkdir(parents=True)
    (folder / "CURRENT").write_text("MANIFEST-000001\n")


def test_a_new_install_is_never_moved(settings: Settings) -> None:
    upgrade.mark_new(settings)
    _store(settings.stalwart_dir / "data")
    assert not upgrade.needed(settings)


def test_data_from_before_is_moved_once(settings: Settings) -> None:
    _store(settings.stalwart_dir / "data")
    upgrade.mark_new(settings)  # there's data already: not marked new
    assert upgrade.needed(settings)
    (settings.stalwart_dir / ".store-version").write_text("1\n")
    assert not upgrade.needed(settings)


def test_no_tool_no_change(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _store(settings.stalwart_dir / "data")
    monkeypatch.setenv("INBOX_STALWART_MIGRATE_BIN", str(settings.data_dir / "missing"))
    with pytest.raises(upgrade.UpgradeProblem, match="isn't installed"):
        upgrade.run(settings)
    assert (settings.stalwart_dir / "data" / "CURRENT").exists()
    assert not (settings.stalwart_dir / "data-0.16").exists()


def test_the_recommended_answers_are_taken(tmp_path: Path) -> None:
    answers = tmp_path / "answers.toml"
    answers.write_text(
        "version = 1\n\n# Data categories to migrate\n#   include: ...\n"
        "# Not answered yet: uncomment the table to accept the recommended values.\n"
        '# [global.categories]\n# include = ["settings", "mail"]\n\n'
        "# Changed defaults\n# Not answered yet: uncomment the table to accept the recommended values.\n"
        '# [global.changed_defaults]\n# policy = "recommended"\n# overrides = {}\n'
    )
    upgrade.accept_recommended(answers)
    text = answers.read_text()
    assert '\n[global.categories]\ninclude = ["settings", "mail"]\n' in text
    assert '\n[global.changed_defaults]\npolicy = "recommended"\noverrides = {}\n' in text
    assert "# Data categories to migrate" in text
