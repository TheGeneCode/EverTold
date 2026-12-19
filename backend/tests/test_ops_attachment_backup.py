"""Pin the two ops facts the attachment substrate depends on.

Neither is enforced by any code — they are properties of two config files — so they are
exactly the kind of thing a later, reasonable-looking edit removes silently. A family
discovers the loss when they try to restore.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_restic_snapshot_does_not_exclude_attachments() -> None:
    """`ops/backup/restic-backup.sh` must snapshot `/data` whole, with no `--exclude` naming
    `attachments`. Adding one would mean the family's photographs have no off-site copy at
    all, because Litestream does not carry files — it only replicates the database."""
    content = (REPO_ROOT / "ops" / "backup" / "restic-backup.sh").read_text(encoding="utf-8")

    # The script wraps restic in `run_restic "<what failed>" backup ...`.
    assert "backup /data /backup/litestream" in content
    exclude_lines = [line for line in content.splitlines() if line.strip().startswith("--exclude")]
    assert exclude_lines, "expected at least one --exclude line in the backup command"
    assert not any("attachments" in line for line in exclude_lines), (
        "an --exclude line mentions 'attachments' — this would silently stop replicating the "
        "family's photographs and voice recordings off-site, since Litestream does not carry "
        "attachment files"
    )


def test_litestream_config_replicates_only_the_database() -> None:
    """`ops/litestream.yml` must name only `/data/evertold.db` in its `dbs:` section, with no
    reference to `attachments`. If one is ever added, Litestream will not replicate it — it
    is a SQLite replicator — and the config becomes misleading; the covering layer is restic."""
    content = (REPO_ROOT / "ops" / "litestream.yml").read_text(encoding="utf-8")

    assert "/data/evertold.db" in content
    assert "attachments" not in content, (
        "litestream.yml references 'attachments' — Litestream is a SQLite replicator and "
        "cannot carry files; this config would be misleading about who covers the blob store "
        "(restic does)"
    )
