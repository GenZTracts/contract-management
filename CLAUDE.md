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

Visibility is decided by role, in one function (`visibility_condition` in db/queries.py):
- Admin, Legal and Finance see all contracts.
- Department Head and Employee see only contracts in their own department.
- A user with no department and no global role sees nothing.
- A contract outside the user's scope returns 404 (not 403) on the detail page and the PDF route.

Employee and Department Head see the same contracts, but differ on approval of uploaded contracts:
- Anyone who can see a department can upload a contract PDF for it.
- Admin and Legal approve or reject any upload. A Department Head approves or rejects uploads for their own department. Employee and Finance cannot approve.
- Nobody approves their own upload. These rules are `can_upload`, `can_review` and `can_edit_upload` in db/queries.py.
- An uploaded contract reaches the contracts table only when a reviewer approves it.
