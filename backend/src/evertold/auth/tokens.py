"""Hashing for session, claim, and invite tokens.

Tokens are stored hashed so a database leak does not hand over live credentials.
"""

import hashlib


def hash_token(raw: str) -> str:
    """Hash a token for storage or lookup.

    SHA-256 rather than a password KDF on purpose: these are high-entropy random
    secrets, not user-chosen passwords, so there is no dictionary attack to slow down
    and a fast hash keeps per-request session lookup cheap. Argon2 is reserved for the
    Steward password (per ARCHITECTURE.md §Stack).
    """
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
