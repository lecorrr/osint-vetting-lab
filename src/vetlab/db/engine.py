"""Engines, sessions and migrations."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

type SessionFactory = sessionmaker[Session]


def make_engine(url: str) -> Engine:
    # pool_pre_ping: a connection dropped by a database restart is replaced, not reused.
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def make_session_factory(engine: Engine) -> SessionFactory:
    return sessionmaker(engine, expire_on_commit=False)


def migrate(url: str, revision: str = "head") -> None:
    """Bring the schema to `revision`. Run with the owner role, not the application's."""
    config = Config()
    config.set_main_option("script_location", "vetlab.db:migrations")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(config, revision)
