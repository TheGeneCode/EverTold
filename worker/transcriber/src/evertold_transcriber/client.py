"""Thin httpx wrapper over the app's /api/transcriber contract.

Never logs the token or transcript text.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

_API = "/api/transcriber"


@dataclass(frozen=True)
class Job:
    attachment_id: str
    lease_id: str
    mime: str
    size_bytes: int


class LeaseLost(Exception):
    """409: the lease expired or was taken over; drop the job."""


class TranscriptionOff(Exception):
    """404: transcription is off on the server (switch off, or no token configured)."""


class AppClient:
    def __init__(
        self, base_url: str, token: str, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "evertold-transcriber"},
            timeout=httpx.Timeout(30.0, read=300.0),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code == 409:
            raise LeaseLost
        resp.raise_for_status()

    def claim(self) -> Job | None:
        resp = self._http.post(f"{_API}/claim")
        if resp.status_code == 204:
            return None
        if resp.status_code == 404:
            raise TranscriptionOff
        resp.raise_for_status()
        body = resp.json()
        return Job(
            attachment_id=str(body["attachment_id"]),
            lease_id=str(body["lease_id"]),
            mime=str(body["mime"]),
            size_bytes=int(body["size_bytes"]),
        )

    def download(self, job: Job, dest: Path) -> None:
        with self._http.stream(
            "GET", f"{_API}/jobs/{job.attachment_id}/blob", params={"lease_id": job.lease_id}
        ) as resp:
            if resp.status_code == 409:
                raise LeaseLost
            resp.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    fh.write(chunk)

    def complete(self, job: Job, transcript: str, duration_ms: int | None, engine: str) -> None:
        resp = self._http.post(
            f"{_API}/jobs/{job.attachment_id}/result",
            json={
                "lease_id": job.lease_id,
                "transcript": transcript,
                "duration_ms": duration_ms,
                "engine": engine,
            },
        )
        self._check(resp)

    def fail(self, job: Job, reason: str) -> None:
        resp = self._http.post(
            f"{_API}/jobs/{job.attachment_id}/fail",
            json={"lease_id": job.lease_id, "reason": reason},
        )
        self._check(resp)
