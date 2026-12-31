from __future__ import annotations

import logging
import signal
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evertold_transcriber import __main__ as entry
from evertold_transcriber.saved import TOKEN_KEY, save


def test_main_run_merges_saved_settings_under_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    save(
        tmp_path / "evertold-transcriber",
        {"EVERTOLD_TRANSCRIBER_URL": "https://saved.example", "WHISPER_MODEL": "medium"},
        "s" * 40,
    )
    for key in ("EVERTOLD_TRANSCRIBER_URL", TOKEN_KEY, "WHISPER_DEVICE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("WHISPER_MODEL", "large-v3")
    monkeypatch.setattr(sys, "argv", ["evertold-transcriber", "--once"])
    monkeypatch.setattr(logging, "basicConfig", lambda **_: None)
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    monkeypatch.setattr(entry, "WhisperEngine", MagicMock())
    monkeypatch.setattr(entry, "AppClient", MagicMock())
    run = MagicMock()
    monkeypatch.setattr(entry, "run", run)

    entry.main()

    cfg = run.call_args.args[0]
    assert (cfg.base_url, cfg.token) == ("https://saved.example", "s" * 40)
    assert (cfg.model, cfg.once) == ("large-v3", True)


@pytest.mark.parametrize("command", ["setup", "check"])
def test_main_command_exits_with_its_code_without_starting_the_worker(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    handler = MagicMock(return_value=1)
    monkeypatch.setattr(entry, command, handler)
    monkeypatch.setattr(entry, "WhisperEngine", MagicMock(side_effect=AssertionError("started")))
    monkeypatch.setattr(sys, "argv", ["evertold-transcriber", command])

    with pytest.raises(SystemExit) as caught:
        entry.main()

    assert caught.value.code == 1
    handler.assert_called_once()
