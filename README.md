# Hospital Contract Management System

Rural hospital contract management. Built by students with mentor review.
Read [CLAUDE.md](CLAUDE.md) for the stack and project rules. Use synthetic data only.

## Setup

1. Python 3.12 virtual environment:
   ```
   python3.12 -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Install the Microsoft ODBC Driver 18 for SQL Server (and unixODBC on macOS/Linux).
3. Create an empty database on SQL Server Express (for example `contracts_dev`).
4. Copy `.env.example` to `.env` and set `DB_CONNECTION_STRING`.
   Optionally set `PDF_BASE_DIR`, the folder PDFs are read from (default `sample_contracts`; production: a share such as `\\nas01\contracts`).
5. Apply migrations, and in development add the synthetic seed row:
   ```
   python -m db.migrate --seed-dev
   ```
   `--seed-dev` runs `db/seed_dev.sql` and only works when `APP_ENV=development`.
   Plain `python -m db.migrate` (production) never touches it.

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000. The home page reads one department row to prove the
database connection works.

## Test and lint

```
pytest
ruff check .
```

## Layout

- `app/` FastAPI app, Jinja2 templates, self-hosted Bootstrap CSS (no JavaScript)
- `db/` connection, all SQL (`queries.py`), migration runner, `migrations/`, `seed_dev.sql`
- `tests/` pytest tests

## Rules in short

Migrations are numbered and never edited after they run. All SQL is parameterized and
lives in `db/`. Secrets come from environment variables. Never push to `main`; open a
pull request for mentor review.
