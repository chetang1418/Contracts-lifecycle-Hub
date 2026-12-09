import os
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from env vars prefixed CLM_ (e.g. CLM_DATABASE_URL).

    On Cloud Run, secrets (DB password, JWT secret, webhook secret, job token)
    are injected from Secret Manager as env vars.

    On Vercel, the Neon integration's DATABASE_URL and Vercel's CRON_SECRET are
    picked up automatically when the CLM_ equivalents are not set.
    """

    model_config = SettingsConfigDict(env_prefix="CLM_", env_file=".env", extra="ignore")

    env: Literal["dev", "prod"] = "dev"

    # True on Vercel (it sets VERCEL=1): no connection pooling, documents stored in the database.
    serverless: bool = Field(default_factory=lambda: bool(os.environ.get("VERCEL")))

    # Cloud SQL via unix socket on Cloud Run:
    #   postgresql+psycopg://USER:PASS@/clm?host=/cloudsql/PROJECT:REGION:INSTANCE
    # Falls back to DATABASE_URL / POSTGRES_URL (set by Vercel's Neon integration), then a local default.
    database_url: str = ""
    create_tables_on_startup: bool = True
    # Creates requester|legal|finance|executive|admin@example.com (password "password123") at startup.
    # For demos only; refused when env=prod.
    seed_demo_users: bool = False

    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    jwt_expiry_minutes: int = 480

    storage_backend: str = "local"  # "local" | "gcs" | "db" (serverless forces "db" instead of "local")
    local_storage_path: str = "./data/uploads"
    gcs_bucket: str | None = None
    max_upload_mb: int = 25

    esign_provider: str = "stub"  # "stub" | "docusign" (to implement)
    esign_webhook_secret: str = "change-me-webhook"
    job_token: str = "change-me-job"

    cors_origins: list[str] = ["http://localhost:5173"]

    # Generative AI assistant (see app/llm.py). "auto" uses GEMINI_API_KEY / ANTHROPIC_API_KEY /
    # OPENAI_API_KEY if present; with none, the assistant answers in search-only mode.
    llm_provider: Literal["auto", "none", "gemini", "anthropic", "openai"] = "auto"
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None   # openai-compatible endpoints (Groq, Ollama, Azure OpenAI ...)

    finance_approval_threshold: Decimal = Decimal("50000")
    executive_approval_threshold: Decimal = Decimal("250000")

    @model_validator(mode="after")
    def _resolve_and_check(self):
        url = (self.database_url or os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
               or "postgresql+psycopg://clm:clm@localhost:5432/clm")
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
                break
        self.database_url = url

        if self.job_token == "change-me-job" and os.environ.get("CRON_SECRET"):
            self.job_token = os.environ["CRON_SECRET"]

        if self.env == "prod" or self.serverless:
            where = "in prod" if self.env == "prod" else "when deployed (serverless)"
            for name in ("jwt_secret", "esign_webhook_secret", "job_token"):
                value = getattr(self, name)
                if value.startswith("change-me") or len(value) < 32:
                    raise ValueError(f"{name} must be set to a random value of at least 32 characters {where}")
        if self.env == "prod" and self.seed_demo_users:
            raise ValueError("seed_demo_users must not be enabled in prod")
        return self
