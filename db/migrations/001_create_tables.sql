-- 001_create_tables.sql
-- Initial schema. Never edit this file after it has run; add a new numbered script instead.

CREATE TABLE departments (
    department_id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    name          NVARCHAR(100)     NOT NULL UNIQUE
);

CREATE TABLE users (
    user_id       INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    email         NVARCHAR(255)     NOT NULL UNIQUE,
    display_name  NVARCHAR(100)     NOT NULL,
    role          NVARCHAR(30)      NOT NULL,
    department_id INT               NULL REFERENCES departments (department_id),
    is_active     BIT               NOT NULL DEFAULT 1,
    created_at    DATETIME2         NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT ck_users_role CHECK (role IN ('Employee', 'Department Head', 'Legal', 'Finance', 'Admin'))
);

CREATE TABLE contracts (
    contract_id   INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    title         NVARCHAR(200)     NOT NULL,
    department_id INT               NOT NULL REFERENCES departments (department_id),
    created_by    INT               NOT NULL REFERENCES users (user_id),
    status        NVARCHAR(30)      NOT NULL DEFAULT 'Draft',
    created_at    DATETIME2         NOT NULL DEFAULT SYSUTCDATETIME()
);
