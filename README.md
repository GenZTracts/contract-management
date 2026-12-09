# Hospital Contract Management System

Rural hospital contract management. Built by students with mentor review.
Read [CLAUDE.md](CLAUDE.md) for the stack and project rules. Use synthetic data only.

## What the app does

Gifford Contracts helps a rural hospital keep track of its vendor contracts (equipment
leases, staffing agencies, software licenses, supplies and so on). It answers questions
like: what is expiring soon, where does the money go, and did we miss a cancel-by date
on a contract that renews by itself?

| Page | Address | What it shows |
|---|---|---|
| Dashboard | `/dashboard` | Counts of Active, Expiring (next 30 days) and Expired contracts, a spend-by-department pie chart, bar charts for spend by contract type and top vendors, contracts ending each month, a contract-size histogram, a value-vs-time-to-expiry scatterplot, and a table of auto-renew cancel-by alerts. The count tiles link to the matching contract list. |
| Contracts | `/contracts` | The contract table: click a column heading to sort, filter by Active / Expiring / Expired, and choose 5, 10, 25, 50 or 100 contracts per page. |
| Contract detail | `/contracts/<id>` | One contract: overview, term and timeline, financials, renewal and notice, document. |
| About | `/about` | What the app is for, the statuses, who can see what, how to get access. Open to everyone, and the first page people see. |
| Log in, Sign up | `/login`, `/signup` | Sign up needs a username (work email, domain in `ACCESS_EMAIL_DOMAINS`), password and department. The person can log in once every approval is done; until then, logging in shows where the request stands or why it was declined. |
| Account requests | `/approvals` | Manager, then VP, then Biomed, IT, Facilities and Budget/Finance (any order). All must approve; one decline, with a reason, ends it. A Super Admin can view only. |
| Manage users | `/admin/users` | A Super Admin adds Managers, VPs (several departments) and reviewers. |

**Roles.** The name on screen, then the value stored in `users.role` where it differs:
Supervisor / User (`Employee`), Manager (`Department Head`), VP, Legal, Budget / Finance
(`Finance`), Biomed, IT, Facilities and Super Admin (`Admin`). Legal, Finance and Admin
see every department's contracts. Everyone else sees only their own departments (a VP can
have several), and a user with no department sees nothing. The rule is written once in
`visible_departments()` in `db/queries.py` and applies to every page and chart. The order
of account approvals is written once in `db/approval_rules.py`.

**Dates.** Expired means the end date is before today. Expiring means today through
today + 30 days. Active means more than 30 days away. One function,
`contract_status()` in `db/queries.py`, defines this for the whole app.

The charts are drawn on the server with HTML, CSS and SVG, so the app uses no JavaScript.

## Setup

1. Python 3.12 virtual environment:
   ```
   python3.12 -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Install the Microsoft ODBC Driver 18 for SQL Server (and unixODBC on macOS/Linux).
3. Create an empty database on SQL Server Express (for example `contracts_dev`).
4. Copy `.env.example` to `.env` and set `DB_CONNECTION_STRING` and `SECRET_KEY` (a long
   random value; the login pages need it). `DEV_SKIP_LOGIN=1` opens the pages without a
   login for local development only; it is ignored unless `APP_ENV=development`.
5. Apply migrations, and in development add the synthetic seed row:
   ```
   python -m db.migrate --seed-dev
   ```
   `--seed-dev` runs `db/seed_dev.sql` and only works when `APP_ENV=development`.
   Plain `python -m db.migrate` (production) never touches it.
6. Create the first Super Admin. The password is typed at a prompt:
   ```
   python -m scripts.create_admin --email admin@example.test --name "Synthetic Admin"
   ```
   Then log in and use **Manage users** to add a Manager and a VP for each department,
   and at least one account each for Biomed, IT, Facilities and Budget / Finance. A
   request waits until someone can approve its next step.

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000. The address redirects to the About page (`/about`), which is
also where you land after logging in. Log in first to see `/dashboard` and `/contracts`,
unless `DEV_SKIP_LOGIN=1` is set. `/health` reads one department row to prove the
database connection works.

## Test and lint

```
pytest
ruff check .
```

## Layout

- `app/` FastAPI app (`main.py` pages, `auth.py` sign up, log in, approvals and users, `security.py`
  password hashing and form tokens, `charts.py` chart geometry, `paging.py` pages),
  Jinja2 templates, self-hosted Bootstrap CSS (no JavaScript)
- `db/` connection, all SQL (`queries.py`, `auth_queries.py`), migration runner,
  `migrations/`, `seed_dev.sql`
- `scripts/` one-off tools, such as `create_admin.py`
- `sample_contracts/` the synthetic contracts and `answer_key.csv`
- `docs/` [DEPLOYMENT.md](docs/DEPLOYMENT.md): the checklist for the hospital Windows server
- `tests/` pytest tests (the department visibility rules have the most)

## Status and known gaps

- The Dashboard and Contracts pages read `sample_contracts/answer_key.csv`, not the
  database. Moving them to SQL Server (with the visibility rules in `db/queries.py`) is
  the main piece of work left.
- Login: the shared development database also has another login implementation: accounts
  with `$argon2` password hashes, which cannot log in here, and migrations (`002`,
  `003_rename_pdf_filename`, `004_add_password_hash`, `009_login_security_and_vp`) that
  are not on this branch. The team needs to agree on one login system and one set of
  migrations.
- Contract upload, edit and approval are not built. Approvals cover accounts only.
- Users cannot yet be edited or deactivated on screen, and there is no email notice.
- Not built yet: reading contract PDFs (pdfplumber, OCR) and DocuSign status polling,
  both listed in the stack in CLAUDE.md. No password reset yet.

## Rules in short

Migrations are numbered and never edited after they run. All SQL is parameterized and
lives in `db/`. Secrets come from environment variables. Never push to `main`; open a
pull request for mentor review.
