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
    prod_with,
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


# --- Tailscale and own-proxy overlays -----------------------------------------------------------

TAILSCALE_PROD = prod_with("tailscale")
PROXY_PROD = prod_with("proxy")
_TS_KEY = {"TAILSCALE_AUTHKEY": "tskey-qa-test"}


def _volume(service: dict, target: str) -> dict:
    return next(v for v in service["volumes"] if v["target"] == target)


@pytest.mark.parametrize("values", [{}, {"TAILSCALE_AUTHKEY": ""}], ids=["unset", "empty"])
def test_tailscale_overlay_starts_without_authkey(tmp_path: Path, values: dict[str, str]) -> None:
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, **values})

    result = run_compose([*TAILSCALE_PROD, "config", "-q"], env)

    assert result.returncode == 0, result.stderr
    ts_env = _config(TAILSCALE_PROD, env)["services"]["tailscale"]["environment"]
    assert ts_env["TS_AUTHKEY"] == ""


def test_tailscale_overlay_forces_forwarded_one_hop(tmp_path: Path) -> None:
    env = write_env(
        tmp_path / "e.env",
        {
            **BACKUP_VARS,
            **_TS_KEY,
            "EVERTOLD_TRUSTED_PROXY": "cloudflare",
            "EVERTOLD_TRUSTED_PROXY_HOPS": "3",
        },
    )

    app_env = _config(TAILSCALE_PROD, env)["services"]["app"]["environment"]

    assert app_env["EVERTOLD_TRUSTED_PROXY"] == "forwarded"
    assert app_env["EVERTOLD_TRUSTED_PROXY_HOPS"] == "1"


def test_tailscale_overlay_publishes_no_port_and_has_no_cloudflared(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, **_TS_KEY})

    services = _config(TAILSCALE_PROD, env)["services"]

    assert "ports" not in services["app"]
    assert "ports" not in services["tailscale"]
    assert "cloudflared" not in services


def test_tailscale_mounts_state_and_serve_config_dir_read_only(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, **_TS_KEY})

    ts = _config(TAILSCALE_PROD, env)["services"]["tailscale"]

    config = _volume(ts, "/config")
    assert config["read_only"] is True
    assert Path(config["source"]).name == "tailscale"
    assert Path(_volume(ts, "/var/lib/tailscale")["source"]).name == "tailscale-state"


def test_tailscale_auth_once_and_hostname_default_and_override(tmp_path: Path) -> None:
    default = write_env(tmp_path / "a.env", {**BACKUP_VARS, **_TS_KEY})
    named = write_env(
        tmp_path / "b.env", {**BACKUP_VARS, **_TS_KEY, "TAILSCALE_HOSTNAME": "grandma"}
    )

    first = _config(TAILSCALE_PROD, default)["services"]["tailscale"]["environment"]
    second = _config(TAILSCALE_PROD, named)["services"]["tailscale"]["environment"]

    assert first["TS_AUTH_ONCE"] == "true"
    assert first["TS_HOSTNAME"] == "evertold"
    assert second["TS_HOSTNAME"] == "grandma"


def test_tailscale_waits_for_app_healthy(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, **_TS_KEY})

    ts = _config(TAILSCALE_PROD, env)["services"]["tailscale"]

    assert ts["depends_on"]["app"]["condition"] == "service_healthy"


def test_serve_config_proxies_root_to_app_and_allows_funnel() -> None:
    doc = json.loads((REPO_ROOT / "ops" / "tailscale" / "serve.json").read_text(encoding="utf-8"))
    host = "${TS_CERT_DOMAIN}:443"

    assert doc["TCP"]["443"]["HTTPS"] is True
    assert doc["Web"][host]["Handlers"]["/"]["Proxy"] == "http://app:8000"
    assert doc["AllowFunnel"][host] is True


def test_proxy_overlay_publishes_loopback_only_and_honours_port(tmp_path: Path) -> None:
    default = write_env(tmp_path / "a.env", BACKUP_VARS)
    custom = write_env(tmp_path / "b.env", {**BACKUP_VARS, "EVERTOLD_PROXY_PORT": "9443"})

    for env, expected in ((default, "8081"), (custom, "9443")):
        ports = _config(PROXY_PROD, env)["services"]["app"]["ports"]
        assert len(ports) == 1
        assert ports[0]["published"] == expected
        assert ports[0]["host_ip"] == "127.0.0.1"


def test_proxy_overlay_forces_forwarded_and_leaves_hops_alone(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    overlay = yaml.safe_load((REPO_ROOT / "docker-compose.proxy.yml").read_text(encoding="utf-8"))
    env = write_env(tmp_path / "e.env", {**BACKUP_VARS, "EVERTOLD_TRUSTED_PROXY": "cloudflare"})

    app_env = _config(PROXY_PROD, env)["services"]["app"]["environment"]

    assert app_env["EVERTOLD_TRUSTED_PROXY"] == "forwarded"
    assert not any(
        item.startswith("EVERTOLD_TRUSTED_PROXY_HOPS")
        for item in overlay["services"]["app"]["environment"]
    )


def test_proxy_overlay_needs_no_ingress_secret_and_runs_no_sidecar(tmp_path: Path) -> None:
    env = write_env(tmp_path / "e.env", BACKUP_VARS)

    services = _config(PROXY_PROD, env)["services"]

    assert set(services) == {"app", "litestream", "backup"}
