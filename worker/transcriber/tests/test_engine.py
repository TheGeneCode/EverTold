"""Telemetry kill-switch: forced on, and set before faster-whisper (onnxruntime) loads."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.engine import (
    WhisperEngine,
    add_cuda_libraries_to_path,
    disable_vendor_telemetry,
)

_VAR = "ORT_DISABLE_TELEMETRY"


@pytest.mark.parametrize("existing", [None, "0", "", "false"])
def test_disable_vendor_telemetry_any_prior_value_becomes_one(existing: str | None) -> None:
    env: dict[str, str] = {} if existing is None else {_VAR: existing}
    disable_vendor_telemetry(env)
    assert env[_VAR] == "1"


def test_disable_vendor_telemetry_default_targets_os_environ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_VAR, "0")
    disable_vendor_telemetry()
    assert os.environ[_VAR] == "1"


def test_whisper_engine_sets_telemetry_switch_before_importing_faster_whisper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_VAR, "0")
    seen_at_import: list[str | None] = []

    class FakeModel:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

    class _Module(types.ModuleType):
        # `from faster_whisper import WhisperModel` reads this attribute at import time.
        def __getattr__(self, name: str) -> object:
            if name == "WhisperModel":
                seen_at_import.append(os.environ.get(_VAR))
                return FakeModel
            raise AttributeError(name)

    monkeypatch.setitem(sys.modules, "faster_whisper", _Module("faster_whisper"))

    WhisperEngine(WorkerConfig(base_url="http://app:8000", token="x" * 32))

    assert seen_at_import == ["1"]


def test_cuda_path_is_prepended_once(tmp_path: Path) -> None:
    env = {"PATH": "elsewhere"}

    add_cuda_libraries_to_path([tmp_path], env)
    add_cuda_libraries_to_path([tmp_path], env)

    assert env["PATH"].split(os.pathsep) == [str(tmp_path), "elsewhere"]
