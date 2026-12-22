import secrets
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    Unauthorized,
    access_token,
    hash_password,
    token_subject,
    verify_password,
)
from app.models import Profile, User
from app.repositories.accounts import by_email, by_id, insert_account
from app.schemas.auth import EvalTokenRequest, LoginRequest, ProfileUpdate

_DUMMY_DIGEST = hash_password(secrets.token_urlsafe(32))

CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
}


class DuplicateEmail(Exception):
    pass


class ProfileNotFound(Exception):
    pass


class UnsupportedCity(Exception):
    pass


def register(session: Session, settings: Settings, email: str, password: str, profile: dict) -> str:
    digest = hash_password(password)
    try:
        with session.begin():
            user = insert_account(session, email, digest, profile)
            token = access_token(user.id, settings)
        return token
    except IntegrityError:
        if by_email(session, email) is not None:
            raise DuplicateEmail from None
        raise


def evaluation(session: Session, settings: Settings, request: EvalTokenRequest) -> str:
    try:
        latitude, longitude = CENTRES[request.city]
    except KeyError:
        raise UnsupportedCity from None
    profile = dict(
        name="Evaluation user",
        city=request.city,
        diet=request.diet,
        allergens=request.allergens,
        default_budget=request.budget,
        latitude=latitude,
        longitude=longitude,
    )
    return register(
        session, settings, f"{uuid4().hex}@eval.invalid", secrets.token_urlsafe(32), profile
    )


def login(session: Session, settings: Settings, request: LoginRequest) -> str:
    user = by_email(session, request.email)
    digest = user.password_hash if user is not None else _DUMMY_DIGEST
    valid = verify_password(request.password.get_secret_value(), digest)
    if user is None or not valid:
        raise Unauthorized
    return access_token(user.id, settings)


def authenticate_token(session: Session, settings: Settings, token: str) -> User:
    user = by_id(session, token_subject(token, settings))
    if user is None:
        raise Unauthorized
    return user


def current_profile(session: Session, user: User, *, lock: bool = False) -> Profile:
    profile = session.get(Profile, user.id, with_for_update=lock)
    if profile is None:
        raise ProfileNotFound
    return profile


def update_profile(session: Session, user: User, request: ProfileUpdate) -> Profile:
    profile = current_profile(session, user, lock=True)
    changes = request.model_dump(exclude_unset=True)
    if "latitude" not in changes and any(
        k in changes and changes[k] != getattr(profile, k) for k in ("city", "address")
    ):
        changes.update(latitude=None, longitude=None)
    for key, value in changes.items():
        setattr(profile, key, value)
    session.commit()
    return profile
