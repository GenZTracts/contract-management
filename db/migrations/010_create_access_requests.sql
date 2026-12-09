-- 010_create_access_requests.sql
-- Requests for access, and the record of who approved or denied each one.
-- (002 and 004 to 009 are used by other branches.)
-- Never edit this file after it has run; add a new numbered script instead.

-- A users row is created only when a request is approved. password_hash is
-- cleared once the request is decided.
CREATE TABLE access_requests (
    request_id    INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    email         NVARCHAR(255)     NOT NULL,
    display_name  NVARCHAR(100)     NOT NULL,
    department_id INT               NOT NULL REFERENCES departments (department_id),
    reason        NVARCHAR(500)     NOT NULL,
    password_hash NVARCHAR(255)     NULL,
    status        NVARCHAR(10)      NOT NULL DEFAULT 'Pending',
    submitted_at  DATETIME2         NOT NULL DEFAULT SYSUTCDATETIME(),
    decided_by    NVARCHAR(255)     NULL,
    decided_at    DATETIME2         NULL,
    decision_note NVARCHAR(500)     NULL,
    CONSTRAINT ck_access_requests_status CHECK (status IN ('Pending', 'Approved', 'Denied'))
);
GO

-- At most one open request per email.
CREATE UNIQUE INDEX ux_access_requests_pending
    ON access_requests (email) WHERE status = 'Pending';
