"""Running on Vercel (serverless): config fallbacks, pooling, DB-backed storage, demo users, cron."""
import importlib
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.pool import NullPool

from app.adapters import DatabaseStorage, LocalStorage, make_storage
from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.main import create_app

BACKEND = Path(__file__).resolve().parents[1]
STRONG = "s" * 32
SERVERLESS_SECRETS = dict(jwt_secret=STRONG, esign_webhook_secret=STRONG, job_token=STRONG)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("CLM_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL", "VERCEL", "CRON_SECRET", "CLM_JOB_TOKEN"):
        monkeypatch.delenv(name, raising=False)


class TestDatabaseUrl:
    def test_falls_back_to_database_url_set_by_neon(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgres://u:p@ep-x.neon.tech/neondb?sslmode=require")
        assert Settings().database_url == "postgresql+psycopg://u:p@ep-x.neon.tech/neondb?sslmode=require"

    def test_falls_back_to_postgres_url(self, monkeypatch):
        monkeypatch.setenv("POSTGRES_URL", "postgresql://u:p@host/db")
        assert Settings().database_url == "postgresql+psycopg://u:p@host/db"

    def test_explicit_clm_database_url_wins(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgres://other/db")
        monkeypatch.setenv("CLM_DATABASE_URL", "sqlite:///x.db")
        assert Settings().database_url == "sqlite:///x.db"


class TestServerlessSettings:
    def test_detects_vercel(self, monkeypatch):
        monkeypatch.setenv("VERCEL", "1")
        assert Settings(**SERVERLESS_SECRETS).serverless is True

    def test_serverless_requires_strong_secrets(self):
        with pytest.raises(ValidationError, match="jwt_secret"):
            Settings(serverless=True)

    def test_cron_secret_is_used_as_job_token(self, monkeypatch):
        monkeypatch.setenv("CRON_SECRET", "c" * 32)
        assert Settings().job_token == "c" * 32

    def test_demo_users_not_allowed_in_prod(self):
        with pytest.raises(ValidationError, match="seed_demo_users"):
            Settings(env="prod", seed_demo_users=True, **SERVERLESS_SECRETS)

    def test_serverless_postgres_uses_no_connection_pool(self):
        engine = make_engine("postgresql+psycopg://u:p@localhost/db", serverless=True)
        assert isinstance(engine.pool, NullPool)


class TestDatabaseStorage:
    def test_round_trip_and_overwrite(self):
        engine = make_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        store = DatabaseStorage(make_session_factory(engine))
        store.save("contracts/1/v1/a.pdf", b"one", "application/pdf")
        store.save("contracts/1/v1/a.pdf", b"two", "application/pdf")
        assert store.read("contracts/1/v1/a.pdf") == b"two"

    def test_serverless_uses_database_storage_instead_of_local_disk(self):
        settings = Settings(serverless=True, database_url="sqlite:///:memory:", **SERVERLESS_SECRETS)
        assert isinstance(make_storage(settings, session_factory=lambda: None), DatabaseStorage)
        assert isinstance(make_storage(Settings()), LocalStorage)

    def test_upload_and_download_through_api_with_db_storage(self, tmp_path):
        app = create_app(Settings(database_url=f"sqlite:///{tmp_path}/t.db", storage_backend="db",
                                  seed_demo_users=True, jwt_secret=STRONG))
        with TestClient(app) as client:
            token = client.post("/api/auth/token", data={"username": "requester@example.com",
                                                         "password": "password123"}).json()["access_token"]
            h = {"Authorization": f"Bearer {token}"}
            c = client.post("/api/contracts", json={"title": "Blob test", "contract_type": "nda"}, headers=h).json()
            v = client.post(f"/api/contracts/{c['id']}/versions",
                            files={"file": ("a.pdf", b"%PDF stored in db", "application/pdf")}, headers=h).json()
            dl = client.get(f"/api/contracts/{c['id']}/versions/{v['id']}/download", headers=h)
            assert dl.content == b"%PDF stored in db"


class TestDemoUsers:
    def test_seeded_on_startup_and_idempotent(self, tmp_path):
        url = f"sqlite:///{tmp_path}/demo.db"
        create_app(Settings(database_url=url, seed_demo_users=True, jwt_secret=STRONG))
        app = create_app(Settings(database_url=url, seed_demo_users=True, jwt_secret=STRONG))  # second cold start
        with TestClient(app) as client:
            for role in ("requester", "legal", "finance", "executive", "admin"):
                r = client.post("/api/auth/token", data={"username": f"{role}@example.com", "password": "password123"})
                assert r.status_code == 200, role

    def test_not_seeded_by_default(self, tmp_path):
        app = create_app(Settings(database_url=f"sqlite:///{tmp_path}/none.db", jwt_secret=STRONG))
        with TestClient(app) as client:
            r = client.post("/api/auth/token", data={"username": "admin@example.com", "password": "password123"})
            assert r.status_code == 401


class TestVercelCron:
    def test_cron_get_with_bearer_token(self, tmp_path):
        app = create_app(Settings(database_url=f"sqlite:///{tmp_path}/c.db", job_token=STRONG))
        with TestClient(app) as client:
            assert client.get("/api/jobs/daily", headers={"Authorization": f"Bearer {STRONG}"}).status_code == 200
            assert client.get("/api/jobs/daily", headers={"Authorization": "Bearer wrong"}).status_code == 401
            assert client.get("/api/jobs/daily").status_code == 401


class TestVercelEntrypoint:
    def test_pyproject_points_vercel_at_index_app(self):
        config = tomllib.loads((BACKEND / "pyproject.toml").read_text())
        assert config["tool"]["vercel"]["entrypoint"] == "index:app"

    def test_pyproject_dependencies_match_requirements_txt(self):
        """requirements.txt (Docker/GCP) = pyproject core deps (Vercel) + the server and gcp extras."""
        config = tomllib.loads((BACKEND / "pyproject.toml").read_text())
        extras = config["project"]["optional-dependencies"]
        reqs = [line.strip() for line in (BACKEND / "requirements.txt").read_text().splitlines()
                if line.strip() and not line.startswith("#")]
        assert sorted(config["project"]["dependencies"] + extras["server"] + extras["gcp"]) == sorted(reqs)
        assert not any(d.startswith(("uvicorn", "google-cloud")) for d in config["project"]["dependencies"])

    def test_index_module_exposes_fastapi_app(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CLM_DATABASE_URL", f"sqlite:///{tmp_path}/idx.db")
        monkeypatch.syspath_prepend(str(BACKEND))
        sys.modules.pop("index", None)
        module = importlib.import_module("index")
        assert isinstance(module.app, FastAPI)


class TestSchemaUpgradeOnStartup:
    """Vercel creates tables at start-up instead of running Alembic; new nullable columns must still appear."""

    def test_missing_nullable_columns_are_added_to_existing_tables(self, tmp_path):
        from sqlalchemy import create_engine, inspect

        url = f"sqlite:///{tmp_path}/old.db"
        old = create_engine(url)
        with old.begin() as conn:  # a contracts table from before payment_terms existed
            conn.exec_driver_sql("CREATE TABLE contracts (id INTEGER PRIMARY KEY, title VARCHAR(255))")
        old.dispose()

        app = create_app(Settings(database_url=url, jwt_secret=STRONG))
        columns = {c["name"] for c in inspect(app.state.engine).get_columns("contracts")}
        assert "payment_terms" in columns
