# acad_course_review - course evaluation table for the membership-space platform

One SQLAlchemy 2 model, one reversible Alembic migration and 47 tests for the
course evaluation table `acad_course_review`. The table stores one evaluation per
course registration, rates the course on four dimensions, allows a short list of
preset phrases, keeps the reviewer's contact reachable for staff while the review
itself can be shown anonymously, and follows the platform rules for every
business table (UUID key, tenant pair, audit columns, soft delete).

The scope of this ticket is the table and its migration only. Eligibility and the
submission time window belong to the evaluation submission endpoint, which is a
sibling ticket; see [Integration points](#integration-points).

## What is here

```
app/db/base.py                          Base, naming convention, shared column mixins
app/models/acad_course_review.py        the model, four score checks, tag cap, status set
alembic/env.py                          URL from DATABASE_URL, drift comparison on
alembic/versions/0001_create_acad_course_review.py   upgrade + explicit downgrade
tests/conftest.py                       throw-away database per run, insert helpers
tests/test_acad_course_review.py        46 tests: constraints, defaults, indexes
tests/test_migration_roundtrip.py       revert and re-apply on an isolated database
scripts/collect_evidence.py             regenerates docs/checks/*.log
scripts/run_tests.py                    runs pytest, writes docs/checks/pytest.log
scripts/capture_ac3.py                  regenerates docs/screenshots/ac3-downgrade.png
docs/checks/                            machine-readable evidence for each criterion
docs/screenshots/                       the psql transcript image
```

## Requirements

| What | Version used for the acceptance run |
| --- | --- |
| Python | 3.11.9 |
| PostgreSQL | 16.4 (any 16.x; `gen_random_uuid()` and `jsonb_array_length` are built in) |
| SQLAlchemy | 2.0.49 |
| Alembic | 1.18.4 |
| psycopg | 3.2.3 (the sync driver used by Alembic and the tests) |
| asyncpg | 0.32.0 (only for the two-writer race test) |
| pytest | 9.2.0 |

No Redis, no message broker, no external service and no network access are
needed. Nothing in the repository reads a secret: the database URL comes from
the `DATABASE_URL` environment variable and the administrative URL used to
create the scratch database from `ADMIN_DATABASE_URL`.

## Install

```
python -m venv .venv
.venv/Scripts/activate            # Windows;  source .venv/bin/activate elsewhere
pip install -r requirements.txt
```

Expected output: the last line is `Successfully installed` with SQLAlchemy,
Alembic, psycopg, asyncpg and pytest.

## Run the migration

Point `DATABASE_URL` at an empty database and run the upgrade once:

```
set DATABASE_URL=postgresql+psycopg://postgres:<password>@<host>:<port>/<database>
python -m alembic upgrade head
```

Expected output on an empty database:

```
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_acad_course_review, create acad_course_review
```

Revert with `python -m alembic downgrade base`; the output names the same
revision in reverse. `python -m alembic check` then prints
`No new upgrade operations detected.` on a database that matches the model.

## Run the tests

The tests create their own database, migrate it, and drop it afterwards. They
only need an administrative connection to the same server:

```
set ADMIN_DATABASE_URL=postgresql+psycopg://postgres:<password>@<host>:<port>/postgres
python scripts/run_tests.py
```

There is no built-in default for `ADMIN_DATABASE_URL`: without it the fixtures
stop with a usage error that explains what to set. Expected output:

```
tests/test_migration_roundtrip.py::test_downgrade_removes_table_and_indexes PASSED [100%]
============================= 47 passed in 11.53s =============================
full output: docs/checks/pytest.log (58 lines)
```

The exit code is pytest's, so `python scripts/run_tests.py` works as a gate.

## Schema

Twenty-three columns. The sixteen the ticket names, plus the platform columns
(`id`, `org_id`, `site_id`, `created_at`, `created_by`, `updated_at`,
`deleted_at`).

| Column | Type | Rule |
| --- | --- | --- |
| id | uuid | primary key, `gen_random_uuid()` |
| org_id, site_id | uuid | not null, indexed |
| course_id | uuid | not null |
| session_id | uuid | nullable, indexed |
| enrollment_id | uuid | not null, unique index |
| contact_id | uuid | not null, indexed |
| rating_overall | smallint | not null, 1-5 |
| rating_content | smallint | nullable, 1-5 when present |
| rating_instructor | smallint | nullable, 1-5 when present |
| rating_organization | smallint | nullable, 1-5 when present |
| comment | varchar(300) | nullable |
| tags | jsonb | nullable, at most five phrases |
| is_anonymous | boolean | not null, default false |
| status | varchar(16) | not null, default `pending`, one of `visible`/`hidden`/`pending` |
| hidden_reason | varchar(100) | nullable |
| staff_reply | varchar(300) | nullable |
| replied_by | uuid | nullable |
| replied_at | timestamptz | nullable |
| created_at, updated_at | timestamptz | not null, `now()`; `updated_at` also has an on-update |
| created_by | uuid | nullable |
| deleted_at | timestamptz | nullable, soft delete |

Indexes: `uq_review_enrollment` (unique on `enrollment_id`),
`ix_review_course_status` (course_id, status), `ix_review_session`, plus
`ix_acad_course_review_org_id`, `ix_acad_course_review_site_id` and
`ix_acad_course_review_contact_id` for the tenant and contact lookups every read
path performs.

Why the unique index ignores `deleted_at`: the business rule is one review per
registration, not one visible review per registration. A review hidden by a
moderator still occupies its registration, and `test_same_enrollment_after_soft_delete_still_rejected`
pins that behaviour.

## Acceptance criteria

### 1. A rating of 0 or 6 fails to insert

The four score columns carry per-column CHECK constraints, so a failure names
the column that broke. `tests/test_acad_course_review.py::test_rating_overall_out_of_range_rejected`
inserts 0 and 6, asserts SQLSTATE `23514` and the constraint name
`ck_acad_course_review_rating_overall_range`. The reverse control
`test_rating_overall_boundaries_accepted` inserts 1, 3 and 5 and asserts the
stored value, which proves the constraint is a range and not a wall.

Evidence: `docs/checks/ac1-rating.log`, one line per attempt:

```
rating_overall=0 | rejected | 23514 | ck_acad_course_review_rating_overall_range
rating_overall=1 | accepted | - | -
rating_overall=5 | accepted | - | -
rating_overall=6 | rejected | 23514 | ck_acad_course_review_rating_overall_range
```

### 2. A second review for the same enrollment fails

`test_second_review_same_enrollment_rejected` inserts one row, then inserts
again with the same `enrollment_id`, and asserts SQLSTATE `23505` and
constraint `uq_review_enrollment`, then checks the table still holds one row.
`test_concurrent_inserts_one_wins` repeats the same attempt from two asyncpg
connections in ten rounds on two separate connections: every round yields
exactly one success and one conflict, and the table ends with ten rows. That is
the case a select-then-insert implementation cannot survive.

Evidence: `docs/checks/ac2-unique.log`:

```
enrollment=961bb89f-... first | accepted | - | -
enrollment=961bb89f-... second | rejected | 23505 | uq_review_enrollment
```

### 3. A downgrade removes the table and its indexes

`tests/test_migration_roundtrip.py` upgrades a database of its own to head,
reads `pg_tables` and `pg_indexes`, downgrades to base, and reads them again.
After the downgrade the table is absent, `pg_indexes` has no row for it and
`information_schema.columns` has zero columns for the name; a second upgrade
restores the identical six indexes plus the primary key, and the restored table
still rejects a rating of 6.

Evidence: `docs/checks/ac3-downgrade.log` and the psql transcript image
`docs/screenshots/ac3-downgrade.png`. The image shows, in order: `\d` listing
23 columns, seven index lines and six CHECK constraints; then
`ERROR: relation "acad_course_review" does not exist` after the downgrade with
exit code 1; then `tables = 0` from `pg_tables` and `indexes = 0` from
`pg_indexes`.

## Regenerating the evidence

```
python scripts/collect_evidence.py    # rewrites docs/checks/*.log and the two dumps
python scripts/run_tests.py           # rewrites docs/checks/pytest.log
python scripts/capture_ac3.py         # rewrites docs/screenshots/ac3-downgrade.png
```

`collect_evidence.py` and `capture_ac3.py` create a scratch database, run the
real migration, record what happened and drop the database; they never touch a
database whose name they did not generate.

## Integration points

This ticket deliberately stops at the table. The sibling tickets that finish the
feature should call into it as follows:

* **Evaluation submission endpoint** - owns eligibility and the time window.
  It should read the registration, insert one row here and translate SQLSTATE
  `23505` on `uq_review_enrollment` into a 409 with a stable message, rather than
  pre-checking the row: the index is the authority.
* **Moderation console** - writes `status`, `hidden_reason` and the reply triplet
  (`staff_reply`, `replied_by`, `replied_at`) together. Status is a closed set of
  three values; a fourth state needs a migration.
* **Read models for the course page** - filter on `course_id` and `status` in one
  predicate so `ix_review_course_status` is usable, and always add
  `deleted_at IS NULL`.
* **Anonymous display** - `is_anonymous` is a display instruction, not an
  access rule. `contact_id` is always stored; the read layer decides who may see
  it. A lecturer-facing endpoint must not select that column.
* **Preset phrases** - the model enforces the count (at most five) and that the
  value is a JSON array; the vocabulary lives with the endpoint that offers the
  choices.

## Notes

* Every CHECK is declared per column instead of as one combined table rule,
  because a combined rule reports a generic name and an operator reading the
  error cannot tell which score was wrong.
* `alembic/env.py` turns on `compare_type` and `compare_server_default`, so
  `alembic check` reports a real difference instead of staying silent.
* Test data is generated; no real person or company appears anywhere in this
  repository.
