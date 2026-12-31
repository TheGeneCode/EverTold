from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from evertold_transcriber import background
from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.saved import save

CFG = WorkerConfig(base_url="http://app:8000", token="t" * 40)


class Engine:
    name = "fake/test"

    def __init__(self, cfg: WorkerConfig, **_: object) -> None:
        self.loaded = False
        self.releases = 0

    def release(self) -> None:
        self.releases += 1

    def hold_reason(self) -> str | None:
        return None


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch) -> list[Engine]:
    made: list[Engine] = []

    def make(cfg: WorkerConfig, **kwargs: object) -> Engine:
        made.append(Engine(cfg, **kwargs))
        return made[-1]

    monkeypatch.setattr(background, "ChildEngine", make)
    return made


@pytest.fixture
def root_logging() -> Iterator[None]:
    """`main` configures the root logger: put it back, and close the log file."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    httpx_level = logging.getLogger("httpx").level
    yield
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(httpx_level)


def test_serve_restarts_after_an_unexpected_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, engines: list[Engine]
) -> None:
    calls: list[Path] = []
    released_before_retry: list[int] = []

    def run(*_: object, stop: threading.Event, workdir: Path, **__: object) -> None:
        calls.append(workdir)
        if len(calls) == 1:
            raise RuntimeError("boom")
        released_before_retry.append(engines[0].releases)
        stop.set()

    monkeypatch.setattr(background, "run", run)
    monkeypatch.setattr(background, "_CRASH_RETRY_SECONDS", 0.0)

    background.serve(CFG, tmp_path, threading.Event())

    assert calls == [tmp_path / "work"] * 2
    assert released_before_retry == [1]
    assert engines[0].releases == 2  # and once more on the way out


def test_serve_uses_may_start_only_when_not_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, engines: list[Engine]
) -> None:
    class Gate:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def may_start(self) -> str:
            return "may_start"

        def may_continue(self) -> str:
            return "may_continue"

        def must_yield(self) -> None:
            return None

    held: list[str | None] = []

    def run(*_: object, stop: threading.Event, hooks: background.Hooks, **__: object) -> None:
        held.append(hooks.hold())
        engines[0].loaded = True
        held.append(hooks.hold())
        stop.set()

    monkeypatch.setattr(background, "Gate", Gate)
    monkeypatch.setattr(background, "run", run)

    background.serve(CFG, tmp_path, threading.Event())

    assert held == ["may_start", "may_continue"]


def test_main_logs_a_bad_setup_and_exits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_logging: None
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("EVERTOLD_TRANSCRIBER_URL", raising=False)

    with pytest.raises(SystemExit) as caught:
        background.main()

    assert caught.value.code == 1
    log_file = tmp_path / "evertold-transcriber" / "logs" / "worker.log"
    assert "EVERTOLD_TRANSCRIBER_URL" in log_file.read_text(encoding="utf-8")


def test_main_log_is_limited(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_logging: None
) -> None:
    seen: dict[str, int] = {}
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("EVERTOLD_TRANSCRIBER_URL", raising=False)
    monkeypatch.setattr(background, "configure_logging", lambda *_, **kw: seen.update(kw))

    with pytest.raises(SystemExit):
        background.main()

    assert seen["rotate_bytes"] > 0
    assert seen["backup_count"] > 0


def test_main_starts_from_saved_settings_with_env_on_top_and_logs_warnings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_logging: None
) -> None:
    token = "s3cret-" * 6
    home = tmp_path / "evertold-transcriber"
    saved = {"EVERTOLD_TRANSCRIBER_URL": "http://family.example", "WHISPER_MODEL": "medium"}
    save(home, saved, token)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("EVERTOLD_TRANSCRIBER_URL", raising=False)
    monkeypatch.delenv("EVERTOLD_TRANSCRIBER_TOKEN", raising=False)
    monkeypatch.setenv("WHISPER_MODEL", "large-v3")
    served: list[WorkerConfig] = []
    monkeypatch.setattr(background, "serve", lambda cfg, *_: served.append(cfg))

    background.main()

    assert [(c.base_url, c.token, c.model) for c in served] == [
        ("http://family.example", token, "large-v3")
    ]
    logged = (home / "logs" / "worker.log").read_text(encoding="utf-8")
    assert "is plain http" in logged
    assert token not in logged


def test_main_logs_an_unexpected_error_and_exits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_logging: None
) -> None:
    def start(_: Path) -> None:
        raise RuntimeError("boom")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(background, "_start", start)

    with pytest.raises(SystemExit) as caught:
        background.main()

    assert caught.value.code == 1
    log_file = tmp_path / "evertold-transcriber" / "logs" / "worker.log"
    assert "RuntimeError: boom" in log_file.read_text(encoding="utf-8")


def test_main_exits_when_the_log_cannot_be_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_logging: None
) -> None:
    home = tmp_path / "evertold-transcriber"
    home.mkdir()
    (home / "logs").write_text("a file where the folder belongs", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    started: list[Path] = []
    monkeypatch.setattr(background, "_start", started.append)

    with pytest.raises(SystemExit) as caught:
        background.main()

    assert caught.value.code == 1
    assert started == []
