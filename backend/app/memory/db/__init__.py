"""SQLite storage foundation for Member 2 collective memory."""

from .codec import content_hash, from_db_timestamp, to_db_timestamp, to_json
from .connection import (
    MIN_SQLITE_VERSION,
    DatabaseStatus,
    MemoryDatabase,
    configure_connection,
    sqlite_version_supported,
)
from .errors import (
    Fts5UnavailableError,
    MemoryConfigurationError,
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryDatabaseBusyError,
    MemoryIntegrityError,
    MemoryNotFoundError,
    MemoryValidationError,
    MemorySchemaError,
    MemoryStorageError,
    translate_sqlite_error,
)
from .fts import Fts5Status, check_fts5, require_fts5
from .schema import (
    CORE_TABLES,
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    SEARCH_BACKFILL_SQL,
    SEARCH_COLUMNS,
    SEARCH_TABLES,
    Migration,
    apply_migrations,
    current_schema_version,
)
from .settings import DEFAULT_DB_PATH, MemoryDatabaseSettings, resolve_db_path
from .transactions import transaction

__all__ = [
    "CORE_TABLES",
    "SEARCH_BACKFILL_SQL",
    "SEARCH_COLUMNS",
    "SEARCH_TABLES",
    "DEFAULT_DB_PATH",
    "DatabaseStatus",
    "Fts5Status",
    "Fts5UnavailableError",
    "LATEST_SCHEMA_VERSION",
    "MIGRATIONS",
    "MIN_SQLITE_VERSION",
    "MemoryConfigurationError",
    "MemoryConflictError",
    "MemoryCorruptionError",
    "MemoryDatabase",
    "MemoryDatabaseBusyError",
    "MemoryDatabaseSettings",
    "MemoryIntegrityError",
    "MemoryNotFoundError",
    "MemoryValidationError",
    "MemorySchemaError",
    "MemoryStorageError",
    "Migration",
    "apply_migrations",
    "check_fts5",
    "configure_connection",
    "content_hash",
    "current_schema_version",
    "from_db_timestamp",
    "require_fts5",
    "resolve_db_path",
    "sqlite_version_supported",
    "to_db_timestamp",
    "to_json",
    "transaction",
]
