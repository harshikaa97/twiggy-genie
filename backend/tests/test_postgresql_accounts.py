"""Opt-in PostgreSQL tests; never use application credentials as a fallback."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import database_url
from app.models import Profile, User
from app.services.accounts import DuplicateEmail, register


@pytest.fixture
def pg():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("TEST_DATABASE_URL not configured (dedicated local PostgreSQL required)")
    url = sa.engine.make_url(raw)
    if (
        url.drivername not in {"postgresql", "postgresql+psycopg"}
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or url.query
        or not (url.database or "").endswith("_test")
        or url.database == database_url().database
    ):
        pytest.fail(
            "Refusing unsafe TEST_DATABASE_URL (local, distinct *_test database required)",
            pytrace=False,
        )
    schema = "auth_test_" + uuid4().hex
    engine = sa.create_engine(
        url.set(drivername="postgresql+psycopg"),
        hide_parameters=True,
        connect_args={"options": "-csearch_path=" + schema},
    )
    try:
        with engine.begin() as conn:
            if conn.scalar(sa.text("SELECT current_database()")) != url.database:
                pytest.fail("Unexpected integration database")
            conn.execute(sa.schema.CreateSchema(schema))
            User.__table__.create(conn)
            Profile.__table__.create(conn)
        try:
            yield engine
        finally:
            with engine.begin() as conn:
                conn.execute(sa.schema.DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def test_postgres_profile_constraint(pg):
    with Session(pg) as db:
        user = User(email="constraint@example.com", password_hash="unused")
        db.add(user)
        db.flush()
        profile = Profile(user_id=user.id, name="Test", city="Delhi", diet="veg", allergens=[])
        db.add(profile)
        db.flush()
        profile.allergens = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
        db.flush()
        for invalid in (["unknown"], [None], ["egg", None], None):
            with pytest.raises(sa.exc.IntegrityError) as error, db.begin_nested():
                profile.allergens = invalid
                db.flush()
            if invalid is not None:
                assert error.value.orig.diag.constraint_name == "ck_profiles_allergen_tokens"
            else:
                assert error.value.orig.sqlstate == "23502"


def test_postgres_duplicate_signup(pg):
    gate = Barrier(2)
    settings = Settings(_env_file=None, jwt_secret_key=secrets.token_urlsafe(48))

    def create():
        with Session(pg) as db:
            gate.wait(timeout=10)
            try:
                register(
                    db,
                    settings,
                    "race@example.com",
                    "test-password",
                    dict(name="Test", city="Pune", diet="veg", allergens=[]),
                )
            except DuplicateEmail:
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create) for _ in range(2)]
        assert sorted(f.result() for f in futures) == [False, True]
    with Session(pg) as db:
        assert db.scalars(sa.select(Profile)).one().user_id == db.scalars(sa.select(User)).one().id
