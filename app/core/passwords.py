"""Password hashing with Argon2id.

Only the hash is stored. ``verify_password`` is constant-time, and
``burn_verification`` spends the same time when there is no account to check, so
response times do not reveal which email addresses exist.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("not-a-real-password")

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with weaker settings than today's."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def burn_verification(password: str) -> None:
    verify_password(_DUMMY_HASH, password)


def password_problem(password: str, email: str) -> str | None:
    """Why ``password`` is not acceptable, or ``None``."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Use at least {PASSWORD_MIN_LENGTH} characters"
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Use at most {PASSWORD_MAX_LENGTH} characters"
    if password.strip() != password:
        return "Do not start or end the password with a space"
    if password.casefold() in {email.casefold(), email.split("@")[0].casefold()}:
        return "Do not use your email address as the password"
    return None
