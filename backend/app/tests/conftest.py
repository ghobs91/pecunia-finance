"""Shared test fixtures.

The DATABASE_URL env var must be set before app imports, so it is done at
the very top of this module. Tests default to a local Postgres test DB
(postgresql://pecunia:...@localhost:5432/pecunia_test).
"""

import os

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg2://pecunia:change_me_dev_only@localhost:5432/pecunia_test",
)
os.environ.setdefault("JOBS_ENABLED", "false")
os.environ.setdefault("LLM_MOCK_MODE", "true")
# Test-only Fernet key so connector credentials can be encrypted in tests.
if not os.environ.get("ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base
from app.main import app
from app.seed import seed


def _assert_disposable_database(url: str) -> None:
    """The suite drops every table, so refuse to point it at a real database.

    This guard exists because running the suite inside the app container used
    the container's DATABASE_URL (the production database) and wiped it: the
    env-var default below never applies when that variable is already set.
    """
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        return
    name = parsed.database or ""
    if not name.endswith("_test"):
        raise RuntimeError(
            f"Refusing to run the test suite against database {name!r}: every test "
            "drops and recreates all tables. Point DATABASE_URL at a database whose "
            "name ends in '_test' (tests default to pecunia_test)."
        )


_assert_disposable_database(settings.database_url)


@pytest.fixture(scope="session")
def db_engine():
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _reset_schema(db_engine):
    """Every test starts from an empty schema, even if it doesn't use `db`."""
    Base.metadata.drop_all(db_engine)
    Base.metadata.create_all(db_engine)
    yield


@pytest.fixture()
def db(db_engine) -> Session:
    session = Session(db_engine, autoflush=False, expire_on_commit=False)
    yield session
    session.close()


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """The in-memory login limiter is global; isolate tests from each other."""
    from app.security.rate_limit import login_rate_limiter

    login_rate_limiter._buckets.clear()
    yield
    login_rate_limiter._buckets.clear()


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded_db(db) -> Session:
    seed(db)
    return db
