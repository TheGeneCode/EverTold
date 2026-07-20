"""Argon2 password hashing — Steward passwords only.

Deliberately NOT `hash_token()` (sha256): a human-chosen password needs a slow KDF to make
a dictionary attack expensive. The inverse is also true — do not route high-entropy session
or link tokens through here; see `auth/tokens.py`.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# argon2-cffi's defaults track the RFC 9106 low-memory profile and are appropriate for a
# single-family NAS deployment. Kept in one place so a future tuning pass has one dial.
_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 12

# A real hash to verify against when the account has no password, so the absent-account and
# wrong-password paths cost the same time and reveal nothing by how fast they answer.
_DUMMY_HASH = _hasher.hash("evertold-timing-equalizer")


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(stored_hash: str | None, raw: str) -> bool:
    """Whether `raw` matches `stored_hash`. False for a person with no password at all.

    Every non-Steward has `password_hash IS NULL` and must never authenticate here; that
    branch still burns a full argon2 verification so login timing stays flat.
    """
    candidate = stored_hash if stored_hash is not None else _DUMMY_HASH
    try:
        matched = _hasher.verify(candidate, raw)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False
    return matched and stored_hash is not None


def needs_rehash(stored_hash: str) -> bool:
    """Whether the hash was made with weaker parameters than the current policy."""
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except InvalidHashError:
        # A corrupt or foreign hash can never verify, so there is nothing to re-hash to;
        # saying "no" keeps the login path from raising on a row it will reject anyway.
        return False
