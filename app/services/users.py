"""User management and authentication. Routes call these; they contain the rules."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.auth import passwords
from app.extensions import db
from app.models import Role, User

log = logging.getLogger(__name__)

MAX_FAILED_LOGINS = 5
LOCK_DURATION = timedelta(minutes=5)
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")


class UserError(Exception):
    """A rule was broken. The message is safe to show to the person using the app."""


def now() -> datetime:
    return datetime.now(UTC)


def find_by_username(username: str) -> User | None:
    return db.session.scalar(select(User).where(func.lower(User.username) == username.lower()))


def create_user(
    *,
    username: str,
    full_name: str,
    role: Role,
    password: str,
    must_change_password: bool = True,
) -> User:
    username = username.strip()
    if not USERNAME_RE.match(username):
        raise UserError("Username: 3-64 characters, letters, digits, dot, dash or underscore.")
    if not full_name.strip():
        raise UserError("Full name is required.")
    if problems := passwords.password_problems(password, username=username):
        raise UserError(" ".join(problems))
    user = User(
        username=username,
        full_name=full_name.strip(),
        role=role,
        password_hash=passwords.hash_password(password),
        must_change_password=must_change_password,
    )
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise UserError(f"The username '{username}' is already taken.") from exc
    return user


def _active_admin_count() -> int:
    return (
        db.session.scalar(
            select(func.count()).select_from(User).where(User.role == Role.ADMIN, User.is_active)
        )
        or 0
    )


def update_user(*, user: User, actor: User, full_name: str, role: Role, is_active: bool) -> None:
    if not full_name.strip():
        raise UserError("Full name is required.")
    losing_admin = (
        user.role is Role.ADMIN and user.is_active and (role is not Role.ADMIN or not is_active)
    )
    if losing_admin:
        if user.id == actor.id:
            raise UserError("You cannot remove your own admin access or deactivate yourself.")
        if _active_admin_count() <= 1:
            raise UserError("There must be at least one active admin.")
    user.full_name = full_name.strip()
    user.role = role
    user.is_active = is_active
    db.session.commit()


def set_password(user: User, new_password: str, *, must_change: bool) -> None:
    if problems := passwords.password_problems(new_password, username=user.username):
        raise UserError(" ".join(problems))
    user.password_hash = passwords.hash_password(new_password)
    user.must_change_password = must_change
    user.failed_logins = 0
    user.locked_until = None
    db.session.commit()


@dataclass(frozen=True)
class AuthResult:
    user: User | None

    @property
    def ok(self) -> bool:
        return self.user is not None


def authenticate(username: str, password: str) -> AuthResult:
    """Check credentials. The caller shows one generic message for every failure, so the
    response never reveals whether the username exists, is locked, or is deactivated."""
    password = password[: passwords.MAX_LENGTH + 1]
    user = db.session.scalar(
        select(User).where(func.lower(User.username) == username.strip().lower()).with_for_update()
    )
    if user is None:
        passwords.verify_dummy(password)
        db.session.rollback()
        return AuthResult(None)

    current = now()
    if user.locked_until and user.locked_until > current:
        log.warning("login rejected (locked) user=%r", user.username)
        db.session.rollback()
        return AuthResult(None)

    if not passwords.verify_password(user.password_hash, password):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until = current + LOCK_DURATION
            user.failed_logins = 0
            log.warning("account locked after repeated failures user=%r", user.username)
        db.session.commit()
        return AuthResult(None)

    if not user.is_active:
        log.warning("login rejected (deactivated) user=%r", user.username)
        db.session.rollback()
        return AuthResult(None)

    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = current
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    db.session.commit()
    return AuthResult(user)
