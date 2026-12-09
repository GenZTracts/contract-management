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

## Roles

Seven roles. A person has exactly one. The role is set by a User admin, never by the person.

| Role | Sees | Upload | Approve | Edit | Manage users |
|---|---|---|---|---|---|
| Supervisor | contracts they uploaded | yes | no | no | no |
| Manager (department head) | their department | yes | yes | yes | no |
| VP | their department(s) | yes | yes | yes | no |
| Contract admin | every contract | yes | Facilities only | yes | no |
| User admin | no contracts | no | no | no | yes |
| Legal | every contract | no | no | no | no |
| Finance | every contract | no | no | no | no |

- Contract admin approves only contracts of the Facilities department.
- Upload is limited to the person's own department(s); a Contract admin may upload to any.
- Who sees what is decided in one place: `visibility_clause` in `db/queries.py`. A contract
  outside a person's scope is a 404 (the PDF too), the same as one that does not exist.
- User admin approves sign-ups and assigns the role and departments (`app/auth.py`).
- A new contract waits as a Draft until it is approved; an edit sends it back to Draft.
