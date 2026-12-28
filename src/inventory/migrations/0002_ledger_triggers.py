"""Make the ledger append only inside the database."""

from typing import Any

from django.db import migrations

from inventory import ledger_triggers


def create(apps: Any, schema_editor: Any) -> None:
    """Create the triggers for the database in use."""
    ledger_triggers.create(schema_editor.connection)


def drop(apps: Any, schema_editor: Any) -> None:
    """Remove the triggers."""
    ledger_triggers.drop(schema_editor.connection)


class Migration(migrations.Migration):
    """Adds the triggers."""

    dependencies = [("inventory", "0001_initial")]
    operations = [migrations.RunPython(create, drop, elidable=False)]
