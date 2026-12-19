#!/usr/bin/env python3
"""Versioned PostgreSQL migration runner.

This runner does not connect or apply anything unless invoked explicitly. It
reads numbered SQL files, verifies their checksums, and records each applied
version in ``schema_migrations``. Migration and live Sheets changes remain
separate operations with separate backups and authorization gates.

Known limitations for this single-user V1 deployment:
- Migration execution is manually serialized. The runner does not take an
  advisory lock, so two operators must not run it concurrently.
- ``apply`` compares the checksums of already-applied versions and fails
  closed if a migration file changed or an extra version was applied, so a
  direct apply cannot silently skip a changed migration. ``check`` reports
  pending, changed, and extra versions.
- Each migration runs in one transaction. A failed migration rolls back its
  SQL and its schema_migrations record.
- 0002 is forward-only and has no down file. Downgrades require explicit
  confirmation and a matching ``<version>_down.sql``.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import sys
from pathlib import Path
from typing import Any, Sequence

from .jobquest_db import (
    DatabaseError,
    connect,
    get_schema_version,
    load_database_settings,
    transaction,
)


DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def _version_from_name(path: Path) -> str:
    stem = path.stem
    return stem.split("_", 1)[0]


def discover_migrations(directory: Path) -> list[tuple[str, Path]]:
    if not directory.is_dir():
        raise DatabaseError(f"migrations directory not found: {directory}")

    migrations: list[tuple[str, Path]] = []
    for path in sorted(directory.glob("*.sql")):
        if path.name.endswith("_down.sql"):
            continue
        migrations.append((_version_from_name(path), path))

    versions = [version for version, _ in migrations]
    if len(versions) != len(set(versions)):
        raise DatabaseError("duplicate migration versions")
    return migrations


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _checksum_without_single_trailing_newline(path: Path) -> str:
    """Hash a migration file after removing one final newline.

    Historical production rows were recorded by an earlier runner that stripped
    the final newline before hashing. The current files contain that newline.
    Accept only this exact one-newline difference so ordinary content changes
    still fail closed.
    """

    raw = path.read_bytes()
    normalized = raw[:-1] if raw.endswith(b"\n") else raw
    return hashlib.sha256(normalized).hexdigest()


def checksum_matches(recorded: str, path: Path) -> bool:
    raw = checksum(path)
    if hmac.compare_digest(recorded, raw):
        return True
    legacy = _checksum_without_single_trailing_newline(path)
    return hmac.compare_digest(recorded, legacy)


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


def _applied(
    connection: Any,
    *,
    ensure: bool = True,
) -> dict[str, dict[str, str]]:
    if ensure:
        _ensure_schema_migrations(connection)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT version, name, checksum FROM schema_migrations "
                "ORDER BY version"
            )
            return {
                str(version): {"name": name, "checksum": checksum}
                for version, name, checksum in cursor.fetchall()
            }
    except Exception as exc:  # noqa: BLE001 - missing table is a clear state
        if ensure:
            raise
        return {}


def check(
    connection: Any,
    migrations: Sequence[tuple[str, Path]],
) -> int:
    applied = _applied(connection, ensure=False)
    missing = [
        version for version, path in migrations if version not in applied
    ]
    changed = [
        version
        for version, path in migrations
        if version in applied
        and not checksum_matches(applied[version]["checksum"], path)
    ]
    known = {version for version, _ in migrations}
    extra = sorted(version for version in applied if version not in known)

    if missing or changed or extra:
        print("migration check: FAILED")
        for version in missing:
            print(f"  not applied: {version}")
        for version in changed:
            print(f"  checksum changed: {version}")
        for version in extra:
            print(f"  not in migrations: {version}")
        return 2

    print("migration check: OK")
    return 0


def apply(
    connection: Any,
    migrations: Sequence[tuple[str, Path]],
    *,
    dry_run: bool = False,
) -> int:
    applied = _applied(connection, ensure=not dry_run)
    known = {version for version, _ in migrations}
    extra = sorted(version for version in applied if version not in known)
    changed = [
        version
        for version, path in migrations
        if version in applied
        and not checksum_matches(applied[version]["checksum"], path)
    ]

    if extra or changed:
        print("migration apply: FAILED")
        for version in extra:
            print(f"  not in migrations: {version}")
        for version in changed:
            print(f"  checksum changed: {version}")
        return 2

    pending = [
        (version, path)
        for version, path in migrations
        if version not in applied
    ]

    if not pending:
        print("no pending migrations")
        return 0

    for version, path in pending:
        sql = path.read_text(encoding="utf-8")
        digest = checksum(path)

        if dry_run:
            print(f"would apply {version}: {path.name} ({digest[:12]}…)")
            continue

        print(f"applying {version}: {path.name}")
        with transaction(connection):
            with connection.cursor() as cursor:
                cursor.execute(sql)
                cursor.execute(
                    """
                    INSERT INTO schema_migrations
                        (version, name, checksum, applied_by)
                    VALUES (%s, %s, %s, current_user)
                    """,
                    (version, path.name, digest),
                )

    return 0


def downgrade(
    connection: Any,
    migrations: Sequence[tuple[str, Path]],
    *,
    directory: Path,
    confirm_destructive: bool,
) -> int:
    if not confirm_destructive:
        raise DatabaseError(
            "downgrade is destructive and requires explicit confirmation; "
            "use a backup and a separate approval"
        )

    applied = _applied(connection, ensure=False)
    if not applied:
        print("nothing to downgrade")
        return 0

    def version_key(version: str) -> tuple[int, str]:
        prefix = version.split("_", 1)[0]
        return (int(prefix) if prefix.isdigit() else 0, version)

    version = max(applied, key=version_key)
    down_path = directory / f"{version}_down.sql"
    if not down_path.is_file():
        raise DatabaseError(f"down migration not found: {down_path}")

    sql = down_path.read_text(encoding="utf-8")
    with transaction(connection):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            cursor.execute(
                "DELETE FROM schema_migrations WHERE version = %s",
                (version,),
            )
    print(f"downgraded {version}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        dest="database_url",
        default=None,
        help="PostgreSQL DSN; otherwise discrete JOBQUEST_DB_* settings are used",
    )
    parser.add_argument(
        "--directory",
        type=Path,
        default=DEFAULT_MIGRATIONS_DIR,
        help="directory containing versioned .sql migrations",
    )
    parser.add_argument("--check", action="store_true", help="verify applied checksums")
    parser.add_argument("--dry-run", action="store_true", help="show pending migrations")
    parser.add_argument(
        "--downgrade",
        action="store_true",
        help="destructive; requires --confirm-destructive-downgrade",
    )
    parser.add_argument(
        "--confirm-destructive-downgrade",
        action="store_true",
        help="confirm destructive downgrade",
    )
    args = parser.parse_args(argv)

    try:
        migrations = discover_migrations(args.directory)
        settings = load_database_settings()
        if args.database_url:
            settings = settings.__class__(dsn=args.database_url.strip())
        connection = connect(settings)
        try:
            if args.downgrade:
                return downgrade(
                    connection,
                    migrations,
                    directory=args.directory,
                    confirm_destructive=args.confirm_downgrade,
                )
            if args.check:
                return check(connection, migrations)
            return apply(connection, migrations, dry_run=args.dry_run)
        finally:
            close = getattr(connection, "close", None)
            if callable(close):
                close()
    except (DatabaseError, OSError) as exc:
        print(f"migration error: {exc}", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
