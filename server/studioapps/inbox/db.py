"""SQLite access, transactions and schema migrations (the shared studioapps.common.db).

Repositories never open transactions themselves. Each API write runs inside a
single `transaction()`, so a request either fully applies or not at all.
"""

from __future__ import annotations

from studioapps.common.db import connect, migrate_database, migrations, now, transaction

from .config import Settings

__all__ = ["MIGRATIONS", "connect", "migrate", "migrations", "now", "transaction"]

MIGRATIONS = "studioapps.inbox.migrations"


def migrate(settings: Settings) -> list[str]:
    """Apply pending migrations in order, in one transaction. Returns their file names.

    An existing database is copied to the backups folder before anything changes.
    """
    return migrate_database(settings.database_path, MIGRATIONS, settings.backup_dir, "inbox")
