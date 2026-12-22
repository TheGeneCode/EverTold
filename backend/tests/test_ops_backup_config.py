"""Static guards on the backup sidecar's build and config files. Pure file reads (no docker,
no shell), so deliberately not `ops`-marked: they run in check-fast.

Both defects guarded here failed *silently* on a real NAS: a bind-mounted crontab owned by the
host user (BusyBox crond skips it, so no backup job ran) and a Litestream 0.5 config whose
retention keys sat where 0.5 ignores them (one startup WARN, no error).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _volume_targets(service: dict[str, Any]) -> list[str]:
    """Container-side targets of a compose service's volumes, short or long form."""
    targets: list[str] = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, str):
            parts = volume.split(":")
            targets.append(parts[1] if len(parts) > 1 else parts[0])
        elif isinstance(volume, dict) and "target" in volume:
            targets.append(str(volume["target"]))
    return targets


def test_backup_crontab_is_not_bind_mounted() -> None:
    """The crontab must come from the image (root-owned), never from the host checkout."""
    yaml = pytest.importorskip("yaml")
    compose_files = sorted(REPO_ROOT.glob("docker-compose*.yml"))
    assert compose_files, "no compose files found at the repo root"
    for path in compose_files:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for name, service in (doc.get("services") or {}).items():
            for target in _volume_targets(service or {}):
                assert not target.startswith("/etc/crontabs"), (
                    f"{path.name}: service {name!r} bind-mounts {target!r}; BusyBox crond "
                    "silently ignores a crontab not owned by root"
                )


def test_restore_drill_does_not_mount_crontab() -> None:
    """The drill's compose override merges volumes by target, so a crontab line there would
    put the bind mount back for the drill."""
    content = (REPO_ROOT / "scripts" / "restore-drill.sh").read_text(encoding="utf-8")
    assert "/etc/crontabs" not in content


def test_dockerfile_installs_root_owned_crontab() -> None:
    dockerfile = (REPO_ROOT / "ops" / "Dockerfile.backup").read_text(encoding="utf-8")
    assert "install -o root -g root -m 0600 /opt/backup/crontab /etc/crontabs/root" in dockerfile


def test_litestream_yml_uses_singular_replica_block_not_list() -> None:
    """Written for litestream 0.5.x. 0.3.x used a `replicas:` LIST, and a schema mismatch is
    accepted *silently*, replicating nothing. 0.5 also moved retention to a global `snapshot:`
    block; a `retention:` under `replica:` is ignored with only a startup WARN."""
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((REPO_ROOT / "ops" / "litestream.yml").read_text(encoding="utf-8"))

    assert len(doc["dbs"]) == 1
    db = doc["dbs"][0]
    assert db["path"] == "/data/evertold.db"
    assert isinstance(db["replica"], dict), "replica must be a singular block, not a list"
    assert "replicas" not in db, "the old 0.3.x plural key must not reappear"
    assert db["replica"]["type"] == "file"
    for key in ("retention", "retention-check-interval"):
        assert key not in db["replica"], f"0.5 ignores replica-level {key!r}"
    assert doc["snapshot"]["retention"] == "24h"
    assert doc["snapshot"]["interval"] == "24h"
