-- 021_password_reset_and_lock.sql
-- Forgot-password requests, one-time reset links, account lock after repeated
-- wrong passwords, and the notifications a User Admin works through.
-- Never edit this file after it has run; add a new numbered script instead.

-- Consecutive wrong passwords, and when the account was locked (NULL = not locked).
-- A locked account stays locked until a User Admin unlocks it.
ALTER TABLE users ADD
    failed_login_count INT NOT NULL CONSTRAINT df_users_failed_login_count DEFAULT 0,
    locked_at          DATETIME2 NULL;
GO

CREATE TABLE password_reset_requests (
    request_id    INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    user_id       INT           NOT NULL REFERENCES users (user_id),
    note          NVARCHAR(500) NULL,
    status        NVARCHAR(10)  NOT NULL DEFAULT 'Pending',
    requested_at  DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
    decided_by    INT           NULL REFERENCES users (user_id),
    decided_at    DATETIME2     NULL,
    decline_shown BIT           NOT NULL DEFAULT 0,  -- the "declined" message was shown once
    CONSTRAINT ck_password_reset_requests_status
        CHECK (status IN ('Pending', 'Approved', 'Declined'))
);
GO

-- At most one open request per person.
CREATE UNIQUE INDEX ux_password_reset_requests_pending
    ON password_reset_requests (user_id) WHERE status = 'Pending';
GO

-- Only the SHA-256 of the link's token is stored, so a database leak gives no
-- usable links. A link works once and expires.
CREATE TABLE password_reset_tokens (
    token_hash CHAR(64)  NOT NULL PRIMARY KEY,
    user_id    INT       NOT NULL REFERENCES users (user_id),
    created_by INT       NOT NULL REFERENCES users (user_id),
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    expires_at DATETIME2 NOT NULL,
    used_at    DATETIME2 NULL
);
GO

CREATE TABLE notifications (
    notification_id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    kind            NVARCHAR(20) NOT NULL,
    user_id         INT          NOT NULL REFERENCES users (user_id),
    request_id      INT          NULL REFERENCES password_reset_requests (request_id),
    created_at      DATETIME2    NOT NULL DEFAULT SYSUTCDATETIME(),
    handled_by      INT          NULL REFERENCES users (user_id),
    handled_at      DATETIME2    NULL,
    CONSTRAINT ck_notifications_kind CHECK (kind IN ('PasswordRequest', 'AccountLocked'))
);
GO

CREATE INDEX ix_notifications_open ON notifications (created_at) WHERE handled_at IS NULL;
GO
