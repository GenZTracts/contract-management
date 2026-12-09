-- 009_login_security_and_vp.sql
-- Login safety columns, lowercase emails, and the VP role.
-- Never edit this file after it has run; add a new numbered script instead.
-- Numbered 009 because 004 to 008 are already used on the reference branch.
-- Confirm the number with the mentor before merging.

-- Add VP to the allowed roles. The existing roles stay as they are.
ALTER TABLE users DROP CONSTRAINT ck_users_role;
GO

ALTER TABLE users ADD CONSTRAINT ck_users_role
    CHECK (role IN ('Employee', 'Department Head', 'VP', 'Legal', 'Finance', 'Admin'));
GO

-- Emails are the login name and are not case sensitive, so they are stored
-- trimmed and in lowercase. The BIN2 collation makes the check compare exact
-- characters, so 'ASmith@...' fails it even on a case-insensitive database.
UPDATE users SET email = LOWER(LTRIM(RTRIM(email)));

ALTER TABLE users ADD CONSTRAINT ck_users_email_lowercase
    CHECK (email COLLATE Latin1_General_100_BIN2 = LOWER(email));
GO

-- Lockout after repeated wrong passwords, and the time of the last good login.
ALTER TABLE users ADD
    failed_login_count INT       NOT NULL CONSTRAINT df_users_failed_login_count DEFAULT 0,
    locked_until       DATETIME2 NULL,
    last_login_at      DATETIME2 NULL;
GO

-- Each department has at most one VP. One VP may control several departments.
ALTER TABLE departments ADD
    vp_user_id INT NULL CONSTRAINT fk_departments_vp_user REFERENCES users (user_id);
