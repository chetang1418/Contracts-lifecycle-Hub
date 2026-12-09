import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .adapters import Notifier, make_esign, make_storage
from .config import Settings
from .db import Base, add_missing_columns, make_engine, make_session_factory
from .errors import DomainError
from .knowledge import HashingEmbedder
from .llm import make_llm
from .routers import assistant, auth, contracts, workflow
from .seed import ensure_demo_users

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="Contract Lifecycle Management API", version="0.1.0")

    engine = make_engine(settings.database_url, serverless=settings.serverless)
    if engine.dialect.name == "postgresql":
        # pgvector powers the knowledge layer (available on Neon, Cloud SQL and pgvector/pgvector images).
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
    if settings.create_tables_on_startup:
        Base.metadata.create_all(engine)
        for column in add_missing_columns(engine, Base.metadata):
            logging.getLogger("clm").info("Added column %s", column)
    session_factory = make_session_factory(engine)
    if settings.seed_demo_users:
        ensure_demo_users(session_factory)

    app.state.settings = settings
    app.state.engine = engine
    app.state.SessionLocal = session_factory
    app.state.storage = make_storage(settings, session_factory)
    app.state.esign = make_esign(settings)
    app.state.notifier = Notifier()
    app.state.embedder = HashingEmbedder()
    app.state.llm = make_llm(settings)

    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(DomainError)
    async def domain_error_handler(_: Request, exc: DomainError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.get("/healthz", tags=["ops"])
    def healthz():
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(contracts.router)
    app.include_router(workflow.router)
    app.include_router(assistant.router)
    return app

# Run with:  uvicorn app.main:create_app --factory
