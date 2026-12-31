"""Thin httpx wrapper over the app's /api/transcriber contract.

Never logs the token or transcript text.
"""

from __future__ import annotations

import enum
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import httpx

_API = "/api/transcriber"
_NO_LEASE = "0" * 36  # the server requires a lease id of exactly 36 characters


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


class Probe(enum.Enum):
    """What a connection check found."""

    ACCEPTED = "accepted"
    OFF = "off"
    REJECTED = "rejected"
    THROTTLED = "throttled"
    NOT_EVERTOLD = "not_evertold"
    UNREACHABLE = "unreachable"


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

    def probe(self) -> Probe:
        """Does the server take this token? Nothing is claimed.

        Asks for the audio of a job that does not exist: the server checks the token first and
        only then answers 409. A test `claim` would instead take a real recording and spend one
        of its attempts. An accepted probe does count as a worker having called.
        """
        try:
            resp = self._http.get(
                f"{_API}/jobs/connection-check/blob", params={"lease_id": _NO_LEASE}
            )
            status = resp.status_code
            if status == 409:
                return Probe.ACCEPTED
            if status == 401:
                return Probe.REJECTED
            if status == 429:
                return Probe.THROTTLED
            if status >= 500:
                return Probe.UNREACHABLE
            # 404 is also what any other web site says, so ask for something only we have.
            if status == 404 and self._is_evertold():
                return Probe.OFF
            return Probe.NOT_EVERTOLD
        except httpx.TransportError:
            return Probe.UNREACHABLE

    def _is_evertold(self) -> bool:
        resp = self._http.get("/api/health")
        if resp.status_code != 200:
            return False
        try:
            body = resp.json()
        except ValueError:
            return False
        return isinstance(body, dict) and "database" in body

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


def probe_server(base_url: str, token: str) -> Probe:
    """Open a client, probe, close. An address that cannot be parsed is unreachable.

    >>> probe_server("https://[bad", "t" * 40)
    <Probe.UNREACHABLE: 'unreachable'>
    """
    try:
        with closing(AppClient(base_url, token)) as client:
            return client.probe()
    # `UnicodeError`: a host name such as "family..example" fails in the IDNA encoding.
    except (httpx.InvalidURL, UnicodeError):
        return Probe.UNREACHABLE
