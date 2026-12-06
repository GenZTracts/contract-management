-- 005_create_contract_uploads.sql
-- Uploaded contract PDFs waiting for review. Never edit this file after it has run.
--
-- An upload holds the fields read from the PDF. A reviewer corrects them and approves
-- or rejects. Approving inserts one row into contracts and links it here (contract_id).
-- Nothing reaches contracts without an approval.
--
-- Status flow: Processing -> Needs review -> Approved | Rejected.
--              Processing -> Failed (the PDF could not be read; it can be retried).
-- The field columns are NULL until extraction finds a value or a reviewer types one.

CREATE TABLE contract_uploads (
    upload_id          INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    original_filename  NVARCHAR(255)  NOT NULL,  -- shown to people only, never used as a path
    stored_path        NVARCHAR(255)  NOT NULL UNIQUE,  -- relative to PDF_BASE_DIR
    file_sha256        CHAR(64)       NOT NULL,
    file_size          INT            NOT NULL,
    page_count         INT            NULL,
    department_id      INT            NOT NULL REFERENCES departments (department_id),
    uploaded_by        INT            NOT NULL REFERENCES users (user_id),
    uploaded_at        DATETIME2      NOT NULL DEFAULT SYSUTCDATETIME(),
    status             NVARCHAR(20)   NOT NULL DEFAULT 'Processing',
    extraction_method  NVARCHAR(10)   NULL,      -- text, ocr or mixed
    extraction_error   NVARCHAR(500)  NULL,
    extracted_text     NVARCHAR(MAX)  NULL,
    extraction_details NVARCHAR(MAX)  NULL,      -- JSON: confidence and evidence per field, warnings

    title              NVARCHAR(200)  NULL,
    counterparty       NVARCHAR(200)  NULL,
    contract_type      NVARCHAR(50)   NULL,
    services           NVARCHAR(500)  NULL,
    start_date         DATE           NULL,
    end_date           DATE           NULL,
    auto_renew         BIT            NULL,
    notice_period_days INT            NULL,
    value              DECIMAL(12, 2) NULL,

    reviewed_by        INT            NULL REFERENCES users (user_id),
    reviewed_at        DATETIME2      NULL,
    rejection_reason   NVARCHAR(500)  NULL,
    contract_id        INT            NULL REFERENCES contracts (contract_id),

    CONSTRAINT ck_uploads_status CHECK (
        status IN ('Processing', 'Needs review', 'Approved', 'Rejected', 'Failed')),
    CONSTRAINT ck_uploads_method CHECK (
        extraction_method IS NULL OR extraction_method IN ('text', 'ocr', 'mixed')),
    CONSTRAINT ck_uploads_approved_has_contract CHECK (
        (status = 'Approved' AND contract_id IS NOT NULL)
        OR (status <> 'Approved' AND contract_id IS NULL)),
    CONSTRAINT ck_uploads_notice CHECK (notice_period_days IS NULL OR notice_period_days >= 0),
    CONSTRAINT ck_uploads_value  CHECK (value IS NULL OR value >= 0)
);

GO

CREATE INDEX ix_uploads_sha256 ON contract_uploads (file_sha256);
CREATE INDEX ix_uploads_department_status ON contract_uploads (department_id, status);
