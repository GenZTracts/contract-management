-- 003_add_login.sql
-- Adds password storage and server-side login sessions.
-- Never edit this file after it has run; add a new numbered script instead.

-- A shared database may already have this column from another branch.
IF COL_LENGTH(N'users', N'password_hash') IS NULL
    ALTER TABLE users ADD password_hash NVARCHAR(255) NULL;
GO

-- token_hash is the SHA-256 of the random token kept in the browser cookie, so a
-- database leak does not hand out usable sessions.
CREATE TABLE sessions (
    token_hash CHAR(64)   NOT NULL PRIMARY KEY,
    user_id    INT        NOT NULL REFERENCES users (user_id),
    created_at DATETIME2  NOT NULL DEFAULT SYSUTCDATETIME(),
    expires_at DATETIME2  NOT NULL
);
CREATE INDEX ix_sessions_user_id ON sessions (user_id);
