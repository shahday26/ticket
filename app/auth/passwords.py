"""Password hashing (Argon2id) and the password policy.

The policy follows NIST SP 800-63B: length matters, composition rules do not.
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 12
MAX_LENGTH = 128  # stops someone from sending megabytes to the hasher

# argon2-cffi defaults are the RFC 9106 low-memory profile (Argon2id).
_hasher = PasswordHasher()
# Verified against when the username does not exist, so a miss takes as long as a hit.
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def verify_dummy(password: str) -> None:
    verify_password(_DUMMY_HASH, password)


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def password_problems(password: str, *, username: str = "") -> list[str]:
    """Return what is wrong with a new password (empty list = acceptable)."""
    problems: list[str] = []
    if len(password) < MIN_LENGTH:
        problems.append(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        problems.append(f"Use at most {MAX_LENGTH} characters.")
    if username and password.lower() == username.lower():
        problems.append("The password cannot be the same as the username.")
    if password.strip() != password:
        problems.append("The password cannot start or end with a space.")
    return problems
