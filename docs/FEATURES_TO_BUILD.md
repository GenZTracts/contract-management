# Features still to build

The app already signs people in, shows contracts by role, and has the Home, Contracts and
Dashboard tabs. This sheet lists what is missing. Each group builds its own part. The mentor's
`reference` branch has a working version of every item, to read when you are stuck. Do not copy
it: write your own and make the tests pass.

## Rules for everyone

1. **Login is the one thing you depend on.** In a route, add `user: dict = Depends(current_user)`
   (or call `current_user(request)` in `app/main.py`). You get
   `{user_id, email, display_name, role, department_id, department_ids, is_active}`.
   Never write your own sign-in.
2. **Your endpoints go in your own file**, for example `app/uploads.py` with an `APIRouter`, and
   your SQL in `db/uploads.py`. The only shared edits are one `app.include_router(...)` line in
   `app/main.py` and a link in `base.html`.
3. **Who sees what is decided in one place**: `visibility_clause` in `db/queries.py`. Use it in
   every query that returns contracts. A contract outside your scope is a 404, never a 403.
4. **No JavaScript. Parameterized SQL only. Synthetic data only.** Every feature needs tests;
   the role and department rules need the most.
5. **Migrations:** the next number in your range, never edit one that has run.
   Login 020-029, User management 030-039, Contracts 040-049, Dashboard 050-059, Upload 060-069.
6. Roles are in [CLAUDE.md](../CLAUDE.md). Check each page as every role that matters
   (`python -m scripts.create_dev_users` makes one test account per role).

## 1. Login
- Password reset by one-time link: a User admin creates a link for a person (shown once, valid
  24 hours, only a hash stored); the person opens `/reset/{token}` and sets a new password.
- A signed-in person changes their own password.
- A `/forgot` page that tells people to ask a User admin.

## 2. User management
- Edit an existing user: change role, departments, or turn the account off. A Supervisor or
  Manager has one department, a VP one or more, and the other roles none.
- Keep a history of access changes (who changed whose access, and when).
- A User admin cannot remove their own access.
- A turned-off account cannot sign in on its next click.

## 3. Contracts
- **Contract detail page** (`/contracts/{id}`): every field, the PDF link, state and days left,
  and the history of changes. Out of scope is a 404.
- **Edit contract** (Manager, VP and Contract admin only): fix typos. Use a version number so an
  old form cannot overwrite a newer edit, and record every changed field. Department and PDF
  cannot be edited.
- **Owner**: assign a Supervisor of the department as owner, and a "My contracts" filter.
- **CSV export** of the filtered list. Write a log row first; no log row, no download.
- **Paging** on the list, and the filters for "ending soon" and the notice window.

## 4. Dashboard
- A department filter (`?department=`). Out of scope is a 404.
- An "attention" list: missed cancel-by dates first, then contracts ending soon, at most 5.
- A summary per department for people who see several.
- A count of contracts waiting for approval, for people who may approve.

## 5. Upload
The first version is built. **What is left, in order, is in [UPLOAD_TASKS.md](UPLOAD_TASKS.md).**

- An upload page for a PDF (25 MB limit). Supervisor, Manager, VP and Contract admin may upload,
  only into their own department (Contract admin: any).
- Read the text out of the PDF (text PDFs with pdfplumber, scanned ones with OCR), fill in the
  contract fields, and let the uploader correct them.
- A contract starts as a Draft until a Manager, VP or Contract admin approves it
  (Contract admin: Facilities only). Nobody approves their own upload.
- Refuse a file that has already been uploaded (compare a SHA-256 of the file).

## Order that avoids waiting
Contract detail first (Edit and Upload link to it), then the rest in any order. Upload and
Edit can start as soon as the detail page exists.
