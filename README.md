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

## What the pages do

- **Dashboard** (`/`): for one department (or all, for Admin, Legal and Finance, with a department
  picker). It shows contracts in force, the money in force and per year, what is coming due,
  expired contracts, cancel-by dates (missed or coming up) and a breakdown by type and
  counterparty. The main numbers link to the matching contracts list.
- **Contracts** (`/contracts`): search (every word must appear in the counterparty, services,
  type or title), drop-downs for department, type and status, sortable columns, a Cancel by
  column and 10 contracts per page. **Export CSV** downloads every contract matching the
  current search and filters (up to 10,000), for the same people who can see them.
- **Contract page** (`/contracts/{id}`): the status, days left, the cancel-by date (red when
  missed), yearly cost, where the contract came from (who uploaded and approved it), the PDF
  and the change history. A contract outside your scope gives 404.
- **Uploads** (`/uploads`): the review queue (see below).

"Today" is always the database date. A contract is **Active** when it ends in more than 90 days,
**Coming due** within 90 days and **Expired** after its end date. These are worked out from the
end date; the stored `contracts.status` is always "Approved" and is not shown.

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

**A file can only become one contract.** Each contract keeps the SHA-256 of its PDF and the
database refuses a second contract with the same hash (`uq_contracts_file_sha256`). The upload
page also refuses a file that is already a contract, and approval reports it if two uploads of
the same file race.

## Correct a contract

An **Admin** can correct an approved contract (typos and mistakes) with the **Edit** button on
the contract page: title, counterparty, type, services, dates, auto-renew, notice days and value.
The department and the PDF cannot be changed. Amendments and renewals are not edits and will
come through the renewal flow, which is not built yet.

Every change is saved with a row in `contract_changes` (who, when, old value, new value) in the
same transaction, and the history shows on the contract page to anyone who can see it. Each
contract has a `version`; if someone else edits first, your form is refused with a message
instead of overwriting their change.

## Audit log of exports

Every CSV export writes one row to `export_log` (who, when, how many contracts, which filters)
before the file is sent. If the row cannot be written, nothing is downloaded. There is no page
for reading the log yet; query the table.

How well does the reader work? Compare it with the answer key for the 20 sample contracts:
```
python -m scripts.evaluate_extraction
```
Changing the reading rules (`app/extraction/fields.py`)? Run that first, and `pytest`.

## Development helpers

Development only: each script refuses to run unless `APP_ENV=development`.

- `python -m scripts.load_sample_contracts` loads the 20 sample contracts straight into the
  database (after `python -m db.migrate --seed-dev`). Loading through the upload page works too
  and records who uploaded and approved each one.
- `python -m scripts.reset_contracts` deletes every contract and upload (with `--yes` to skip the
  question, `--backup FILE` to choose the backup path). It first writes a JSON backup of both
  tables, deletes in one transaction, restarts the id counters and removes the uploaded PDFs under
  `uploads/`. The original sample PDFs are never touched. Use it before a migration that needs
  an empty `contracts` table. Migration 006 assumes that.
- `python -m scripts.evaluate_extraction` and `python -m scripts.create_dev_users` are described above.

## Test and lint

```
pytest
ruff check .
```
`tests/test_extraction_samples.py` runs OCR on all 20 samples and is very slow (it took about 40 minutes in one full run); skip it while
iterating with `pytest --deselect tests/test_extraction_samples.py`. The theme test fails if a
colour is written outside the `:root` block of `app.css` or if a page loads anything from another
host (the fonts are self-hosted, as the app must run unchanged in the hospital data center).

## Layout

- `app/` FastAPI app, Jinja2 templates, self-hosted Bootstrap CSS (no JavaScript)
- `app/extraction/` reads a contract PDF: text, OCR and the rules that find each field
- `app/uploads.py` the upload, review, approve and reject pages
- `app/contract_edit.py` the Admin edit page for approved contracts
- `app/web.py` shared template setup and filters; `app/static/` CSS (Gifford theme), fonts, logos
- `scripts/` development helpers (users, sample data, reset, extraction check)
- `db/` connection, all SQL (`queries.py`), migration runner, `migrations/`, `seed_dev.sql`
- `tests/` pytest tests

## Rules in short

Migrations are numbered and never edited after they run. All SQL is parameterized and
lives in `db/`. Secrets come from environment variables. Never push to `main`; open a
pull request for mentor review.
