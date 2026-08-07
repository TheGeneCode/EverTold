"""The Steward's backup health screen: `GET /api/admin/backups/status` and the backup
status classification logic in `evertold.ops.backup_status`.

Tests `classify()` as a pure function with direct data, `read_target()` with JSON files in the
temp status dir, `read_all()` as an integration of both with settings thresholds, and the
endpoint via `client` with mocked steward auth.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from factories import login_as, make_journal, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.ops.backup_status import (
    LITESTREAM,
    RESTIC,
    Staleness,
    classify,
    overall,
    read_all,
    read_target,
)


def test_fresh_when_inside_threshold() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(minutes=10)
    threshold = timedelta(minutes=60)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.fresh
    assert age == 600


def test_late_between_one_and_two_thresholds() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(minutes=90)
    threshold = timedelta(minutes=60)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.late


def test_stale_past_two_thresholds() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(minutes=200)
    threshold = timedelta(minutes=60)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.stale


def test_boundary_exactly_at_threshold_is_fresh() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(seconds=3600)
    threshold = timedelta(seconds=3600)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.fresh


def test_boundary_exactly_at_double_threshold_is_late() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(seconds=7200)
    threshold = timedelta(seconds=3600)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.late
    assert age == 7200


def test_failed_run_is_stale_however_recent() -> None:
    now = datetime.now(UTC)
    finished_at = now - timedelta(seconds=1)
    threshold = timedelta(minutes=60)

    staleness, age = classify(finished_at=finished_at, ok=False, threshold=threshold, now=now)

    assert staleness == Staleness.stale


def test_future_timestamp_clamps_age_to_zero() -> None:
    now = datetime.now(UTC)
    finished_at = now + timedelta(minutes=10)
    threshold = timedelta(minutes=60)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.fresh
    assert age == 0


def test_missing_file_is_missing_not_fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    (tmp_path / "data" / "backup-status").mkdir(parents=True)

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing
    assert result.ok is False
    assert result.finished_at is None


def test_truncated_json_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").write_text('{"target": "restic"')

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing
    assert result.error is not None


def test_non_object_json_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").write_text("[]")

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing


def test_unparseable_timestamp_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    payload = '{"target": "restic", "finished_at": "yesterday", "ok": true}'
    (status_path / "restic.json").write_text(payload)

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing


def test_null_finished_at_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    payload = '{"target": "restic", "finished_at": null, "ok": true}'
    (status_path / "restic.json").write_text(payload)

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing


def test_naive_timestamp_is_treated_as_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    # Naive timestamp without Z
    payload = '{"target": "restic", "finished_at": "2026-08-01T12:00:00", "ok": true}'
    (status_path / "restic.json").write_text(payload)

    now = datetime.fromisoformat("2026-08-01T12:10:00").replace(tzinfo=UTC)
    result = read_target(RESTIC, threshold=timedelta(minutes=60), now=now)

    assert result.staleness == Staleness.fresh
    assert result.age_seconds == 600


def test_ok_field_must_be_literally_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    now = datetime.now(UTC)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = f'{{"target": "restic", "finished_at": "{ts}", "ok": "true"}}'
    (status_path / "restic.json").write_text(payload)

    result = read_target(RESTIC, threshold=timedelta(minutes=60), now=now)

    assert result.ok is False


def test_read_all_returns_both_targets_when_none_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    (tmp_path / "data" / "backup-status").mkdir(parents=True)

    result = read_all()

    assert len(result) == 2
    assert result[0].target == LITESTREAM
    assert result[0].staleness == Staleness.missing
    assert result[1].target == RESTIC
    assert result[1].staleness == Staleness.missing


def test_overall_is_the_worst_target() -> None:
    fresh = [
        type("Status", (), {"staleness": Staleness.fresh})(),
        type("Status", (), {"staleness": Staleness.stale})(),
    ]

    result = overall(fresh)

    assert result == Staleness.stale


def test_overall_of_empty_list_is_missing() -> None:
    result = overall([])

    assert result == Staleness.missing


def test_status_endpoint_requires_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.get("/api/admin/backups/status")

    assert response.status_code == 403


def test_status_endpoint_shape(
    tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    now = datetime.now(UTC)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    lit_payload = f'{{"target": "litestream", "finished_at": "{ts}", "ok": true}}'
    res_payload = f'{{"target": "restic", "finished_at": "{ts}", "ok": true}}'
    (status_path / "litestream.json").write_text(lit_payload)
    (status_path / "restic.json").write_text(res_payload)

    response = client.get("/api/admin/backups/status")

    assert response.status_code == 200
    body = response.json()
    assert len(body["targets"]) == 2
    assert body["overall"] == "fresh"


def test_status_endpoint_works_with_no_files(
    tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    (tmp_path / "data" / "backup-status").mkdir(parents=True)

    response = client.get("/api/admin/backups/status")

    assert response.status_code == 200
    body = response.json()
    assert len(body["targets"]) == 2
    assert all(t["staleness"] == "missing" for t in body["targets"])


# --- boundary/edge-case coverage added by QA pass -----------------------------------------


def test_zero_threshold_collapses_the_late_band_to_stale() -> None:
    """`limit*2 == 0` when threshold is zero: any positive age skips `late` entirely and
    lands straight on `stale`. Config bounds (`ge=5`/`ge=1`) keep a real threshold from ever
    reaching zero, but `classify` is a public pure function and must not divide-by/rely on a
    nonzero threshold to behave sanely."""
    now = datetime.now(UTC)
    threshold = timedelta(seconds=0)

    at_zero_age = classify(finished_at=now, ok=True, threshold=threshold, now=now)
    one_second_late = classify(
        finished_at=now - timedelta(seconds=1), ok=True, threshold=threshold, now=now
    )

    assert at_zero_age == (Staleness.fresh, 0)
    assert one_second_late == (Staleness.stale, 1)


def test_just_past_double_threshold_is_stale_not_late() -> None:
    now = datetime.now(UTC)
    threshold = timedelta(minutes=60)
    finished_at = now - timedelta(seconds=7201)

    staleness, age = classify(finished_at=finished_at, ok=True, threshold=threshold, now=now)

    assert staleness == Staleness.stale
    assert age == 7201


def test_failed_run_with_no_timestamp_is_missing_not_stale() -> None:
    """`finished_at is None` is checked before `ok`: a failure report with no usable
    timestamp must not be misreported as a recent failure."""
    staleness, age = classify(
        finished_at=None, ok=False, threshold=timedelta(minutes=60), now=datetime.now(UTC)
    )

    assert staleness == Staleness.missing
    assert age is None


def test_missing_finished_at_key_entirely_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Distinct from the `null`-value case already covered: the key can be absent outright."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").write_text('{"target": "restic", "ok": true}')

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing
    assert result.finished_at is None


def test_non_string_finished_at_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A numeric (epoch) timestamp is not the sidecars' contract and must degrade cleanly,
    not raise inside `datetime.fromisoformat`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").write_text('{"finished_at": 1735689600, "ok": true}')

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing


def test_non_utc_offset_timestamp_is_honored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_parse_timestamp` only defaults *naive* timestamps to UTC; an explicit non-UTC offset
    must be respected, not overwritten."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    # 12:00+02:00 is 10:00 UTC.
    payload = '{"finished_at": "2026-08-01T12:00:00+02:00", "ok": true}'
    (status_path / "restic.json").write_text(payload)

    now = datetime(2026, 8, 1, 10, 10, 0, tzinfo=UTC)
    result = read_target(RESTIC, threshold=timedelta(minutes=60), now=now)

    assert result.staleness == Staleness.fresh
    assert result.age_seconds == 600


def test_ok_field_int_one_is_not_literally_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`payload.get("ok") is True` is an identity check, not a truthiness check: `1 is True`
    is `False` in Python even though `1 == True`. A future refactor to `bool(payload.get("ok"))`
    would silently launder a truthy-but-wrong `ok` value into a real success."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    now = datetime.now(UTC)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    (status_path / "restic.json").write_text(f'{{"finished_at": "{ts}", "ok": 1}}')

    result = read_target(RESTIC, threshold=timedelta(minutes=60), now=now)

    assert result.ok is False
    assert result.staleness == Staleness.stale


def test_wrong_type_repository_and_error_are_coerced_to_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    now = datetime.now(UTC)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = (
        f'{{"finished_at": "{ts}", "ok": true, "repository": 12345, "error": {{"code": 500}}}}'
    )
    (status_path / "restic.json").write_text(payload)

    result = read_target(RESTIC, threshold=timedelta(minutes=60), now=now)

    assert result.repository is None
    assert result.error is None
    assert result.staleness == Staleness.fresh


def test_empty_file_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 0-byte file is valid on disk but not valid JSON — distinct from the truncated-braces
    case already covered, since an empty string hits a different point in the JSON parser."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").write_text("")

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing
    assert result.error is not None


def test_status_dir_entirely_absent_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not just the file absent — the whole `backup-status/` directory never created (e.g. a
    fresh install before either sidecar has run once)."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing


def test_status_path_is_a_directory_degrades_to_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory sitting where the sidecar expects to write its file (e.g. a botched mount)
    raises `IsADirectoryError`/`PermissionError`, both `OSError` subclasses — must still
    degrade to `missing`, not bubble up as a 500."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    status_path = tmp_path / "data" / "backup-status"
    status_path.mkdir(parents=True)
    (status_path / "restic.json").mkdir()

    result = read_target(RESTIC, threshold=timedelta(minutes=60))

    assert result.staleness == Staleness.missing
    assert result.error is not None


def test_read_all_uses_configured_thresholds_in_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", "15")
    monkeypatch.setenv("EVERTOLD_BACKUP_RESTIC_STALE_HOURS", "2")
    get_settings.cache_clear()
    (tmp_path / "data" / "backup-status").mkdir(parents=True)

    result = read_all()

    by_target = {s.target: s for s in result}
    assert by_target[LITESTREAM].threshold_seconds == 15 * 60
    assert by_target[RESTIC].threshold_seconds == 2 * 3600


def test_status_endpoint_rejects_post(client: TestClient) -> None:
    steward_client(client)

    response = client.post("/api/admin/backups/status")

    assert response.status_code == 405


def test_status_endpoint_rejects_put(client: TestClient) -> None:
    steward_client(client)

    response = client.put("/api/admin/backups/status")

    assert response.status_code == 405
