from __future__ import annotations

import pytest

from evertold_transcriber.config import load_config

GOOD = {"EVERTOLD_TRANSCRIBER_URL": "http://app:8000", "EVERTOLD_TRANSCRIBER_TOKEN": "x" * 32}


@pytest.mark.parametrize(
    "env",
    [
        {**GOOD, "EVERTOLD_TRANSCRIBER_TOKEN": "x" * 10},
        {**GOOD, "EVERTOLD_TRANSCRIBER_TOKEN": ""},
        {**GOOD, "EVERTOLD_TRANSCRIBER_URL": "ftp://x"},
        {"EVERTOLD_TRANSCRIBER_TOKEN": "x" * 32},
    ],
)
def test_load_config_rejects_short_token_and_bad_url(env: dict[str, str]) -> None:
    with pytest.raises(SystemExit):
        load_config([], env)


def test_load_config_flags_override_env() -> None:
    cfg = load_config(["--model", "large-v3", "--once"], {**GOOD, "WHISPER_MODEL": "small"})

    assert cfg.model == "large-v3"
    assert cfg.once is True


def test_load_config_defaults_and_language_blank_means_autodetect() -> None:
    assert load_config([], GOOD).language == "en"
    assert load_config([], {**GOOD, "WHISPER_LANGUAGE": ""}).language is None


def test_load_config_warns_on_remote_plain_http(capsys: pytest.CaptureFixture[str]) -> None:
    load_config([], {**GOOD, "EVERTOLD_TRANSCRIBER_URL": "http://nas.lan:8000"})
    assert "plain http" in capsys.readouterr().err

    load_config([], GOOD)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "extra",
    [{"WHISPER_CPU_THREADS": "four"}, {"TRANSCRIBER_IDLE_SECONDS": "soon"}],
)
def test_load_config_rejects_non_numeric_env(extra: dict[str, str]) -> None:
    with pytest.raises(SystemExit):
        load_config([], {**GOOD, **extra})


def test_load_config_numeric_env_parsed_and_blank_uses_default() -> None:
    cfg = load_config([], {**GOOD, "WHISPER_CPU_THREADS": " 4 ", "TRANSCRIBER_IDLE_SECONDS": "2.5"})
    assert (cfg.cpu_threads, cfg.idle_seconds) == (4, 2.5)

    blank = load_config([], {**GOOD, "WHISPER_CPU_THREADS": "", "TRANSCRIBER_IDLE_SECONDS": " "})
    assert (blank.cpu_threads, blank.idle_seconds) == (0, 30.0)


def test_load_config_strips_trailing_slash_from_url() -> None:
    cfg = load_config([], {**GOOD, "EVERTOLD_TRANSCRIBER_URL": "https://family.example/"})
    assert cfg.base_url == "https://family.example"


def test_load_config_token_is_not_a_flag() -> None:
    with pytest.raises(SystemExit):
        load_config(["--token", "x" * 32], GOOD)
