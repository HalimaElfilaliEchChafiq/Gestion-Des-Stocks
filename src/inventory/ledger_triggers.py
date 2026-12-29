"""Database triggers that refuse UPDATE and DELETE on the ledger, whatever the client.

Emptying the whole table with TRUNCATE stays possible for the owner of the database.
"""

from django.db.backends.base.base import BaseDatabaseWrapper

TABLE = "inventory_stockmovement"

POSTGRES_CREATE = (
    """
    CREATE FUNCTION stockpilot_refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'The stock ledger is append only'
            USING ERRCODE = 'integrity_constraint_violation';
    END $$
    """,
    f"""
    CREATE TRIGGER ledger_append_only BEFORE UPDATE OR DELETE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION stockpilot_refuse_change()
    """,
)
POSTGRES_DROP = (
    f"DROP TRIGGER ledger_append_only ON {TABLE}",
    "DROP FUNCTION stockpilot_refuse_change()",
)
SQLITE_CREATE = tuple(
    f"CREATE TRIGGER ledger_no_{event.lower()} BEFORE {event} ON {TABLE} "
    "BEGIN SELECT RAISE(ABORT, 'The stock ledger is append only'); END"
    for event in ("UPDATE", "DELETE")
)
SQLITE_DROP = ("DROP TRIGGER ledger_no_update", "DROP TRIGGER ledger_no_delete")


def _run(
    connection: BaseDatabaseWrapper, postgres: tuple[str, ...], other: tuple[str, ...]
) -> None:
    with connection.cursor() as cursor:
        for statement in postgres if connection.vendor == "postgresql" else other:
            cursor.execute(statement)


def create(connection: BaseDatabaseWrapper) -> None:
    """Protect the ledger."""
    _run(connection, POSTGRES_CREATE, SQLITE_CREATE)


def drop(connection: BaseDatabaseWrapper) -> None:
    """Remove the protection. Only used to undo the migration and to reset the demo world."""
    _run(connection, POSTGRES_DROP, SQLITE_DROP)
