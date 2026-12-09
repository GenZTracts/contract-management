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

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000. The home page reads one department row to prove the
database connection works.

## Roles and the dashboard

Everyone logs in and lands on `/dashboard`. What each role sees is decided in one place,
`db/queries.py`:

| Role | Sees |
|---|---|
| Supervisor | only the contracts they loaded |
| Manager | every contract in their own department |
| Vice President | every contract in the departments listed under them |
| Superadmin | every contract |

New sign-ups are inactive until a Superadmin approves them at `/admin/users` and chooses a
role (and, for a Vice President, their departments). Run `python -m db.migrate` first: migration
`004` switches the database to these four roles.

Create the first Superadmin, or a development test user for any role (password typed at a prompt):

```
python -m scripts.create_user --email boss@example.test --name "Synthetic Boss"
python -m scripts.create_user --email vp@example.test --name "Synthetic VP" \
    --role "Vice President" --vp-departments "Synthetic Cardiology,Synthetic Radiology"
```

`python -m scripts.load_sample_contracts` (development only) loads the 20 synthetic contracts as
the seed Superadmin, so Supervisors see none of them until they load contracts of their own.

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
