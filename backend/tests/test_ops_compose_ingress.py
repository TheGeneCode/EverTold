"""The production compose split: shared prod overlay + exactly one ingress overlay.

Pins the fail-safe shape. `docker-compose.prod.yml` alone has no ingress, no published port and
forces `EVERTOLD_TRUSTED_PROXY=off`; each ingress overlay re-forces the mode its edge can vouch
for. Shells out to `docker compose config` (no daemon) like `test_ops_compose.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from compose_support import (
    BACKUP_VARS,
    CLOUDFLARE_PROD,
    PROD,
    REPO_ROOT,
    ensure_repo_root_env_file,
    ingress_overlays,
    run_compose,
    write_env,
)
from script_support import BASH, posix_path

pytestmark = [
    pytest.mark.ops,
    pytest.mark.skipif(
        shutil.which("docker") is None,
        reason="docker CLI not available in this environment",
    ),
]


@pytest.fixture(autouse=True, scope="module")
def _repo_root_env_file() -> None:
    ensure_repo_root_env_file()


def _config(args: tuple[str, ...], env_file: Path) -> dict:
    result = run_compose([*args, "config", "--format", "json"], env_file)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_prod_pair_alone_has_no_ingress_and_no_port(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", BACKUP_VARS)

    doc = _config(PROD, env)

    assert "cloudflared" not in doc["services"]
    assert "ports" not in doc["services"]["app"]


def test_prod_pair_alone_forces_trust_off_whatever_env_says(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, "EVERTOLD_TRUSTED_PROXY": "cloudflare"})

    doc = _config(PROD, env)

    assert doc["services"]["app"]["environment"]["EVERTOLD_TRUSTED_PROXY"] == "off"


def test_cloudflare_overlay_overrides_trust_to_cloudflare(tmp_path: Path) -> None:
    env = write_env(
        tmp_path / "e.env",
        {
            **BACKUP_VARS,
            "CLOUDFLARE_TUNNEL_TOKEN": "qa-test-token-value",
            "EVERTOLD_TRUSTED_PROXY": "forwarded",
        },
    )

    doc = _config(CLOUDFLARE_PROD, env)

    assert doc["services"]["app"]["environment"]["EVERTOLD_TRUSTED_PROXY"] == "cloudflare"
    assert "cloudflared" in doc["services"]
    assert "ports" not in doc["services"]["app"]


def test_every_selectable_ingress_has_an_overlay_file_and_back() -> None:
    result = subprocess.run(
        [BASH, posix_path(REPO_ROOT / "scripts" / "prod-compose-args.sh"), "--list"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert set(result.stdout.split()) == ingress_overlays()


def test_no_ingress_overlay_redefines_a_backup_sidecar() -> None:
    yaml = pytest.importorskip("yaml")
    overlays = sorted(ingress_overlays())
    assert overlays

    for name in overlays:
        doc = yaml.safe_load((REPO_ROOT / f"docker-compose.{name}.yml").read_text("utf-8"))
        services = set(doc.get("services", {}))
        assert not services & {"litestream", "backup"}, name
