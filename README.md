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

## User and Groups (User admin only)

The **User and Groups** tab (migration `014_user_groups.sql`) has four sections:
Users, Permissions, Groups and Activity.

- A User admin lands on the Users page after logging in (they see no contracts). Users and
  Activity have a search box and show 10 rows a page (the person can pick 10, 25 or 50);
  Groups has a search box only. Search
  and paging are done in SQL (`search_users`, `search_groups`, `search_audit`), and the
  search text is always a parameter with `%`, `_` and `[` taken literally.
- A User admin can add a user, edit their name, role and departments, reset their
  password, and **deactivate** or reactivate them. Nobody is ever deleted. A
  deactivated person cannot log in and is signed out at once.
- What a person may do (View, Upload, Approve, Edit) comes from groups only: the union of
  every active group they are in. Each person has one **core group**, which is their role
  (picked first on the Add user form, with what it allows shown beside it), plus any extra
  groups. Core groups are seeded by migration 044. A group can also say its members **see all
  departments**; otherwise a person sees only their own departments. Permissions never change
  which departments a person sees, a Contract admin still approves only Facilities
  contracts, and "Manage users" cannot be given. See CLAUDE.md.
- You cannot deactivate yourself or change your own role, and the last active User admin
  cannot be deactivated or changed to another role.
- Every change is written to `audit_log` and shown under Activity.
- Run migrations 043 to 045 before deploying this version: they add the core groups and put everyone in the group of their role, so nobody's access changes.

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000 and sign in. Pages show a warning if the database cannot be reached.

## Reading scanned PDFs (OCR)

A text PDF is read directly. A scanned PDF is drawn to images and read with Tesseract,
which runs on the server itself (no outside service). Install it once:

- Windows: install Tesseract (for example `winget install UB-Mannheim.TesseractOCR`). It is found
  in `C:\Program Files\Tesseract-OCR`, on the PATH, or at `TESSERACT_CMD` in `.env`.
- Linux: `apt install tesseract-ocr`.

Without Tesseract the app still works; a scanned PDF just opens with empty fields to type in.
The same file is never added twice: uploads are compared by their SHA-256, not their name
(migration `042_contract_file_hash.sql`).
Contracts that were loaded before that migration have no hash yet. After running it, run
this once (set `PDF_BASE_DIR` first). It only fills in empty hashes and is safe to run twice:

    python -m scripts.backfill_file_hashes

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
