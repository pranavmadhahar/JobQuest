"""Fail-closed guard for destructive PostgreSQL integration tests.

The destructive suite may only truncate a database that is explicitly designated
as a throwaway test database and that contains no prepared JobQuest workflow or
assessment rows. Production and the ordinary working disposable database are
always refused.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import psycopg
from psycopg import sql

DESTRUCTIVE_DB_PATTERN = re.compile(r"^jobquest_it_destructive_[a-z0-9]{8,}$")
PROTECTED_DATABASES = frozenset(
    {
        "jobquest",
        "jobquest_it_disposable_20261221t162000z",
    }
)
WORKFLOW_TABLES = frozenset(
    {
        "run_reconciliations",
        "assessment_scope_revisions",
        "assessment_work_items",
    }
)
ALLOWED_SSLMODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)


class DestructiveDatabaseError(RuntimeError):
    """The integration target is not a designated destructive throwaway database."""


def validate_destructive_target(dsn: str, designated_db: str) -> str:
    """Validate the DSN and explicit designation without connecting.

    The database name must be a dedicated destructive test database and the
    caller must explicitly designate that same name. This is a pure check; it
    does not read or write the database.
    """

    parsed = urlparse(dsn)
    if parsed.scheme not in {"postgresql", "postgres"}:
        raise DestructiveDatabaseError("DSN scheme must be postgresql")
    if parsed.username != "jobquest":
        raise DestructiveDatabaseError("DSN user must be the restricted jobquest role")
    if parsed.password:
        raise DestructiveDatabaseError("DSN must not contain a password")
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise DestructiveDatabaseError("DSN host must be loopback")
    if parsed.port != 5432:
        raise DestructiveDatabaseError("DSN port must be 5432")
    dbname = parsed.path.lstrip("/")
    if not dbname:
        raise DestructiveDatabaseError("DSN must name a database")
    if dbname in PROTECTED_DATABASES:
        raise DestructiveDatabaseError(f"refusing protected database {dbname!r}")
    if not DESTRUCTIVE_DB_PATTERN.fullmatch(dbname):
        raise DestructiveDatabaseError(
            f"database {dbname!r} is not a dedicated destructive test database "
            "(expected jobquest_it_destructive_<lowercase-alnum>)"
        )
    if designated_db != dbname:
        raise DestructiveDatabaseError(
            "JOBQUEST_IT_DESTRUCTIVE_TEST_DB must equal the target database name"
        )
    query = parse_qs(parsed.query, keep_blank_values=True)
    if set(query) - {"sslmode"}:
        raise DestructiveDatabaseError("DSN query parameters are not allowed")
    if "sslmode" in query and query["sslmode"][0] not in ALLOWED_SSLMODES:
        raise DestructiveDatabaseError("DSN sslmode is not allowed")
    return dbname


def assert_workflow_free(dsn: str, dbname: str) -> None:
    """Refuse to truncate a database containing prepared workflow/assessment rows."""

    with psycopg.connect(dsn) as connection:
        with connection.cursor() as cursor:
            for table in sorted(WORKFLOW_TABLES):
                cursor.execute(
                    "SELECT to_regclass(%s) IS NOT NULL",
                    (f"public.{table}",),
                )
                exists = cursor.fetchone()
                if exists is None or not exists[0]:
                    continue
                cursor.execute(
                    sql.SQL("SELECT count(*) FROM public.{}").format(
                        sql.Identifier(table)
                    )
                )
                count = cursor.fetchone()
                if count is not None and count[0]:
                    raise DestructiveDatabaseError(
                        f"refusing to truncate {dbname!r}: table {table!r} contains "
                        "prepared workflow/assessment rows"
                    )
