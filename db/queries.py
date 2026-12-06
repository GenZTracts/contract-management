"""All SQL for the application lives in the db folder.

Department visibility rules are written once, here (visibility_condition), and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from db.connection import get_connection


# --- Users --------------------------------------------------------------------

_USER_COLUMNS = "user_id, email, display_name, role, department_id, is_active"


def _user_dict(row) -> dict:
    return {
        "user_id": row.user_id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "department_id": row.department_id,
        "is_active": bool(row.is_active),
    }


def get_user_for_login(email: str) -> dict | None:
    """The user with this email, including password_hash, or None.

    Only the sign-in check uses this. The hash never goes into the session or a template.
    """
    sql = f"SELECT {_USER_COLUMNS}, password_hash FROM users WHERE email = ?"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    if row is None:
        return None
    user = _user_dict(row)
    user["password_hash"] = row.password_hash
    return user


def get_user_by_id(user_id: int) -> dict | None:
    """The active user with this id (no password hash), or None."""
    sql = f"SELECT {_USER_COLUMNS} FROM users WHERE user_id = ? AND is_active = 1"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, user_id).fetchone()
    return _user_dict(row) if row else None


# --- Department visibility ----------------------------------------------------
# The one place the rule is written. Every query that reads contracts calls it.
#   Admin, Legal, Finance    see every contract.
#   Department Head, Employee see only their own department's contracts (for now
#                             they see the same; the approval workflow will separate them).
#   Anyone else (no department, unknown role, no user) sees nothing.
# Uploads awaiting review follow the same rule (column u.department_id).

GLOBAL_ROLES = frozenset({"Admin", "Legal", "Finance"})
DEPARTMENT_ROLES = frozenset({"Department Head", "Employee"})
# The column is a fixed constant chosen by the caller, never user input.
_DEPARTMENT_COLUMNS = frozenset({"c.department_id", "d.department_id", "u.department_id"})


def visibility_condition(
    user: dict | None, column: str = "c.department_id"
) -> tuple[str, tuple]:
    """A parameterized SQL condition limiting rows to what `user` may see.

    Returns (sql_fragment, params). Put the fragment in a WHERE clause and the
    params after the query's other parameters.
    """
    if column not in _DEPARTMENT_COLUMNS:
        raise ValueError(f"Unknown department column: {column!r}")
    role = user.get("role") if user else None
    if role in GLOBAL_ROLES:
        return "1 = 1", ()
    if role in DEPARTMENT_ROLES and user.get("department_id") is not None:
        return f"{column} = ?", (user["department_id"],)
    return "1 = 0", ()


def can_see_department(user: dict | None, department_id: int | None) -> bool:
    """The same rule as visibility_condition, for one department id in Python."""
    role = user.get("role") if user else None
    if department_id is None:
        return False
    if role in GLOBAL_ROLES:
        return True
    return (
        role in DEPARTMENT_ROLES
        and user.get("department_id") is not None
        and user["department_id"] == department_id
    )


# --- Upload and approval rules --------------------------------------------------
#   Upload:  anyone who can see the department (Employee and Department Head for
#            their own department; Admin, Legal and Finance for any department).
#   Approve or reject: Admin and Legal for any department; Department Head for their
#            own department. Employee and Finance cannot approve.
#   Nobody approves or rejects their own upload.

APPROVER_ROLES_ANY_DEPARTMENT = frozenset({"Admin", "Legal"})
APPROVER_ROLES_OWN_DEPARTMENT = frozenset({"Department Head"})


def can_upload(user: dict | None, department_id: int | None) -> bool:
    return can_see_department(user, department_id)


def can_review(user: dict | None, upload: dict | None) -> bool:
    """Whether `user` may approve or reject `upload` (its department and uploader)."""
    if not user or not upload:
        return False
    if upload.get("uploaded_by") == user.get("user_id"):
        return False
    role = user.get("role")
    if role in APPROVER_ROLES_ANY_DEPARTMENT:
        return True
    return (
        role in APPROVER_ROLES_OWN_DEPARTMENT
        and user.get("department_id") is not None
        and user["department_id"] == upload.get("department_id")
    )


def can_edit_upload(user: dict | None, upload: dict | None) -> bool:
    """The uploader and anyone who may review it can correct the fields."""
    if not user or not upload:
        return False
    return upload.get("uploaded_by") == user.get("user_id") or can_review(user, upload)


def can_review_any(user: dict | None) -> bool:
    """Whether `user`'s role can approve uploads at all (there may be none waiting)."""
    if not user:
        return False
    role = user.get("role")
    return role in APPROVER_ROLES_ANY_DEPARTMENT or (
        role in APPROVER_ROLES_OWN_DEPARTMENT and user.get("department_id") is not None
    )


def reviewable_condition(user: dict | None, column: str = "u.department_id") -> tuple[str, tuple]:
    """A parameterized SQL condition for the uploads `user` may approve: the same rule as
    can_review, in SQL. Used for the review queue and its count; keep the two in step
    (tests/test_upload_rules.py compares them). `u.uploaded_by` is the uploader column."""
    if column != "u.department_id":
        raise ValueError(f"Unknown department column: {column!r}")
    if not can_review_any(user):
        return "1 = 0", ()
    if user["role"] in APPROVER_ROLES_ANY_DEPARTMENT:
        return "u.uploaded_by <> ?", (user["user_id"],)
    return f"{column} = ? AND u.uploaded_by <> ?", (user["department_id"], user["user_id"])


# --- Departments ---------------------------------------------------------------

LIST_DEPARTMENTS_SELECT = """
    SELECT d.name, COUNT(c.contract_id) AS contract_count
    FROM departments AS d
    LEFT JOIN contracts AS c ON c.department_id = d.department_id
"""
LIST_DEPARTMENTS_TAIL = """
    GROUP BY d.department_id, d.name
    ORDER BY d.name
"""


def build_departments_sql(condition: str) -> str:
    """The departments SQL with a visibility condition from visibility_condition()."""
    return f"{LIST_DEPARTMENTS_SELECT} WHERE {condition} {LIST_DEPARTMENTS_TAIL}"


def list_departments_with_counts(user: dict) -> list[dict]:
    """The departments `user` may see, each with its number of contracts, by name.

    Departments with no contracts are included (LEFT JOIN). A scoped user sees
    only their own department; a user with no access sees none.
    """
    condition, params = visibility_condition(user, "d.department_id")
    with get_connection() as conn:
        rows = (
            conn.cursor()
            .execute(build_departments_sql(condition), *params)
            .fetchall()
        )
    return [{"name": r.name, "contract_count": r.contract_count} for r in rows]


# --- Loader queries -----------------------------------------------------------
# These take an open cursor so the caller can run a whole load in one transaction.


def get_department_id_by_name(cursor, name: str) -> int | None:
    sql = "SELECT department_id FROM departments WHERE name = ?"
    row = cursor.execute(sql, name).fetchone()
    return row.department_id if row else None


def get_user_id_by_email(cursor, email: str) -> int | None:
    sql = "SELECT user_id FROM users WHERE email = ?"
    row = cursor.execute(sql, email).fetchone()
    return row.user_id if row else None


def insert_user(
    cursor, *, email, display_name, role, department_id, password_hash
) -> None:
    sql = """
        INSERT INTO users (email, display_name, role, department_id, password_hash)
        VALUES (?, ?, ?, ?, ?)
    """
    cursor.execute(sql, email, display_name, role, department_id, password_hash)


def update_user(
    cursor, user_id, *, display_name, role, department_id, password_hash
) -> None:
    sql = """
        UPDATE users
        SET display_name = ?, role = ?, department_id = ?,
            password_hash = ?, is_active = 1
        WHERE user_id = ?
    """
    cursor.execute(sql, display_name, role, department_id, password_hash, user_id)


def contract_exists(cursor, pdf_path: str) -> bool:
    sql = "SELECT 1 FROM contracts WHERE pdf_path = ?"
    return cursor.execute(sql, pdf_path).fetchone() is not None


def insert_contract(
    cursor,
    *,
    title,
    department_id,
    created_by,
    status,
    counterparty,
    contract_type,
    services,
    start_date,
    end_date,
    auto_renew,
    notice_period_days,
    value,
    pdf_path,
) -> int:
    """Insert one contract and return its new contract_id."""
    sql = """
        INSERT INTO contracts (
            title, department_id, created_by, status,
            counterparty, contract_type, services, start_date, end_date,
            auto_renew, notice_period_days, value, pdf_path
        )
        OUTPUT INSERTED.contract_id
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    row = cursor.execute(
        sql,
        title,
        department_id,
        created_by,
        status,
        counterparty,
        contract_type,
        services,
        start_date,
        end_date,
        auto_renew,
        notice_period_days,
        value,
        pdf_path,
    ).fetchone()
    return row.contract_id


# --- Contract categories -------------------------------------------------------

# The date comes from the database (GETDATE), never from Python. The three
# conditions do not overlap and cover every row (end_date is NOT NULL), so the
# counts add up to the total. They are fixed constants, never built from user
# input. The dashboard counts and the filtered list both use them, so the two
# cannot disagree.
CATEGORY_CONDITIONS = {
    "expired": "c.end_date < CAST(GETDATE() AS DATE)",
    "coming_due": (
        "c.end_date >= CAST(GETDATE() AS DATE)"
        " AND c.end_date <= DATEADD(DAY, 90, CAST(GETDATE() AS DATE))"
    ),
    "active": "c.end_date > DATEADD(DAY, 90, CAST(GETDATE() AS DATE))",
}

CATEGORY_NAMES = {
    "active": "Active",
    "expired": "Expired",
    "coming_due": "Coming due",
}

CONTRACT_COUNTS_SQL = (
    "SELECT "
    + ", ".join(
        f"COUNT(CASE WHEN {cond} THEN 1 END) AS {name}"
        for name, cond in CATEGORY_CONDITIONS.items()
    )
    + " FROM contracts AS c"
)


def get_contract_counts(user: dict) -> dict:
    """Counts of active, expired and coming-due contracts `user` may see, in one query."""
    condition, params = visibility_condition(user)
    sql = f"{CONTRACT_COUNTS_SQL} WHERE {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, *params).fetchone()
    return {
        "active": row.active,
        "expired": row.expired,
        "coming_due": row.coming_due,
    }


# --- Contract list and detail -------------------------------------------------

LIST_CONTRACTS_SQL = """
    SELECT c.contract_id, c.counterparty, c.contract_type,
           d.name AS department, c.end_date, c.value, c.status
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
LIST_CONTRACTS_ORDER = " ORDER BY c.end_date, c.contract_id"


def build_list_sql(condition: str, category: str | None = None) -> str:
    """The list SQL: the visibility condition, plus one fixed category condition."""
    if category is not None and category not in CATEGORY_CONDITIONS:
        raise ValueError(f"Unknown category: {category!r}")
    where = f" WHERE {condition}"
    if category is not None:
        where += f" AND {CATEGORY_CONDITIONS[category]}"
    return LIST_CONTRACTS_SQL + where + LIST_CONTRACTS_ORDER


def list_contracts(user: dict, category: str | None = None) -> list[dict]:
    """Contracts `user` may see, soonest end date first, optionally in one category."""
    condition, params = visibility_condition(user)
    sql = build_list_sql(condition, category)
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "counterparty": r.counterparty,
            "contract_type": r.contract_type,
            "department": r.department,
            "end_date": r.end_date,
            "value": r.value,
            "status": r.status,
        }
        for r in rows
    ]


def get_contract(user: dict, contract_id: int) -> dict | None:
    """Every contract field plus the department name, or None.

    None means "no such contract" and "not one this user may see" alike, so the
    caller cannot tell them apart.
    """
    condition, params = visibility_condition(user)
    sql = f"""
        SELECT c.contract_id, c.title, c.department_id, d.name AS department,
               c.created_by, c.status, c.created_at,
               c.counterparty, c.contract_type, c.services,
               c.start_date, c.end_date, c.auto_renew, c.notice_period_days,
               c.value, c.pdf_path
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.contract_id = ? AND {condition}
    """
    with get_connection() as conn:
        r = conn.cursor().execute(sql, contract_id, *params).fetchone()
    if r is None:
        return None
    return {
        "contract_id": r.contract_id,
        "title": r.title,
        "department_id": r.department_id,
        "department": r.department,
        "created_by": r.created_by,
        "status": r.status,
        "created_at": r.created_at,
        "counterparty": r.counterparty,
        "contract_type": r.contract_type,
        "services": r.services,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "auto_renew": bool(r.auto_renew),
        "notice_period_days": r.notice_period_days,
        "value": r.value,
        "pdf_path": r.pdf_path,
    }


def get_contract_pdf_path(user: dict, contract_id: int) -> str | None:
    """The stored PDF path (relative to PDF_BASE_DIR), or None.

    None means no such contract or one this user may not see.
    """
    condition, params = visibility_condition(user)
    sql = f"SELECT c.pdf_path FROM contracts AS c WHERE c.contract_id = ? AND {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, contract_id, *params).fetchone()
    return row.pdf_path if row else None


# --- Departments for forms ------------------------------------------------------


def list_departments(user: dict) -> list[dict]:
    """The departments `user` may see (id and name), by name. For form drop-downs."""
    condition, params = visibility_condition(user, "d.department_id")
    sql = f"SELECT d.department_id, d.name FROM departments AS d WHERE {condition} ORDER BY d.name"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [{"department_id": r.department_id, "name": r.name} for r in rows]


def list_all_department_names() -> list[str]:
    """Every department name. For the extraction worker only, never shown to a user."""
    with get_connection() as conn:
        rows = conn.cursor().execute("SELECT name FROM departments ORDER BY name").fetchall()
    return [r.name for r in rows]


# --- Contract uploads -----------------------------------------------------------
# Every read for a user goes through visibility_condition on u.department_id, so an
# upload in another department looks exactly like a missing one.

UPLOAD_STATUSES = ("Processing", "Needs review", "Approved", "Rejected", "Failed")
# The contract fields a reviewer edits. Fixed names, never from user input.
UPLOAD_FIELDS = (
    "title",
    "counterparty",
    "contract_type",
    "services",
    "start_date",
    "end_date",
    "auto_renew",
    "notice_period_days",
    "value",
)

_UPLOAD_SELECT = f"""
    SELECT u.upload_id, u.original_filename, u.stored_path, u.file_sha256, u.file_size,
           u.page_count, u.department_id, d.name AS department, u.uploaded_by,
           up.display_name AS uploaded_by_name, u.uploaded_at, u.status,
           u.extraction_method, u.extraction_error, u.extraction_details,
           {", ".join("u." + f for f in UPLOAD_FIELDS)},
           u.reviewed_by, rv.display_name AS reviewed_by_name, u.reviewed_at,
           u.rejection_reason, u.contract_id
    FROM contract_uploads AS u
    JOIN departments AS d ON d.department_id = u.department_id
    JOIN users AS up ON up.user_id = u.uploaded_by
    LEFT JOIN users AS rv ON rv.user_id = u.reviewed_by
"""


def _upload_dict(r) -> dict:
    out = {
        "upload_id": r.upload_id,
        "original_filename": r.original_filename,
        "stored_path": r.stored_path,
        "file_sha256": r.file_sha256,
        "file_size": r.file_size,
        "page_count": r.page_count,
        "department_id": r.department_id,
        "department": r.department,
        "uploaded_by": r.uploaded_by,
        "uploaded_by_name": r.uploaded_by_name,
        "uploaded_at": r.uploaded_at,
        "status": r.status,
        "extraction_method": r.extraction_method,
        "extraction_error": r.extraction_error,
        "extraction_details": r.extraction_details,
        "reviewed_by": r.reviewed_by,
        "reviewed_by_name": r.reviewed_by_name,
        "reviewed_at": r.reviewed_at,
        "rejection_reason": r.rejection_reason,
        "contract_id": r.contract_id,
    }
    for f in UPLOAD_FIELDS:
        out[f] = getattr(r, f)
    if out["auto_renew"] is not None:
        out["auto_renew"] = bool(out["auto_renew"])
    return out


def find_duplicate_upload(file_sha256: str) -> int | None:
    """The id of an earlier upload of the same file that is not Rejected or Failed."""
    sql = """
        SELECT TOP 1 upload_id FROM contract_uploads
        WHERE file_sha256 = ? AND status NOT IN ('Rejected', 'Failed')
        ORDER BY upload_id
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, file_sha256).fetchone()
    return row.upload_id if row else None


def create_upload(
    *, original_filename, stored_path, file_sha256, file_size, department_id, uploaded_by
) -> int:
    """Record a new upload in status Processing and return its id."""
    sql = """
        INSERT INTO contract_uploads (
            original_filename, stored_path, file_sha256, file_size, department_id, uploaded_by
        )
        OUTPUT INSERTED.upload_id
        VALUES (?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        row = (
            conn.cursor()
            .execute(sql, original_filename, stored_path, file_sha256, file_size,
                     department_id, uploaded_by)
            .fetchone()
        )
        conn.commit()
    return row.upload_id


def get_upload_path_for_processing(upload_id: int) -> str | None:
    """The stored path of an upload in Processing, for the extraction worker only."""
    sql = "SELECT stored_path FROM contract_uploads WHERE upload_id = ? AND status = 'Processing'"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id).fetchone()
    return row.stored_path if row else None


def save_extraction(
    upload_id: int, *, method, page_count, text, details_json, fields: dict
) -> None:
    """Store what extraction found and move the upload to Needs review."""
    sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
    sql = f"""
        UPDATE contract_uploads
        SET status = 'Needs review', extraction_method = ?, page_count = ?,
            extracted_text = ?, extraction_details = ?, extraction_error = NULL, {sets}
        WHERE upload_id = ? AND status = 'Processing'
    """
    values = [fields.get(f) for f in UPLOAD_FIELDS]
    with get_connection() as conn:
        conn.cursor().execute(sql, method, page_count, text, details_json, *values, upload_id)
        conn.commit()


def mark_upload_failed(upload_id: int, error: str) -> None:
    sql = """
        UPDATE contract_uploads SET status = 'Failed', extraction_error = ?
        WHERE upload_id = ? AND status = 'Processing'
    """
    with get_connection() as conn:
        conn.cursor().execute(sql, error[:500], upload_id)
        conn.commit()


# An upload still Processing after this long was interrupted (for example by a restart).
STUCK_PROCESSING_MINUTES = 15


def retry_upload(user: dict, upload_id: int) -> bool:
    """Put a Failed (or stuck Processing) upload the user may see back into Processing."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        UPDATE u SET status = 'Processing', extraction_error = NULL
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND {condition}
          AND (u.status = 'Failed'
               OR (u.status = 'Processing'
                   AND u.uploaded_at < DATEADD(MINUTE, -{STUCK_PROCESSING_MINUTES}, SYSUTCDATETIME())))
    """
    with get_connection() as conn:
        count = conn.cursor().execute(sql, upload_id, *params).rowcount
        conn.commit()
    return count == 1


UPLOAD_VIEWS = ("mine", "review")


def list_uploads(
    user: dict, status: str | tuple | None = None, view: str | None = None
) -> list[dict]:
    """Uploads `user` may see, newest first.

    status limits to one status, or to any of a tuple of statuses. view "mine" limits to the user's own uploads; view
    "review" limits to uploads waiting for review that the user may approve.
    """
    statuses = (status,) if isinstance(status, str) else tuple(status or ())
    for each in statuses:
        if each not in UPLOAD_STATUSES:
            raise ValueError(f"Unknown upload status: {each!r}")
    if view is not None and view not in UPLOAD_VIEWS:
        raise ValueError(f"Unknown upload view: {view!r}")
    condition, params = visibility_condition(user, "u.department_id")
    sql = _UPLOAD_SELECT + f" WHERE {condition}"
    args = list(params)
    if view == "review":
        statuses = ("Needs review",)
        review_sql, review_params = reviewable_condition(user)
        sql += f" AND {review_sql}"
        args.extend(review_params)
    elif view == "mine":
        sql += " AND u.uploaded_by = ?"
        args.append(user["user_id"])
    if len(statuses) == 1:
        sql += " AND u.status = ?"
        args.extend(statuses)
    elif statuses:
        sql += " AND u.status IN (" + ", ".join("?" for _ in statuses) + ")"
        args.extend(statuses)
    sql += " ORDER BY u.uploaded_at DESC, u.upload_id DESC"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *args).fetchall()
    return [_upload_dict(r) for r in rows]


def count_uploads_awaiting_review(user: dict) -> int:
    """Uploads waiting for review that `user` may approve (never their own)."""
    condition, params = visibility_condition(user, "u.department_id")
    review_sql, review_params = reviewable_condition(user)
    sql = f"""
        SELECT COUNT(*) AS n FROM contract_uploads AS u
        WHERE u.status = 'Needs review' AND {condition} AND {review_sql}
    """
    with get_connection() as conn:
        return conn.cursor().execute(sql, *params, *review_params).fetchone().n


def count_my_uploads_awaiting_review(user: dict) -> int:
    """The user's own uploads that are waiting for someone else to approve."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        SELECT COUNT(*) AS n FROM contract_uploads AS u
        WHERE u.status = 'Needs review' AND u.uploaded_by = ? AND {condition}
    """
    with get_connection() as conn:
        return conn.cursor().execute(sql, user["user_id"], *params).fetchone().n


def get_upload(user: dict, upload_id: int) -> dict | None:
    """One upload, or None if it does not exist or `user` may not see it."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = _UPLOAD_SELECT + f" WHERE u.upload_id = ? AND {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id, *params).fetchone()
    return _upload_dict(row) if row else None


def get_upload_text(user: dict, upload_id: int) -> str | None:
    """The text read from the PDF (for reviewers), or None."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        SELECT u.extracted_text FROM contract_uploads AS u
        WHERE u.upload_id = ? AND {condition}
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id, *params).fetchone()
    return row.extracted_text if row else None


def update_upload_fields(user: dict, upload_id: int, department_id: int, fields: dict) -> bool:
    """Save a reviewer's corrections. Only for an upload in Needs review the user may see."""
    condition, params = visibility_condition(user, "u.department_id")
    sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
    sql = f"""
        UPDATE u SET department_id = ?, {sets}
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND {condition}
    """
    values = [fields.get(f) for f in UPLOAD_FIELDS]
    with get_connection() as conn:
        count = conn.cursor().execute(sql, department_id, *values, upload_id, *params).rowcount
        conn.commit()
    return count == 1


def approve_upload(user: dict, upload_id: int, department_id: int, fields: dict) -> int | None:
    """In one transaction: insert the contract, mark the upload Approved and link them.

    Locks the upload row and checks again that it is in Needs review, that `user`
    may see it and may review it. Returns the new contract_id, or None if any check
    fails (nothing is written then).
    """
    condition, params = visibility_condition(user, "u.department_id")
    lock_sql = f"""
        SELECT u.upload_id, u.stored_path, u.department_id, u.uploaded_by
        FROM contract_uploads AS u WITH (UPDLOCK, ROWLOCK)
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND {condition}
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            row = cursor.execute(lock_sql, upload_id, *params).fetchone()
            upload = (
                {"department_id": row.department_id, "uploaded_by": row.uploaded_by}
                if row else None
            )
            if (
                row is None
                or not can_review(user, upload)
                or not can_review(user, {**upload, "department_id": department_id})
            ):
                conn.rollback()
                return None
            contract_id = insert_contract(
                cursor,
                department_id=department_id,
                created_by=row.uploaded_by,
                status="Approved",
                pdf_path=row.stored_path,
                **{f: fields[f] for f in UPLOAD_FIELDS},
            )
            sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
            cursor.execute(
                f"""
                UPDATE contract_uploads
                SET status = 'Approved', contract_id = ?, department_id = ?,
                    reviewed_by = ?, reviewed_at = SYSUTCDATETIME(), {sets}
                WHERE upload_id = ?
                """,
                contract_id, department_id, user["user_id"],
                *[fields[f] for f in UPLOAD_FIELDS], upload_id,
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return contract_id


def reject_upload(user: dict, upload_id: int, reason: str) -> bool:
    """Mark an upload Rejected. Checks visibility, status and the review rule."""
    upload = get_upload(user, upload_id)
    if upload is None or upload["status"] != "Needs review" or not can_review(user, upload):
        return False
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        UPDATE u SET status = 'Rejected', rejection_reason = ?,
               reviewed_by = ?, reviewed_at = SYSUTCDATETIME()
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND u.uploaded_by <> ?
              AND {condition}
    """
    with get_connection() as conn:
        count = (
            conn.cursor()
            .execute(sql, reason[:500], user["user_id"], upload_id, user["user_id"], *params)
            .rowcount
        )
        conn.commit()
    return count == 1
