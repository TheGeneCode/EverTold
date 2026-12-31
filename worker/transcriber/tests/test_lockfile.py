from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

_LOCKFILE = Path(__file__).resolve().parents[1] / "uv.lock"


@pytest.mark.parametrize("name", ["nvidia-cublas-cu12", "nvidia-cuda-nvrtc-cu12"])
def test_locked_cuda_packages_have_windows_wheels(name: str) -> None:
    lock = tomllib.loads(_LOCKFILE.read_text(encoding="utf-8"))
    urls = [w["url"] for p in lock["package"] if p["name"] == name for w in p.get("wheels", [])]

    assert any(url.endswith("win_amd64.whl") for url in urls), f"{name} has no Windows wheel"
