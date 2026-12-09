from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool


class Base(DeclarativeBase):
    pass


def make_engine(url: str, serverless: bool = False):
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
    elif serverless:
        # Serverless functions are short-lived: open a connection per request (to Neon's pooled
        # endpoint) instead of holding a pool, and skip server-side prepared statements, which
        # transaction-mode poolers such as PgBouncer don't support reliably.
        kwargs["poolclass"] = NullPool
        kwargs["connect_args"] = {"prepare_threshold": None}
    return create_engine(url, **kwargs)


def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def add_missing_columns(engine, metadata) -> list[str]:
    """Add nullable columns that exist in the models but not yet in the database.

    For deployments that create tables at start-up instead of running Alembic (e.g. Vercel):
    create_all() never alters existing tables. Only additive, nullable changes are applied here;
    anything else still needs an Alembic migration.
    """
    inspector = inspect(engine)
    added = []
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing or not column.nullable or column.primary_key:
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                conn.exec_driver_sql(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {col_type}')
                added.append(f"{table.name}.{column.name}")
    return added
