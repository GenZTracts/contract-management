# Upload: what is done and what to build next

For the Upload group (Aalaya). The first version works: a person picks a PDF, the app reads it,
they check the values and save. It was compared with the mentor's `reference` branch and tested
against the 20 sample contracts. This page says what is right, and lists the work that is left,
most important first.

Read [FEATURES_TO_BUILD.md](FEATURES_TO_BUILD.md) (the rules for everyone) before you start.
Your files are `app/uploads.py`, `db/uploads.py`, `app/contract_reader.py` and your
migrations are numbered 060 to 069.

## What is already good (keep it)

- A PDF is checked: it must start with `%PDF-`, be 25 MB or less, and the form needs a token.
- The stored file name is the file's own SHA-256, never what the person typed.
- Who may upload, and into which department (`may_upload` and `upload_departments`).
- Text PDFs are read well: **all 14 text samples** give the right vendor, start date, end date
  and value.
- A contract outside your scope is a 404 (the PDF route uses the same rule).

## The big idea you need to understand

These contracts are **already signed and approved**. The app reads the PDF with a program, and a
program makes mistakes. So a second person must **check what was read** before the contract
counts. That is why a new contract waits as a **Draft**, and only an approval makes it real.

Right now a Draft is saved, but **nobody can approve it**, and Drafts are counted in the totals
as if they were approved. Task 1 fixes both.

## Task 1. Approve and reject a Draft (most important)

Rules (from the task sheet and CLAUDE.md):
- Manager and VP approve Drafts in their own department(s). Contract Admin approves **Facilities
  only**. Supervisor, Legal and Finance never approve.
- **Nobody approves their own upload.** A Manager who uploaded a contract needs someone else to
  approve it.
- Anyone who may approve can also **reject** a Draft, and must give a reason (at least 5
  characters). A rejected contract is kept, not deleted, with who rejected it, when and why.

What to build:
1. A "Pending approval" page or section listing the Drafts this person may approve. It already
   exists in a simple form on the Home tab (Aditi's work): link each row to the contract page.
2. On the contract page, for a Draft the person may approve: an **Approve** button and a
   **Reject** form with a reason. Plain HTML forms, no JavaScript, with a CSRF token.
3. `approve_contract` in `db/queries.py` already moves Draft to Approved and already applies the
   role, department and "Facilities only" rules. Use it. Add the missing rule that the approver
   is not the person who uploaded it (`contracts.created_by`).
4. Rejecting sets `status = 'Rejected'` (the column has no limit on its values, so no migration is
   needed for that) and writes the reason. You need somewhere to keep the reason and who
   rejected it: the existing `contract_changes` history is the right place.
5. Every approve and reject is written to the history, and uses `contracts.version` so two
   people cannot act on the same Draft at once.

Tests: approve works for the right roles; the uploader cannot approve; Contract Admin cannot
approve a non-Facilities contract; a reject needs a reason; another department's Draft gives 404;
a second approve on the same Draft is refused.

## Task 2. Keep Drafts out of the totals

A $5,000 Draft plus a $100 approved contract currently shows "2 contracts, $5,100" on Home.
Totals, value cards, the Dashboard and the contract counts must count **Approved contracts
only**. The Statistics tab already does this; copy that idea (`c["status"] != "Draft"`).
Drafts and Rejected contracts should still be listed in "Pending approval" and visible on the
Contracts list with their status shown.

Test: add one Approved and one Draft contract, and check the totals only count the Approved one.

## Task 3. Refuse a file that is already a contract

Today only files uploaded through the app are caught. A contract that was loaded earlier (for
example the 20 samples) is not, so uploading `c01_equipment_lease_pinegrove.pdf` again creates a
second copy. Also, two people uploading the same file at the same moment can both succeed.

1. Migration `060_...sql`: add `file_sha256 CHAR(64) NULL` to `contracts`, and a **unique
   index** on it where it is not NULL (`CREATE UNIQUE INDEX ... WHERE file_sha256 IS NOT NULL`).
2. Save the hash on every new contract. Fill it in for the contracts already loaded:
   update `scripts/load_sample_contracts.py` to store it, and write a small one-off script or
   migration step for the rows that already exist (read each stored PDF and hash it).
3. Check the hash, not the path. If the unique index refuses the insert, show the same friendly
   "already uploaded" message.
4. Do not tell a person which contract it is if they cannot see it (the reference only shows the
   contract number when the person may see that contract).

## Task 4. Read more fields from the PDF

Today only vendor, start date, end date and value are read. Type, services, whether it renews
automatically and the notice period are typed by hand every time. The reference reads all of them
(see `app/extraction/` on the `reference` branch, to read, not to copy).

Add: contract type (one of equipment lease, staffing agency, software license, maintenance,
supplies, consulting, other), services, auto-renew (yes or no) and notice period in days.

How to know you are done: `sample_contracts/answer_key.csv` lists the right answer for each of the
20 samples. Write a test that reads every text sample and compares each field with the key (the
existing `test_the_reader_agrees_with_the_answer_key_on_every_text_sample` does this for four
fields; extend it). A field the contract does not clearly state stays **empty**. Never guess.

## Task 5. Read scanned PDFs (OCR)

6 of the 20 samples are scans (`c02`, `c05`, `c09`, `c12`, `c16`, `c19`): they have no text, so
every field has to be typed. Use OCRmyPDF and Tesseract (already in the project stack) to add a
text layer, then read it the same way.

- OCR is slow, so do it **after** the page is returned (FastAPI `BackgroundTasks`) and show a
  "Processing" state that reloads itself with a `<meta http-equiv="refresh">` tag. No JavaScript.
  The reference's `app/uploads.py` shows one way (read, do not copy).
- If OCR fails, say so plainly and let the person type the values.
- Both tools must be installed on the server; add a line to the README.

## Task 6. Small clean-ups

- A file is saved to disk as soon as it is read, and stays there if the person never saves.
  Delete a staged file when the review is cancelled, or remove old unattached files in a script.
- If the reader found a department name in the text that differs from the one chosen, warn the
  person (the reference does).
- When a Supervisor's upload is approved, make that Supervisor the contract owner (the contract page
  already has an Owner section and `set_owner` in `db/contracts.py`). Ask the mentor first.

## How to check your work

1. `python -m pytest -q` and `ruff check .` pass.
2. Start the app, sign in as each dev account (`python -m scripts.create_dev_users`) and try:
   upload a text sample, upload a scan, upload the same file twice, approve as someone else,
   try to approve your own, reject with and without a reason.
3. Upload each of the 20 samples and compare the form with `answer_key.csv`.
