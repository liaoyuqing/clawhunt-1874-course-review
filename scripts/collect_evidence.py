"""Regenerate every evidence artefact under docs/checks/.

Run it after any change to the model or the migration:

    python scripts/collect_evidence.py

It talks to the admin URL in ADMIN_DATABASE_URL, creates a scratch database,
runs the migration up and down, and writes:

* docs/checks/ac1-rating.log      one line per attempted rating
* docs/checks/ac2-unique.log      one line per enrollment attempt
* docs/checks/ac3-downgrade.log   catalogue counts before and after the revert
* docs/checks/alembic-check.log   drift check output
* docs/checks/schema-before.sql   pg_dump --schema-only before the revert
* docs/checks/schema-after.sql    pg_dump --schema-only after the revert
* docs/checks/pytest.log          the full test run, captured by run_tests.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.conftest import (  # noqa: E402
    ADMIN_URL,
    INSERT_SQL,
    alembic_config,
    constraint_name,
    database_url_for,
    review_values,
    sqlstate,
)

CHECKS = ROOT / "docs" / "checks"
TABLE = "acad_course_review"
PG_BIN = Path(os.environ.get("PG_BIN", r"C:\pgsql16\bin"))


def write(name: str, lines: list[str]) -> None:
    CHECKS.mkdir(parents=True, exist_ok=True)
    (CHECKS / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote docs/checks/{name} ({len(lines)} lines)")


def scratch_database() -> tuple[str, str, object]:
    name = "review_evidence_" + uuid.uuid4().hex[:8]
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    return name, database_url_for(name), admin


def attempt(engine, **overrides) -> tuple[str, str | None, str | None]:
    """Try one insert in its own transaction; report outcome, SQLSTATE, constraint."""
    try:
        with engine.begin() as connection:
            connection.execute(INSERT_SQL, review_values(**overrides))
        return "accepted", None, None
    except DBAPIError as exc:
        return "rejected", sqlstate(exc), constraint_name(exc)


def collect_rating(engine) -> None:
    lines = ["# AC1 - rating_overall range, both directions", "# attempt | outcome | sqlstate | constraint"]
    for value in (0, 1, 3, 5, 6):
        outcome, state, constraint = attempt(engine, rating_overall=value)
        lines.append(f"rating_overall={value} | {outcome} | {state or '-'} | {constraint or '-'}")
    for column in ("rating_content", "rating_instructor", "rating_organization"):
        for value in (0, 6):
            outcome, state, constraint = attempt(engine, **{column: value})
            lines.append(f"{column}={value} | {outcome} | {state or '-'} | {constraint or '-'}")
    outcome, state, constraint = attempt(
        engine, rating_content=None, rating_instructor=None, rating_organization=None
    )
    lines.append(f"sub_scores=NULL | {outcome} | {state or '-'} | {constraint or '-'}")
    write("ac1-rating.log", lines)


def collect_unique(engine) -> None:
    lines = ["# AC2 - one review per enrollment", "# attempt | outcome | sqlstate | constraint"]
    enrollment = uuid.uuid4()
    outcome, state, constraint = attempt(engine, enrollment_id=enrollment)
    lines.append(f"enrollment={enrollment} first | {outcome} | {state or '-'} | {constraint or '-'}")
    outcome, state, constraint = attempt(engine, enrollment_id=enrollment)
    lines.append(f"enrollment={enrollment} second | {outcome} | {state or '-'} | {constraint or '-'}")
    other = uuid.uuid4()
    outcome, state, constraint = attempt(engine, enrollment_id=other)
    lines.append(f"enrollment={other} first | {outcome} | {state or '-'} | {constraint or '-'}")
    write("ac2-unique.log", lines)


def catalogue(conn) -> tuple[list[str], list[str]]:
    tables = conn.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
    ).scalars().all()
    indexes = conn.execute(
        text("SELECT indexname FROM pg_indexes WHERE tablename = :t ORDER BY 1"),
        {"t": TABLE},
    ).scalars().all()
    return list(tables), list(indexes)


def dump_schema(url: str, path: Path) -> str:
    """pg_dump --schema-only, credentials stripped, for a reviewer diff."""
    plain = url.split("://", 1)[1]
    host_part, _, db_name = plain.rpartition("/")
    host, _, port = host_part.rpartition(":")
    host = host.rsplit("@", 1)[-1]
    result = subprocess.run(
        [
            str(PG_BIN / "pg_dump.exe"),
            "-h", host, "-p", port or "5432", "-U", "postgres",
            "--schema-only", "--no-owner", "--no-privileges", db_name,
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PGPASSWORD": os.environ.get("PGPASSWORD", "")},
    )
    body = result.stdout or result.stderr
    path.write_text(body, encoding="utf-8")
    return f"{path.name}: {len(body.splitlines())} lines, exit={result.returncode}"


def main() -> int:
    name, url, admin = scratch_database()
    os.environ["DATABASE_URL"] = url
    config = alembic_config(url)
    engine = create_engine(url, future=True)
    try:
        command.upgrade(config, "head")
        collect_rating(engine)
        collect_unique(engine)

        drift = subprocess.run(
            [sys.executable, "-m", "alembic", "check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env={**os.environ},
        )
        write(
            "alembic-check.log",
            ["# alembic check after upgrade head", drift.stdout.strip() or drift.stderr.strip()],
        )

        before = dump_schema(url, CHECKS / "schema-before.sql")
        with engine.connect() as connection:
            tables, indexes = catalogue(connection)

        command.downgrade(config, "base")
        with engine.connect() as connection:
            empty_tables, empty_indexes = catalogue(connection)
            described = connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = :t"
                ),
                {"t": TABLE},
            ).scalar_one()

        after = dump_schema(url, CHECKS / "schema-after.sql")

        lines = [
            "# AC3 - downgrade removes the table and every index",
            f"database={name}",
            f"after upgrade: tables={tables} indexes={sorted(indexes)}",
            f"after downgrade: tables={empty_tables} indexes={empty_indexes}",
            f"information_schema.columns for {TABLE} after downgrade: {described}",
            before,
            after,
        ]

        command.upgrade(config, "head")
        with engine.connect() as connection:
            again_tables, again_indexes = catalogue(connection)
        lines.append(f"after re-upgrade: tables={again_tables} indexes={sorted(again_indexes)}")
        write("ac3-downgrade.log", lines)

        print("evidence regenerated")
        return 0
    finally:
        engine.dispose()
        os.environ.pop("DATABASE_URL", None)
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
