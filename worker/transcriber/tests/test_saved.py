from __future__ import annotations

from pathlib import Path

import pytest

from evertold_transcriber.saved import TOKEN_KEY, home_dir, load_saved, save

SECRET = "s3cret-" * 6


def test_saved_round_trip_keeps_token_out_of_settings(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert load_saved(home) == {}

    save(home, {"WHISPER_MODEL": "medium"}, SECRET)

    assert load_saved(home) == {"WHISPER_MODEL": "medium", TOKEN_KEY: SECRET}
    assert SECRET not in (home / "settings.json").read_text(encoding="utf-8")


def test_save_refuses_token_in_values(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save(tmp_path, {TOKEN_KEY: SECRET}, SECRET)


@pytest.mark.parametrize(
    "content", [f"not json {SECRET}", f'["{SECRET}"]', f'{{"a": 1, "b": "{SECRET}"}}']
)
def test_damaged_settings_message(tmp_path: Path, content: str) -> None:
    (tmp_path / "settings.json").write_text(content, encoding="utf-8")

    with pytest.raises(SystemExit) as caught:
        load_saved(tmp_path)

    # The whole message, so no file contents are in it.
    assert str(caught.value) == "The saved settings are damaged. Run setup again."


def test_load_saved_accepts_a_hand_edit_with_bom_and_newline(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text('{"WHISPER_MODEL": "medium"}', encoding="utf-8-sig")
    (tmp_path / "token.txt").write_text(SECRET + "\n", encoding="utf-8-sig")

    assert load_saved(tmp_path) == {"WHISPER_MODEL": "medium", TOKEN_KEY: SECRET}


def test_load_saved_utf16_token_file_is_damaged_not_quoted(tmp_path: Path) -> None:
    # What `>` writes in Windows PowerShell.
    (tmp_path / "token.txt").write_text(SECRET, encoding="utf-16")

    with pytest.raises(SystemExit) as caught:
        load_saved(tmp_path)

    assert str(caught.value) == "The saved settings are damaged. Run setup again."


@pytest.mark.parametrize("env", [{}, {"LOCALAPPDATA": "  "}])
def test_home_dir_without_localappdata(env: dict[str, str]) -> None:
    assert home_dir(env) is None
