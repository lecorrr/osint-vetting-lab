"""Alembic environment: migrations run through `vetlab db upgrade`, which passes the URL."""

from alembic import context
from sqlalchemy import create_engine

from vetlab.db.tables import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    url = context.config.get_main_option("sqlalchemy.url")
    if not url:
        raise RuntimeError("no database URL: run migrations with `vetlab db upgrade`")
    engine = create_engine(url)
    with engine.connect() as connection:
        # Nothing may run before begin_transaction: SQLAlchemy would open a transaction of
        # its own, and Alembic would then leave it uncommitted.
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            # A blocked statement fails after 10 s instead of queueing requests behind it.
            connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline (SQL script) migrations are not supported")
run_migrations_online()
