"""PostgreSQL connection, transaction, schema-version, and run-lock helpers.

The production path requires psycopg and a PostgreSQL 17 database. The module
does not open a connection at import time and never reads credentials from
source control. Offline tests use their own fake connection or the in-memory
repository instead of substituting SQLite for PostgreSQL.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

SCHEMA_VERSION = "0010"
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5


class DatabaseError(RuntimeError):
    """Raised when PostgreSQL connectivity or schema validation fails."""


@dataclass(frozen=True)
class DatabaseSettings:
    dsn: str | None = None
    host: str | None = None
    port: int | None = None
    dbname: str | None = None
    user: str | None = None
    password: str | None = None
    connect_timeout_seconds: int = DEFAULT_CONNECT_TIMEOUT_SECONDS


def load_database_settings(
    environ: Mapping[str, str] | None = None,
) -> DatabaseSettings:
    """Load database settings from environment variables only.

    ``JOBQUEST_DATABASE_URL`` is preferred. Discrete settings are supported for
    deployments that manage them separately. Secrets are never logged or
    returned in full by this module.
    """

    source = os.environ if environ is None else environ

    dsn = source.get("JOBQUEST_DATABASE_URL")
    if dsn:
        return DatabaseSettings(dsn=dsn.strip())

    host = source.get("JOBQUEST_DB_HOST")
    dbname = source.get("JOBQUEST_DB_NAME")
    if not host or not dbname:
        raise DatabaseError(
            "JOBQUEST_DATABASE_URL or JOBQUEST_DB_HOST plus "
            "JOBQUEST_DB_NAME is required"
        )

    try:
        port = int(source.get("JOBQUEST_DB_PORT", "5432"))
    except ValueError as exc:
        raise DatabaseError("JOBQUEST_DB_PORT must be an integer") from exc

    return DatabaseSettings(
        host=host.strip(),
        port=port,
        dbname=dbname.strip(),
        user=(source.get("JOBQUEST_DB_USER") or "").strip() or None,
        password=(source.get("JOBQUEST_DB_PASSWORD") or None),
        connect_timeout_seconds=DEFAULT_CONNECT_TIMEOUT_SECONDS,
    )


def _psycopg() -> Any:
    try:
        import psycopg  # type: ignore
    except ImportError as exc:
        raise DatabaseError(
            "psycopg is required for PostgreSQL persistence; install the "
            "approved driver and use a separate database authorization"
        ) from exc
    return psycopg


def connect(
    settings: DatabaseSettings | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Any:
    """Open a PostgreSQL connection using least-privilege settings."""

    settings = settings or load_database_settings(environ)
    psycopg = _psycopg()

    if settings.dsn:
        try:
            return psycopg.connect(
                settings.dsn,
                connect_timeout=settings.connect_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - normalize driver errors
            raise DatabaseError("Unable to connect to PostgreSQL") from exc

    kwargs: dict[str, Any] = {
        "host": settings.host,
        "port": settings.port,
        "dbname": settings.dbname,
        "connect_timeout": settings.connect_timeout_seconds,
    }
    if settings.user:
        kwargs["user"] = settings.user
    if settings.password:
        kwargs["password"] = settings.password

    try:
        return psycopg.connect(**kwargs)
    except Exception as exc:  # noqa: BLE001 - normalize driver errors
        raise DatabaseError("Unable to connect to PostgreSQL") from exc


@contextlib.contextmanager
def transaction(connection: Any) -> Iterator[Any]:
    """Commit on success and roll back on exception.

    The caller must not hold this transaction open across LLM, research, HTTP,
    Sheets, or Gmail calls. Persist intent/checkpoint before external work and
    results in a short transaction afterwards.
    """

    try:
        yield connection
    except Exception:
        rollback(connection)
        raise
    else:
        commit(connection)


def commit(connection: Any) -> None:
    commit_method = getattr(connection, "commit", None)
    if not callable(commit_method):
        raise DatabaseError("PostgreSQL connection does not provide commit()")
    commit_method()


def rollback(connection: Any) -> None:
    rollback_method = getattr(connection, "rollback", None)
    if not callable(rollback_method):
        raise DatabaseError("PostgreSQL connection does not provide rollback()")
    rollback_method()


def close(connection: Any) -> None:
    close_method = getattr(connection, "close", None)
    if callable(close_method):
        close_method()


def _ensure_schema_migrations(connection: Any) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version text PRIMARY KEY,
                name text NOT NULL,
                checksum text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now(),
                applied_by text NOT NULL DEFAULT current_user
            )
            """
        )


def get_schema_version(connection: Any) -> str | None:
    """Return the latest applied migration version, or None."""

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
            )
            row = cursor.fetchone()
    except Exception as exc:  # noqa: BLE001 - missing table is a clear state
        raise DatabaseError(
            "schema_migrations is unavailable; run migrations before use"
        ) from exc
    return str(row[0]) if row else None


def set_schema_version(
    connection: Any,
    *,
    version: str,
    name: str,
    checksum: str,
    applied_by: str | None = None,
) -> None:
    """Record an applied migration after its SQL has committed."""

    _ensure_schema_migrations(connection)
    with transaction(connection):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO schema_migrations
                    (version, name, checksum, applied_by)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (version) DO NOTHING
                """,
                (version, name, checksum, applied_by or current_user(connection)),
            )


def current_user(connection: Any) -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_user")
            row = cursor.fetchone()
            return str(row[0]) if row else "unknown"
    except Exception:
        return "unknown"


def assert_schema_version(
    connection: Any,
    expected: str = SCHEMA_VERSION,
) -> str:
    """Fail closed when the database schema is missing or incompatible."""

    version = get_schema_version(connection)
    if not isinstance(version, str) or version != expected:
        raise DatabaseError(
            f"database schema version {version!r} does not match required "
            f"{expected!r}; run the approved migrations or fail closed"
        )
    return version


def health_check(connection: Any) -> dict[str, Any]:
    """Run a read-only connectivity/schema health check."""

    with transaction(connection):
        with connection.cursor() as cursor:
            cursor.execute("SELECT version(), current_database(), current_user")
            row = cursor.fetchone()
            version, database, user = row
            cursor.execute(
                "SELECT to_regclass('public.schema_migrations') IS NOT NULL"
            )
            has_migrations = bool(cursor.fetchone()[0])
    return {
        "ok": True,
        "server_version": str(version),
        "database": str(database),
        "user": str(user),
        "schema_migrations": has_migrations,
        "schema_version": get_schema_version(connection),
    }


def database_health(
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return whitelisted PostgreSQL identity/schema health data.

    This is the read-only operation exposed through the CLI. It requires the
    bridge-supplied DSN and PGPASSFILE, never falls back to discrete
    JOBQUEST_DB_* settings, rejects JSON persistence, and returns no
    connection credentials.
    """

    source = os.environ if environ is None else environ

    def failure(persistence_mode: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error": {"code": "DATABASE_HEALTH_FAILED"},
        }
        if persistence_mode is not None:
            result["persistence_mode"] = persistence_mode
        return result

    dsn = source.get("JOBQUEST_DATABASE_URL")
    pgpass = source.get("PGPASSFILE")
    if not isinstance(dsn, str) or not dsn.strip():
        return failure()
    if not isinstance(pgpass, str) or not pgpass.strip():
        return failure()

    try:
        passfile_path = Path(pgpass.strip())
        if not passfile_path.is_absolute() or not passfile_path.is_file():
            return failure()
    except (OSError, ValueError):
        return failure()

    persistence_raw = source.get("JOBQUEST_PERSISTENCE")
    if persistence_raw is None:
        persistence = "postgres"
    elif not isinstance(persistence_raw, str) or not persistence_raw.strip():
        return failure()
    else:
        persistence = persistence_raw.strip().lower()
    if persistence == "json":
        return failure("json")
    if persistence != "postgres":
        return failure()

    try:
        from psycopg.conninfo import conninfo_to_dict

        conninfo = conninfo_to_dict(dsn)
    except Exception:
        return failure("postgres")
    if (
        not conninfo.get("dbname")
        or "password" in conninfo
        or "passfile" in conninfo
        or "service" in conninfo
        or "servicefile" in conninfo
    ):
        return failure("postgres")

    settings = DatabaseSettings(dsn=dsn)
    connection: Any = None
    try:
        connection = connect(settings)
        # health_check creates new transactions; this makes them read-only.
        connection.read_only = True
        health = health_check(connection)
        return {
            "ok": bool(health.get("ok")),
            "database": health.get("database"),
            "user": health.get("user"),
            "server_version": health.get("server_version"),
            "schema_migrations": bool(health.get("schema_migrations")),
            "schema_version": health.get("schema_version"),
            "persistence_mode": "postgres",
        }
    except Exception:
        return failure("postgres")
    finally:
        if connection is not None:
            close(connection)


def acquire_run_lock(
    connection: Any,
    run_id: str,
    *,
    lock_timeout_ms: int = 5000,
) -> bool:
    """Try a database-scoped advisory lock for one run.

    Returns False when another session holds the lock. The caller releases the
    lock with :func:`release_run_lock`.
    """

    if not run_id or not str(run_id).strip():
        raise ValueError("run_id is required")

    try:
        with connection.cursor() as cursor:
            # set_config accepts a bind parameter. A literal SET command does
            # not, which is why the previous "SET lock_timeout = %s" failed.
            cursor.execute(
                "SELECT set_config('lock_timeout', %s, false)",
                (f"{lock_timeout_ms}ms",),
            )
            cursor.execute(
                "SELECT pg_try_advisory_lock(hashtext(%s))",
                (str(run_id),),
            )
            row = cursor.fetchone()
            return bool(row and row[0])
    except Exception as exc:  # noqa: BLE001 - fail closed
        raise DatabaseError("Unable to acquire run lock") from exc


def release_run_lock(connection: Any, run_id: str) -> None:
    """Release a run advisory lock; ignore already-released cases."""

    if not run_id:
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(hashtext(%s))",
                (str(run_id),),
            )
    except Exception:
        # A session close also releases advisory locks; do not mask the
        # original operation with a lock-release error.
        return


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
