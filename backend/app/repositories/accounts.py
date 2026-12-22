from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Profile, User


def by_email(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email.strip().lower()))


def by_id(session: Session, user_id: UUID) -> User | None:
    return session.get(User, user_id)


def insert_account(session: Session, email: str, digest: str, profile: dict) -> User:
    user = User(email=email, password_hash=digest)
    session.add(user)
    session.flush()
    session.add(Profile(user_id=user.id, **profile))
    return user
