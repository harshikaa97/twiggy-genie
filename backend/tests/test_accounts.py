import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import get_session
from app.core.security import signing_key, verify_password
from app.main import create_app
from app.models import Profile, User

SIGNUP = dict(
    email=" Example@Example.COM ",
    password="test-password",
    name=" Example ",
    city=" pune ",
    diet=" VEG ",
    allergens=[" peanuts ", "Tree Nuts", "tree_nuts", "milk", "eggs", "soya"],
)
EVAL = dict(city="Bengaluru", diet="veg", allergens=[])


@pytest.fixture
def api():
    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    User.__table__.create(engine)
    Profile.__table__.create(engine)
    settings = Settings(_env_file=None, jwt_secret_key=secrets.token_urlsafe(48))
    app = create_app(settings)

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    with TestClient(app) as client:
        yield client, engine, settings
    engine.dispose()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_account_lifecycle(api):
    client, engine, _ = api
    response = client.post("/api/auth/signup", json=SIGNUP)
    assert response.status_code == 201
    assert set(response.json()) == {"access_token", "token_type"}
    headers = bearer(response.json()["access_token"])
    me = client.get("/api/auth/me", headers=headers).json()
    assert set(me) == {"id", "email"} and me["email"] == "example@example.com"
    with Session(engine) as db:
        user = db.scalars(sa.select(User)).one()
        assert user.password_hash.startswith("$argon2") and verify_password(
            SIGNUP["password"], user.password_hash
        )
    assert client.post("/api/auth/signup", json=SIGNUP | {"email": me["email"]}).status_code == 409
    credentials = {key: SIGNUP[key] for key in ("email", "password")}
    token = client.post("/api/auth/login", json=credentials).json()["access_token"]
    assert client.get("/api/auth/me", headers=bearer(token)).json() == me
    wrong, unknown = [
        client.post("/api/auth/login", json=credentials | change)
        for change in ({"password": "incorrect!"}, {"email": "absent@example.com"})
    ]
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()
    profile = client.get("/api/profile", headers=headers).json()
    assert profile["allergens"] == ["peanut", "tree_nut", "dairy", "egg", "soy"]
    assert profile["name"] == "Example" and profile["city"] == "Pune" and profile["diet"] == "veg"


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval(api, diet):
    client, _, _ = api
    response = client.post("/api/eval/token", json=EVAL | {"diet": diet})
    assert response.status_code == 200 and set(response.json()) == {"token"}
    headers = bearer(response.json()["token"])
    assert client.get("/api/auth/me", headers=headers).json()["email"].endswith("@eval.invalid")
    assert client.get("/api/profile", headers=headers).json() == dict(
        name="Evaluation user",
        city="Bengaluru",
        diet=diet,
        allergens=[],
        default_budget="500.00",
        address=None,
        latitude=12.9716,
        longitude=77.5946,
    )


def test_isolation_and_location(api):
    client, _, _ = api
    a, b = [
        bearer(client.post("/api/eval/token", json=EVAL | {"budget": 250}).json()["token"])
        for _ in range(2)
    ]
    assert a != b
    assert (
        client.get("/api/auth/me", headers=a).json()["id"]
        != client.get("/api/auth/me", headers=b).json()["id"]
    )
    for change in ({"city": "Delhi"}, {"address": "New street"}):
        client.patch(
            "/api/profile", headers=a, json={"latitude": 10, "longitude": 20}
        ).raise_for_status()
        profile = client.patch(
            "/api/profile", headers=a, json=change | {"allergens": ["milk"]}
        ).json()
        assert (
            profile["latitude"] is None
            and profile["longitude"] is None
            and profile["allergens"] == ["dairy"]
        )
        assert profile["default_budget"] == "250.00"
    assert client.get("/api/profile", headers=b).json()["allergens"] == []
    assert (
        client.patch("/api/profile", headers=a, json={"user_id": str(uuid4())}).status_code == 422
    )


@pytest.mark.parametrize(
    "change",
    [
        {"diet": "egg"},
        {"city": "Paris"},
        {"budget": -1},
        {"budget": "NaN"},
        {"allergens": ["sesame"]},
        {"allergens": None},
    ],
)
def test_validation(api, change):
    client, _, _ = api
    result = client.post("/api/eval/token", json=EVAL | change)
    assert result.status_code == 422 and result.json()["error"]["fields"]
    headers = bearer(client.post("/api/eval/token", json=EVAL).json()["token"])
    patch = {("default_budget" if k == "budget" else k): v for k, v in change.items()}
    assert client.patch("/api/profile", headers=headers, json=patch).status_code == 422


def test_required_and_bounds(api):
    client, _, _ = api
    assert client.post("/api/eval/token", json={"city": "Delhi", "diet": "jain"}).status_code == 422
    for change in (
        {"email": "invalid"},
        {"password": "short"},
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": 181},
        {"latitude": 0},
        {"name": "x" * 121},
    ):
        assert client.post("/api/auth/signup", json=SIGNUP | change).status_code == 422


def test_rejected_bearers(api):
    client, _, settings = api
    now = datetime.now(UTC)
    claims = {"sub": str(uuid4()), "iat": now, "exp": now + timedelta(minutes=5)}
    key = signing_key(settings)
    valid_unknown = jwt.encode(claims, key, algorithm="HS256")
    expired = jwt.encode(claims | {"exp": now - timedelta(seconds=1)}, key, algorithm="HS256")
    other_key = jwt.encode(claims, secrets.token_urlsafe(48), algorithm="HS256")
    for headers in ({}, bearer("bad"), bearer(expired), bearer(other_key), bearer(valid_unknown)):
        for path in ("/api/profile", "/api/auth/me"):
            response = client.get(path, headers=headers)
            assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"


def test_placeholder_secret():
    with pytest.raises(ValueError):
        signing_key(
            Settings(
                _env_file=None,
                app_env="production",
                jwt_secret_key="replace-with-a-random-key-before-deployment",
            )
        )


def test_concurrent_signup(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.services.accounts import DuplicateEmail, register

    engine = sa.create_engine(sa.URL.create("sqlite", database=str(tmp_path / "accounts.db")))
    User.__table__.create(engine)
    Profile.__table__.create(engine)
    gate = Barrier(2)
    settings = Settings(_env_file=None, jwt_secret_key=secrets.token_urlsafe(48))
    profile = dict(name="Example", city="Pune", diet="veg", allergens=[])

    def signup():
        with Session(engine) as session:
            gate.wait(timeout=10)
            try:
                register(session, settings, "test@example.com", "test-password", profile)
            except DuplicateEmail:
                return False
            return True

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(signup) for _ in range(2)]
            assert sorted(f.result() for f in results) == [False, True]
        with Session(engine) as session:
            assert (
                session.scalars(sa.select(Profile)).one().user_id
                == session.scalars(sa.select(User)).one().id
            )
    finally:
        engine.dispose()


def test_login_uses_equivalent_verification(api, monkeypatch):
    from unittest.mock import Mock

    from app.services import accounts

    client, _, _ = api
    client.post("/api/auth/signup", json=SIGNUP).raise_for_status()
    spy = Mock(wraps=verify_password)
    monkeypatch.setattr(accounts, "verify_password", spy)
    for email in (SIGNUP["email"], "absent@example.com", "absent@example.com"):
        response = client.post("/api/auth/login", json={"email": email, "password": "incorrect!"})
        assert response.status_code == 401
    assert spy.call_count == 3
    real, dummy, reused = [call.args[1] for call in spy.call_args_list]
    assert dummy == reused and real != dummy
    assert real.split("$")[:4] == dummy.split("$")[:4]
    spy.return_value = True
    assert (
        client.post(
            "/api/auth/login", json={"email": "absent@example.com", "password": "incorrect!"}
        ).status_code
        == 401
    )


def test_missing_profile(api):
    client, engine, _ = api
    headers = bearer(client.post("/api/eval/token", json=EVAL).json()["token"])
    with engine.begin() as conn:
        conn.execute(sa.delete(Profile))
    response = client.get("/api/profile", headers=headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "profile_not_found"


def test_hash_before_transaction(api, monkeypatch):
    from app.schemas.auth import EvalTokenRequest
    from app.services import accounts

    _, engine, settings = api
    with Session(engine) as session:
        original = accounts.hash_password

        def observed(password):
            assert not session.in_transaction()
            return original(password)

        monkeypatch.setattr(accounts, "hash_password", observed)
        accounts.evaluation(session, settings, EvalTokenRequest(**EVAL))
        assert not session.in_transaction()


def test_city_mapping():
    from app.schemas.auth import EvalTokenRequest
    from app.services.accounts import CENTRES

    cities = EvalTokenRequest.model_json_schema()["properties"]["city"]["enum"]
    assert set(cities) == CENTRES.keys()
    assert all(-90 <= lat <= 90 and -180 <= lon <= 180 for lat, lon in CENTRES.values())


def test_dependency_cleanup(monkeypatch):
    from unittest.mock import MagicMock

    from app.core import database

    factory = MagicMock()
    monkeypatch.setattr(database, "Session", factory)
    monkeypatch.setattr(database, "get_engine", lambda: None)
    dependency = database.get_session()
    session = next(dependency)
    with pytest.raises(ValueError):
        dependency.throw(ValueError())
    session.rollback.assert_called_once_with()
    session.commit.assert_not_called()
    factory.return_value.__exit__.assert_called_once()


def test_startup_key_policy():
    for key in (None, "weak", "replace-with-a-secure-random-signing-key"):
        with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
            create_app(Settings(_env_file=None, app_env="production", jwt_secret_key=key))
    create_app(
        Settings(_env_file=None, app_env="production", jwt_secret_key=secrets.token_urlsafe(48))
    )
    dev = Settings(_env_file=None, app_env="development", jwt_secret_key=None)
    assert TestClient(create_app(dev)).get("/health").status_code == 200
    with pytest.raises(ValueError):
        signing_key(dev)


def test_safe_exception_logging(caplog):
    app = create_app(Settings(_env_file=None, app_env="development"))

    @app.post("/failure/{item}")
    def failure(item: str):
        raise sa.exc.StatementError(
            "private-db-message",
            "private-sql",
            {"secret": "private-parameter"},
            ValueError("private-cause"),
        )

    result = TestClient(app).post(
        "/failure/private-path?private-query",
        json={"password": "private-password"},
        headers={"Authorization": "Bearer private-token"},
    )
    assert result.status_code == 500 and result.json() == {"error": {"code": "internal_error"}}
    logged = "\n".join(record.getMessage() for record in caplog.records if record.name == "twiggy")
    assert (
        "POST /failure/{item}" in logged and "in failure" in logged and "StatementError" in logged
    )
    assert "private-" not in logged


def test_unknown_http_exception_is_sanitized(api):
    client, _, _ = api

    @client.app.get("/test/unknown-http-error")
    def unknown_http_error():
        raise HTTPException(
            status_code=418,
            detail={
                "error": {"code": "private_code", "message": "password=do-not-expose"},
                "sql": "SELECT secret FROM users",
            },
        )

    response = client.get("/test/unknown-http-error")
    assert response.status_code == 418
    assert response.json() == {"error": {"code": "http_error", "status": 418}}
    assert "password" not in response.text and "SELECT" not in response.text


def test_approved_http_error_uses_fixed_safe_message(api):
    client, _, _ = api

    @client.app.get("/test/malicious-domain-error")
    def malicious_domain_error():
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "BUDGET_EXCEEDED",
                    "message": "password=do-not-expose",
                    "details": {"sql": "SELECT secret"},
                }
            },
        )

    response = client.get("/test/malicious-domain-error")
    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "BUDGET_EXCEEDED",
            "message": "Cart total exceeds hard budget.",
        }
    }
    assert "password" not in response.text and "SELECT" not in response.text
