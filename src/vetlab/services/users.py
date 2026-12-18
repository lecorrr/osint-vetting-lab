"""Users and their API keys.

Keys are random 256-bit tokens shown once and stored as SHA-256 hashes. A fast hash is
right for keys this long: there is nothing to guess, unlike a password. Accounts are
disabled, never deleted, so the audit log always resolves who acted.
"""

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.db.tables import User
from vetlab.errors import AuthenticationError, ConflictError, InvalidInputError, NotFoundError
from vetlab.services import audit

KEY_PREFIX = "vl_"
_USERNAME = re.compile(r"[a-z][a-z0-9._-]{2,63}")


class Role(StrEnum):
    ANALYST = "analyst"
    SUPERVISOR = "supervisor"


@dataclass(frozen=True)
class Actor:
    id: uuid.UUID
    username: str
    role: Role

    @property
    def is_supervisor(self) -> bool:
        return self.role is Role.SUPERVISOR


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def create_user(session: Session, username: str, role: Role, now: datetime) -> tuple[Actor, str]:
    """Create a user and return them with their key, which is not stored anywhere."""
    if not _USERNAME.fullmatch(username):
        raise InvalidInputError(
            "a username is 3-64 characters: lower-case letters, digits, '.', '_' or '-', "
            "starting with a letter"
        )
    if session.scalar(select(User.id).where(User.username == username)):
        raise ConflictError(f"user {username!r} already exists")
    key = _new_key()
    user = User(
        id=uuid.uuid4(),
        username=username,
        role=role.value,
        key_hash=hash_key(key),
        active=True,
        created_at=now,
    )
    session.add(user)
    session.flush()
    audit.append(
        session,
        actor_id=None,
        action="user.created",
        case_id=None,
        details={"user_id": str(user.id), "role": role.value},
        now=now,
    )
    return Actor(user.id, user.username, role), key


def authenticate(session: Session, key: str) -> Actor:
    if not key.startswith(KEY_PREFIX):
        raise AuthenticationError("not a valid API key")
    user = session.scalars(select(User).where(User.key_hash == hash_key(key))).one_or_none()
    if user is None or not user.active:
        raise AuthenticationError("not a valid API key")
    return Actor(user.id, user.username, Role(user.role))


def find_user(session: Session, username: str) -> Actor:
    user = session.scalars(select(User).where(User.username == username)).one_or_none()
    if user is None:
        raise NotFoundError(f"no user {username!r}")
    return Actor(user.id, user.username, Role(user.role))


def rotate_key(session: Session, username: str, now: datetime) -> str:
    user = session.scalars(select(User).where(User.username == username)).one_or_none()
    if user is None:
        raise NotFoundError(f"no user {username!r}")
    key = _new_key()
    user.key_hash = hash_key(key)
    audit.append(
        session,
        actor_id=None,
        action="user.key_rotated",
        case_id=None,
        details={"user_id": str(user.id)},
        now=now,
    )
    return key


def set_active(session: Session, username: str, active: bool, now: datetime) -> None:
    user = session.scalars(select(User).where(User.username == username)).one_or_none()
    if user is None:
        raise NotFoundError(f"no user {username!r}")
    user.active = active
    audit.append(
        session,
        actor_id=None,
        action="user.enabled" if active else "user.disabled",
        case_id=None,
        details={"user_id": str(user.id)},
        now=now,
    )
