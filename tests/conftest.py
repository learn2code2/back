"""Tests run against a separate local database (never the shared Tiger service).

Set TEST_DATABASE_URL to override; by default it uses the docker compose Postgres.
"""

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlmodel import Session, SQLModel

import app.models  # noqa: F401
from app.config import Settings
from app.db import get_session
from app.main import app
from app.seed import seed_demo_subject, seed_users

TEST_URL = Settings(
    database_url=os.environ.get(
        "TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/code2escape_test"
    )
).database_url


@pytest.fixture(scope="session")
def engine():
    server_url, name = TEST_URL.rsplit("/", 1)
    admin = create_engine(f"{server_url}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("select 1 from pg_database where datname = :n"), {"n": name})
        if not exists.scalar():
            conn.execute(text(f'create database "{name}"'))
    admin.dispose()
    engine = create_engine(TEST_URL)
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine) -> Iterator[Session]:
    with Session(engine) as session:
        tables = ", ".join(t.name for t in SQLModel.metadata.sorted_tables)
        session.exec(text(f"truncate {tables} cascade"))
        session.commit()
        seed_users(session)
        yield session


@pytest.fixture
def demo(session: Session) -> Session:
    """The demo subject (`sub_demo`) on top of the demo users."""
    seed_demo_subject(session)
    return session


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


def login_as(client: TestClient, user_id: str) -> None:
    assert client.post("/auth/demo", json={"user_id": user_id}).status_code == 200
