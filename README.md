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
5. Apply migrations, and in development add the synthetic seed row:
   ```
   python -m db.migrate --seed-dev
   ```
   `--seed-dev` runs `db/seed_dev.sql` and only works when `APP_ENV=development`.
   Plain `python -m db.migrate` (production) never touches it.
6. Development only: one test account per role, then the 20 sample contracts
   (set `APP_ENV=development` and `DEV_USER_PASSWORD`, at least 12 characters, in `.env`):
   ```
   python -m scripts.create_dev_users
   python -m scripts.load_sample_contracts
   ```
   Sign in as `dev.supervisor@`, `dev.manager@`, `dev.vp@`, `dev.contractadmin@`,
   `dev.useradmin@`, `dev.legal@` or `dev.finance@` + `example.test`.
7. The first User admin in production: `python -m scripts.create_admin`.

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000 and sign in. Pages show a warning if the database cannot be reached.

## Test and lint

```
pytest
ruff check .
```

## Layout

- `app/main.py` the Home, Contracts and Dashboard tabs and the contract PDF
- `app/auth.py` sign up, sign in, account approvals and user management
- `app/templates/`, `app/static/` Jinja2 pages and self-hosted Bootstrap CSS (no JavaScript)
- `db/queries.py` contracts SQL and the role rules; `db/auth_queries.py` users and sessions
- `db/` also holds the connection, the migration runner, `migrations/` and `seed_dev.sql`
- `scripts/` development helpers (dev users, sample contracts)
- `tests/` pytest tests

## Rules in short

Migrations are numbered and never edited after they run. All SQL is parameterized and
lives in `db/`. Secrets come from environment variables. Never push to `main`; open a
pull request for mentor review.
