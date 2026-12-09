# Deploying Gifford Contracts on a hospital Windows server

This is a checklist for the mentor and hospital IT. It describes what is needed to run
the app on the hospital's own Windows server. Everything here uses synthetic data until
the mentor says otherwise.

## What the app needs

| Need | Detail |
|---|---|
| Python | 3.12 |
| Database | A SQL Server the hospital owns (not Cloud SQL or any Google-only service, project rule 2) |
| ODBC driver | Microsoft ODBC Driver 18 for SQL Server, installed on the server |
| Packages | `pip install -r requirements.txt` (no extra packages for login; it uses the standard library) |
| HTTPS | A TLS certificate on the web address staff will use |

## Steps

1. **Get the code.** Deploy from `main` after the pull request has been approved by a
   mentor. Do not deploy from a personal branch.
2. **Create a virtual environment and install packages.**
   ```
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
3. **Create the production `.env`** next to `app/`. Never commit it. Set:

   | Setting | Production value |
   |---|---|
   | `DB_CONNECTION_STRING` | The hospital SQL Server, with a database account that has only the rights the app needs |
   | `SECRET_KEY` | A new long random value, for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Not the development one |
   | `COOKIE_SECURE` | `1` (cookies are only sent over HTTPS) |
   | `APP_ENV` | `production` (anything except `development`) |
   | `DEV_SKIP_LOGIN` | Leave out, or `0`. It must never be `1` on a server others can reach. It only works when `APP_ENV=development`, but do not rely on that alone |

4. **Apply the database migrations:** `python -m db.migrate`. Do **not** run
   `--seed-dev` in production; it refuses unless `APP_ENV=development`.
5. **Create the first Super Admin** (nobody exists yet to approve accounts):
   `python -m scripts.create_admin --email <address> --name "<name>"`. The password is
   typed at a prompt. Make sure the `departments` table holds the hospital's departments.
   Then log in and use **Manage users** (`/admin/users`) to add a Manager and a VP for
   each department, and accounts for Biomed, IT, Facilities and Budget / Finance.
6. **Run the app as a Windows service** so it starts with the server and restarts after a
   crash. A service wrapper such as NSSM works. The command it runs:
   ```
   .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
   Keep `--workers 1`: the failed-login limit is kept in memory per process.
7. **Put HTTPS in front.** Use IIS (with URL Rewrite and ARR) or another reverse proxy to
   serve `https://<hospital address>` and forward to `127.0.0.1:8000`. The app itself
   listens only on the server, not on the network.
8. **Firewall.** Allow port 443 from the staff network only. Do not expose port 8000 or
   the SQL Server port to the internet.
9. **Check it works.** Open `/health` (it reads one department row, so it proves the
   database connection). Set `ACCESS_EMAIL_DOMAINS` to the hospital's email domain, and
   keep the site reachable only from the hospital network (the sign-up page is open to
   people not logged in). Then sign up as a test user and approve it in order: Manager,
   VP, then Biomed, IT, Facilities and Budget / Finance (`/approvals`). Log in as the
   test user and confirm they see only their own department.

## Things the mentor should know before go-live

- **Contract data still comes from `sample_contracts/answer_key.csv`.** The Dashboard and
  Contracts pages do not read the database yet. Moving them to SQL Server (with the
  department visibility rules applied in `db/queries.py`) is the main piece of work left.
- **Two sets of migrations.** The shared development database has migrations
  `002_add_contract_fields`, `003_rename_pdf_filename`, `004_add_password_hash` and
  `009_login_security_and_vp` that are not on this branch. This branch's
  `003_add_login.sql` was changed to skip `users.password_hash` where it already exists,
  and `003`, `010` and `011` have been applied there. Combine everything into one set,
  and test it on an empty database, before the first production run.
- **Two login systems.** The development database has accounts with `$argon2` password
  hashes from another login implementation. This app verifies `scrypt` hashes only, so
  those accounts cannot log in here. Decide which login system is the real one.
- **A declined request keeps its password hash**, so the person can log in to read the
  reason. Decide how long to keep it.
- **Users cannot be edited or deactivated on screen**, and temporary passwords set by a
  Super Admin cannot be changed by the user.
- **No password reset or change yet.**
- **Failed-login limit is per process and resets on restart.**
- **Backups and logs** are the hospital's to set up: database backups, and capturing the
  service's output.
- **Production must not use the development database** (a remote server at a public IP).
  Point `DB_CONNECTION_STRING` at the hospital's own SQL Server.

## Updating later

Pull the approved change from `main`, run `pip install -r requirements.txt` and
`python -m db.migrate`, then restart the service. Never edit a migration that has already
run; add a new numbered one.
