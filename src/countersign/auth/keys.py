"""API key format and hashing (ADR-0010).

A key is ``cs_<prefix>_<secret>``. The prefix is 8 random hex characters,
stored in clear to find the key's row and to name the key in the audit log.
The secret is 32 random bytes. Only SHA-256 of the whole key is stored.

SHA-256 rather than bcrypt or argon2: slow hashes defend guessable human
passwords. A 256-bit random secret cannot be guessed, so a slow hash would
cost time on every request and add a dependency for no protection.
"""

from __future__ import annotations

import hashlib
import re
import secrets

SCHEME = "cs"
_KEY = re.compile(r"^cs_([0-9a-f]{8})_([A-Za-z0-9_-]{43})$")


def generate_key() -> tuple[str, str]:
    """A new random key and its prefix: ``(raw_key, prefix)``."""
    prefix = secrets.token_hex(4)
    return f"{SCHEME}_{prefix}_{secrets.token_urlsafe(32)}", prefix


def hash_key(raw_key: str) -> str:
    """The stored form of a key: SHA-256, hex."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def parse_prefix(raw_key: str) -> str | None:
    """The key's prefix, or None if it is not shaped like one of our keys."""
    match = _KEY.match(raw_key)
    return match.group(1) if match else None
