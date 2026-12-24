from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_session
from app.core.security import Unauthorized
from app.models import User
from app.schemas.auth import (
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfileResponse,
    ProfileUpdate,
    SignupRequest,
    TokenResponse,
    UserResponse,
)
from app.services import accounts

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings)]
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def bearer_user(db: DB, settings: Config, credentials: Credentials) -> User:
    if credentials is None:
        raise Unauthorized
    return accounts.authenticate_token(db, settings, credentials.credentials)


Identity = Annotated[User, Depends(bearer_user)]


@router.post("/auth/signup", status_code=201)
def signup(body: SignupRequest, db: DB, settings: Config) -> TokenResponse:
    token = accounts.register(
        db,
        settings,
        body.email,
        body.password.get_secret_value(),
        body.model_dump(exclude={"email", "password"}),
    )
    return TokenResponse(access_token=token)


@router.post("/auth/login")
def login(body: LoginRequest, db: DB, settings: Config) -> TokenResponse:
    return TokenResponse(access_token=accounts.login(db, settings, body))


@router.get("/auth/me", response_model=UserResponse)
def me(user: Identity):
    return user


@router.get("/profile", response_model=ProfileResponse)
def profile(db: DB, user: Identity):
    return accounts.current_profile(db, user)


@router.patch("/profile", response_model=ProfileResponse)
def patch(body: ProfileUpdate, db: DB, user: Identity):
    return accounts.update_profile(db, user, body)


@router.post("/eval/token")
def eval_token(body: EvalTokenRequest, db: DB, settings: Config) -> EvalTokenResponse:
    if not settings.evaluation_tokens_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return EvalTokenResponse(token=accounts.evaluation(db, settings, body))
