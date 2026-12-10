-- 014_user_groups.sql
-- User and group management: deactivating users, groups, permissions given to a
-- user or to a group, and a log of every change.
-- Never edit this file after it has run; add a new numbered script instead.
-- Nothing here drops or rewrites existing data. Each step checks first, so a
-- half-finished run can be repeated safely.

-- When a user was deactivated. users.is_active already exists; nobody is deleted.
IF COL_LENGTH(N'users', N'deactivated_at') IS NULL
    ALTER TABLE users ADD deactivated_at DATETIME2 NULL;
GO

-- "groups" is a reserved word in SQL Server, so the table is user_groups.
IF OBJECT_ID(N'user_groups', N'U') IS NULL
    CREATE TABLE user_groups (
        group_id       INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        name           NVARCHAR(100) NOT NULL,
        description    NVARCHAR(500) NULL,
        is_active      BIT           NOT NULL DEFAULT 1,
        created_at     DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
        deactivated_at DATETIME2     NULL,
        CONSTRAINT uq_user_groups_name UNIQUE (name)
    );
GO

IF OBJECT_ID(N'group_members', N'U') IS NULL
    CREATE TABLE group_members (
        group_id INT NOT NULL REFERENCES user_groups (group_id),
        user_id  INT NOT NULL REFERENCES users (user_id),
        PRIMARY KEY (group_id, user_id)
    );
GO

-- What a group lets its members do, on top of their role.
-- "Manage users" is not here on purpose: only the User admin role has it.
IF OBJECT_ID(N'group_permissions', N'U') IS NULL
    CREATE TABLE group_permissions (
        group_id   INT          NOT NULL REFERENCES user_groups (group_id),
        permission NVARCHAR(20) NOT NULL,
        PRIMARY KEY (group_id, permission),
        CONSTRAINT ck_group_permissions_permission
            CHECK (permission IN ('view', 'upload', 'edit', 'approve'))
    );
GO

-- What one person may do, on top of their role.
IF OBJECT_ID(N'user_permissions', N'U') IS NULL
    CREATE TABLE user_permissions (
        user_id    INT           NOT NULL REFERENCES users (user_id),
        permission NVARCHAR(20)  NOT NULL,
        granted_by NVARCHAR(255) NULL,
        granted_at DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
        PRIMARY KEY (user_id, permission),
        CONSTRAINT ck_user_permissions_permission
            CHECK (permission IN ('view', 'upload', 'edit', 'approve'))
    );
GO

-- Who changed what, and when. Rows are only ever added.
IF OBJECT_ID(N'audit_log', N'U') IS NULL
    CREATE TABLE audit_log (
        audit_id     INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        acted_at     DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
        acted_by     NVARCHAR(255) NOT NULL,
        action       NVARCHAR(50)  NOT NULL,
        target_type  NVARCHAR(20)  NOT NULL,
        target_id    INT           NULL,
        target_label NVARCHAR(255) NULL,
        detail       NVARCHAR(500) NULL
    );
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = N'ix_audit_log_acted_at' AND object_id = OBJECT_ID(N'audit_log')
)
    CREATE INDEX ix_audit_log_acted_at ON audit_log (acted_at DESC);
GO
