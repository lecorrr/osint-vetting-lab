import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from tests.integration.conftest import DatabaseUrls
from vetlab.db.tables import Base
from vetlab.services.users import Actor


def test_the_orm_mapping_matches_the_migrated_schema(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []


def test_the_audit_log_refuses_changes_even_from_its_owner(
    owner_engine: Engine, analyst: Actor
) -> None:
    # Creating the analyst wrote an entry, so the row triggers have a row to fire on.
    for statement in (
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with owner_engine.begin() as connection, pytest.raises(DBAPIError, match="append-only"):
            connection.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
        "CREATE TABLE stash (secret text)",
        "DROP TABLE cases",
    ],
)
def test_the_application_role_has_no_rights_beyond_its_data(
    database: DatabaseUrls, statement: str
) -> None:
    engine = create_engine(database.app)
    try:
        with (
            engine.begin() as connection,
            pytest.raises(ProgrammingError, match=r"permission denied|must be owner"),
        ):
            connection.execute(text(statement))
    finally:
        engine.dispose()
