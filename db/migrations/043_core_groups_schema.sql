-- 043_core_groups_schema.sql
-- Permissions come from groups only. A "core" group is the one role-like group every
-- person belongs to (Supervisor, Legal, ...); custom groups add to it.
-- A group may also say its members see every department (all_departments).
-- Never edit this file after it has run; add a new numbered script instead.
-- Each step checks first, so a half-finished run can be repeated safely.

IF COL_LENGTH(N'user_groups', N'is_core') IS NULL
    ALTER TABLE user_groups ADD is_core BIT NOT NULL CONSTRAINT df_user_groups_is_core DEFAULT 0;
GO

IF COL_LENGTH(N'user_groups', N'all_departments') IS NULL
    ALTER TABLE user_groups ADD all_departments BIT NOT NULL CONSTRAINT df_user_groups_all_departments DEFAULT 0;
GO

-- group_members.is_core is a copy of the group's flag, kept honest by the foreign key
-- below, so that the unique index can say "one core group per person".
IF COL_LENGTH(N'group_members', N'is_core') IS NULL
    ALTER TABLE group_members ADD is_core BIT NOT NULL CONSTRAINT df_group_members_is_core DEFAULT 0;
GO

IF NOT EXISTS (SELECT 1 FROM sys.key_constraints WHERE name = N'uq_user_groups_id_core')
    ALTER TABLE user_groups ADD CONSTRAINT uq_user_groups_id_core UNIQUE (group_id, is_core);
GO

IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'fk_group_members_core')
    ALTER TABLE group_members ADD CONSTRAINT fk_group_members_core
        FOREIGN KEY (group_id, is_core) REFERENCES user_groups (group_id, is_core);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_group_members_one_core')
    CREATE UNIQUE INDEX ux_group_members_one_core ON group_members (user_id) WHERE is_core = 1;
GO

-- New roles can now be added as core groups, so users.role is no longer a fixed list.
-- users.role stays as a label equal to the person's core group name.
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'ck_users_role')
    ALTER TABLE users DROP CONSTRAINT ck_users_role;
GO
