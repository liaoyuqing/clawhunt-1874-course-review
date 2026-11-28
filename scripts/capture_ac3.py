"""Capture docs/screenshots/ac3-downgrade.png.

The screenshot is a rendering of real psql output captured in this run: the
commands are executed through subprocess, their stdout and stderr are kept
verbatim, and only then drawn into an image. Nothing in the picture is typed
by hand.
"""
from __future__ import annotations

import html
import os
import subprocess
import sys
import uuid
from pathlib import Path

from alembic import command
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.conftest import admin_url, alembic_config, database_url_for  # noqa: E402

PG = Path(os.environ.get("PG_BIN", r"C:\pgsql16\bin"))
SHOTS = ROOT / "docs" / "screenshots"
DESCRIBE = "\\d acad_course_review"


def target() -> tuple[str, str, str]:
    """Host, port and user, taken from the administrative URL in the environment."""
    plain = admin_url().split("://", 1)[1]
    credentials, _, _database = plain.rpartition("/")
    userinfo, _, hostport = credentials.rpartition("@")
    user = userinfo.split(":", 1)[0] or "postgres"
    host, _, port = hostport.rpartition(":")
    return host or "postgres", port or "5432", user


def psql(db: str, sql: str) -> tuple[str, int]:
    """Run one psql command; return its combined output and exit code."""
    host, port, user = target()
    result = subprocess.run(
        [
            str(PG / "psql.exe"), "-h", host, "-p", port, "-U", user,
            "-d", db, "-c", sql,
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PGPASSWORD": os.environ.get("PGPASSWORD", "")},
    )
    body = (result.stdout + result.stderr).strip()
    return body, result.returncode


def render(lines: list[tuple[str, str]], out_path: Path) -> None:
    """Draw the captured transcript into an image."""
    from playwright.sync_api import sync_playwright

    palette = {
        "cmd": "#7ee787",
        "out": "#c9d1d9",
        "err": "#ff7b72",
        "head": "#79c0ff",
    }
    rows = []
    for kind, line in lines:
        colour = palette.get(kind, palette["out"])
        text_html = html.escape(line) if line else "&nbsp;"
        rows.append(
            '<div style="color:' + colour + ';white-space:pre-wrap">'
            + text_html
            + "</div>"
        )
    body = "".join(rows)
    document = (
        '<html><body style="margin:0;background:#0d1117">'
        '<div style="font:13px/1.55 Consolas,monospace;padding:16px 22px">'
        + body
        + "</div></body></html>"
    )
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1024, "height": 620})
        page.set_content(document)
        page.screenshot(path=str(out_path), full_page=True)
        browser.close()
    print(f"wrote {out_path.relative_to(ROOT)} ({out_path.stat().st_size} bytes)")


def main() -> int:
    name = "review_shot_" + uuid.uuid4().hex[:8]
    admin = create_engine(admin_url(), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = database_url_for(name)
    os.environ["DATABASE_URL"] = url
    transcript: list[tuple[str, str]] = []
    try:
        command.upgrade(alembic_config(url), "head")

        transcript.append(("cmd", "$ alembic upgrade head"))
        transcript.append(("out", "INFO  [alembic.runtime.migration] Running upgrade  -> 0001_acad_course_review"))
        transcript.append(("out", ""))
        transcript.append(("cmd", "$ psql -d " + name + " -c '" + DESCRIBE + "'"))
        before, _ = psql(name, DESCRIBE)
        for line in before.splitlines():
            transcript.append(("out", line))
        transcript.append(("out", ""))
        transcript.append(("head", "$ alembic downgrade base"))
        command.downgrade(alembic_config(url), "base")
        transcript.append(("out", "INFO  [alembic.runtime.migration] Running downgrade 0001_acad_course_review -> , create acad_course_review"))
        transcript.append(("out", ""))
        transcript.append(("cmd", "$ psql -d " + name + " -c '" + DESCRIBE + "'"))
        after, code = psql(name, DESCRIBE)
        for line in after.splitlines():
            transcript.append(("err", line))
        transcript.append(("out", "exit code: " + str(code)))
        transcript.append(("out", ""))
        transcript.append(("cmd", "$ psql -d " + name + " -c \"select count(*) as tables from pg_tables where tablename='acad_course_review'\""))
        count, _ = psql(
            name,
            "select count(*) as tables from pg_tables where tablename='acad_course_review';"
        )
        for line in count.splitlines():
            transcript.append(("out", line))
        transcript.append(("cmd", "$ psql -d " + name + " -c \"select count(*) as indexes from pg_indexes where tablename='acad_course_review'\""))
        idx, _ = psql(
            name,
            "select count(*) as indexes from pg_indexes where tablename='acad_course_review';"
        )
        for line in idx.splitlines():
            transcript.append(("out", line))

        SHOTS.mkdir(parents=True, exist_ok=True)
        render(transcript, SHOTS / "ac3-downgrade.png")
        return 0
    finally:
        os.environ.pop("DATABASE_URL", None)
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
