"""`scripts/prod-compose-args.sh`: turns EVERTOLD_INGRESS into the production `-f` list."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from compose_support import REPO_ROOT
from script_support import BASH, posix_path

pytestmark = pytest.mark.ops

SCRIPT = posix_path(REPO_ROOT / "scripts" / "prod-compose-args.sh")


def _run(
    *args: str,
    cwd: Path | None = None,
    ingress: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "EVERTOLD_INGRESS"}
    if ingress is not None:
        env["EVERTOLD_INGRESS"] = ingress
    return subprocess.run(
        [BASH, SCRIPT, *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _with_env(
    tmp_path: Path, content: str, ingress: str | None = None
) -> subprocess.CompletedProcess[str]:
    (tmp_path / ".env").write_bytes(content.encode("utf-8"))
    return _run(str(tmp_path), ingress=ingress)


def test_defaults_to_cloudflare_without_env_file(tmp_path: Path) -> None:
    result = _run(str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith(f"-f {tmp_path}/docker-compose.cloudflare.yml")


def test_reads_ingress_from_env_file(tmp_path: Path) -> None:
    result = _with_env(tmp_path, "EVERTOLD_INGRESS=cloudflare\n")

    assert result.returncode == 0, result.stderr
    assert "docker-compose.cloudflare.yml" in result.stdout


def test_crlf_and_quotes_are_stripped(tmp_path: Path) -> None:
    result = _with_env(tmp_path, 'EVERTOLD_INGRESS="cloudflare"\r\n')

    assert result.returncode == 0, result.stderr
    assert "docker-compose.cloudflare.yml" in result.stdout
    assert "\r" not in result.stdout


def test_blank_value_means_default(tmp_path: Path) -> None:
    result = _with_env(tmp_path, "EVERTOLD_INGRESS=\n")

    assert result.returncode == 0, result.stderr
    assert "docker-compose.cloudflare.yml" in result.stdout


def test_unknown_value_fails_and_prints_nothing_on_stdout(tmp_path: Path) -> None:
    result = _with_env(tmp_path, "EVERTOLD_INGRESS=caddy\n")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "caddy" in result.stderr
    assert "cloudflare" in result.stderr


def test_commented_line_is_ignored(tmp_path: Path) -> None:
    result = _with_env(tmp_path, "# EVERTOLD_INGRESS=caddy\n")

    assert result.returncode == 0, result.stderr
    assert "docker-compose.cloudflare.yml" in result.stdout


def test_exported_variable_beats_env_file(tmp_path: Path) -> None:
    result = _with_env(tmp_path, "EVERTOLD_INGRESS=caddy\n", ingress="cloudflare")

    assert result.returncode == 0, result.stderr
    assert "docker-compose.cloudflare.yml" in result.stdout


def test_dir_argument_prefixes_every_file_once(tmp_path: Path) -> None:
    result = _run(f"{tmp_path}/")

    assert result.returncode == 0, result.stderr
    paths = result.stdout.split()[1::2]
    assert [Path(p).name for p in paths] == [
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "docker-compose.cloudflare.yml",
    ]
    assert all(p.startswith(f"{tmp_path}/docker-compose") for p in paths)
    assert "//" not in result.stdout


def test_no_argument_prints_relative_paths(tmp_path: Path) -> None:
    result = _run(cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        "-f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.cloudflare.yml"
    )


@pytest.mark.parametrize("name", ["tailscale", "proxy"])
def test_accepts_tailscale_and_proxy(tmp_path: Path, name: str) -> None:
    result = _with_env(tmp_path, f"EVERTOLD_INGRESS={name}\n")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith(f"docker-compose.{name}.yml")


def test_list_prints_every_ingress() -> None:
    result = _run("--list")

    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:-1] == ["cloudflare", "tailscale", "proxy"]
