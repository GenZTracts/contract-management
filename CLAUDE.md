# Hospital Contract Management System

Rural hospital contract management. Built by students with mentor review. Production runs on the hospital's own Windows servers.

## Stack
- Python 3.12 and FastAPI
- Jinja2 templates, plain HTML forms, Bootstrap CSS (self-hosted). No JavaScript.
- SQL Server via pyodbc and plain SQL (Express edition in development)
- Numbered .sql migration scripts in db/migrations
- pdfplumber for text PDFs, Tesseract and OCRmyPDF for scanned PDFs
- DocuSign Python SDK, status by polling
- pytest and Ruff

## Rules
1. No JavaScript.
2. No Google-only services. The app must run unchanged in the hospital data center.
3. Parameterized SQL queries only. Never build SQL from user input.
4. All SQL lives in the db folder. Department visibility rules are written once there.
5. Migration scripts are numbered, run in order, and never edited after they have run.
6. Secrets and connection strings come from environment variables, never from code.
7. Use synthetic data only. Never real hospital data, patient names, or contract text.
8. Never push to main. Every change goes through a pull request that a mentor approves.
9. Every feature needs tests. The department visibility rules need the most.

## Roles, groups and permissions

What a person may do comes from **groups only**. Where they may do it comes from departments.

- Every person is in exactly one **core group** (their role: Supervisor, Manager, VP, Contract
  Admin, Legal, Finance or User Admin) and any number of **custom groups**. The database
  enforces one core group per person (`ux_group_members_one_core`, migration 043).
- A person's permissions (view, upload, approve, edit) are the union of every **active** group
  they are in. `db/auth_queries.py` `_with_access` builds `user["permissions"]` and
  `user["all_departments"]`; `can(user, action)` in `db/queries.py` reads only those. Nothing
  tests a role name to decide a permission. `users.role` is a label equal to the core group's name.
- A group may say its members **see all departments** (`user_groups.all_departments`). If any
  of a person's active groups has it, `visibility_clause` shows every contract and uploads may go
  to any department. Otherwise they see the departments in their `user_departments` rows
  (departments belong to the person, not to a group). Setting the flag asks for a confirmation and is logged.
- Core groups cannot be deactivated or have members edited (a person's role sets it). Changing a core
  group's permissions asks for a confirmation and is logged; the last group that allows "view"
  cannot lose it. Core groups are seeded by migration 044 and are editable like any group.
- The create-user form picks the core group (role) first and then optional extra groups.
- Permissions given straight to a person were turned into "Extra: ..." custom groups by migration 045.
  `user_permissions` is no longer read or written.

| Core group | Allows | Sees all departments |
|---|---|---|
| Supervisor | view, upload | no |
| Manager (department head) | view, upload, approve, edit | no |
| VP | view, upload, approve, edit | no |
| Contract admin | view, upload, approve, edit | yes |
| Legal | view | yes |
| Finance | view | yes |
| User admin | none (manages users) | no |

Hard rules that stay in code, because they depend on the contract: nobody approves their own
upload; only a Draft is decided; a Contract admin approves only Facilities contracts; "Manage
users" is not a permission (only the User admin role has it).

- Who sees what is decided in one place: `visibility_clause` in `db/queries.py`. A contract
  outside a person's scope is a 404 (the PDF too), the same as one that does not exist.
- User admin approves sign-ups and assigns the role and departments (`app/auth.py`).
- A new contract waits as a Draft until it is approved; an edit sends it back to Draft.
