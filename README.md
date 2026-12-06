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
3. Install the OCR tools, used to read scanned and photographed contracts (typed PDFs do not need them):
   - macOS: `brew install tesseract ocrmypdf`
   - Windows: install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) and
     [Ghostscript](https://ghostscript.com/releases/gsdnld.html), and add both to `PATH`.
   - Without Tesseract the app still runs, but a scanned PDF will show "Failed" with a message,
     and the OCR tests are skipped.
   - macOS gotcha: this install can switch Homebrew's default OpenSSL to version 4, which breaks
     the SQL Server ODBC driver ("OpenSSL library could not be loaded"). Point it back with
     `ln -sfn ../Cellar/openssl@3/<version> /opt/homebrew/opt/openssl` (see `ls /opt/homebrew/Cellar/openssl@3`).
4. Create an empty database on SQL Server Express (for example `contracts_dev`).
5. Copy `.env.example` to `.env` and set `DB_CONNECTION_STRING`.
   Optionally set `PDF_BASE_DIR`, the folder PDFs are read from (default `sample_contracts`; production: a share such as `\\nas01\contracts`).
   Set `SECRET_KEY` (required, 32+ characters; the app will not start without it):
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   `SESSION_HTTPS_ONLY` controls the `Secure` flag on the session cookie. It defaults to
   `false` for development over plain http; set it to `true` in production behind HTTPS.
6. Apply migrations, and in development add the synthetic seed row:
   ```
   python -m db.migrate --seed-dev
   ```
   `--seed-dev` runs `db/seed_dev.sql` and only works when `APP_ENV=development`.
   Plain `python -m db.migrate` (production) never touches it.
7. Create the synthetic dev users (development only). Set `DEV_USER_PASSWORD` in `.env`, then:
   ```
   python -m scripts.create_dev_users
   ```
   It refuses to run unless `APP_ENV=development` and is safe to run twice (it resets each
   password to the current `DEV_USER_PASSWORD`). Users are `dev.admin@`, `dev.legal@`,
   `dev.finance@`, `dev.head@`, `dev.employee@` and `dev.employee.radiology@` `example.test`.
   Cardiology has the head and one employee; Radiology has the second employee.

## Run

```
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000 and sign in. Every page except `/login` needs a signed-in user,
and each user sees only the contracts their role allows (see `CLAUDE.md`).

## Upload a contract

Contracts get into the database by upload and review, not by hand-typing:

1. **Upload** (`/uploads/new`): choose a department and a PDF (up to 25 MB and 50 pages). Typed
   PDFs are read directly; scanned pages are read with OCR. Handwriting is read where possible;
   whatever cannot be read is left empty for the reviewer to type.
2. **Review** (`/uploads/{id}`): the PDF is shown beside the fields found in it. Each field says
   how sure the reader is (Found, Check, Not found) and quotes the words it came from.
3. **Approve or reject.** Approving creates the contract (status Approved) and links the PDF.
   Nothing reaches the contracts list before that.

Who can do what:

| Role | Upload for | Approve or reject |
|---|---|---|
| Admin, Legal | any department | any department |
| Finance | any department | no |
| Department Head | own department | own department |
| Employee | own department | no |

Nobody approves their own upload. Uploaded files are stored under `PDF_BASE_DIR/uploads/`
(in development `sample_contracts/uploads/`, which git ignores).

How well does the reader work? Compare it with the answer key for the 20 sample contracts:
```
python -m scripts.evaluate_extraction
```
Changing the reading rules (`app/extraction/fields.py`)? Run that first, and `pytest`.

## Test and lint

```
pytest
ruff check .
```

## Layout

- `app/` FastAPI app, Jinja2 templates, self-hosted Bootstrap CSS (no JavaScript)
- `app/extraction/` reads a contract PDF: text, OCR and the rules that find each field
- `app/uploads.py` the upload, review, approve and reject pages
- `db/` connection, all SQL (`queries.py`), migration runner, `migrations/`, `seed_dev.sql`
- `tests/` pytest tests

## Rules in short

Migrations are numbered and never edited after they run. All SQL is parameterized and
lives in `db/`. Secrets come from environment variables. Never push to `main`; open a
pull request for mentor review.
