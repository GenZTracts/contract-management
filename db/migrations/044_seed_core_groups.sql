-- 044_seed_core_groups.sql
-- The seven core groups, what each allows, and everyone put in the group of their role,
-- so nobody's access changes. A custom group that already uses one of these names is
-- renamed first. Safe to repeat.
-- Never edit this file after it has run; add a new numbered script instead.

DECLARE @core TABLE (name NVARCHAR(100) PRIMARY KEY, all_departments BIT, description NVARCHAR(500));
INSERT INTO @core VALUES
    (N'Supervisor',     0, N'Loads existing contracts for their department.'),
    (N'Manager',        0, N'Department head: views, loads, approves and edits for their department.'),
    (N'VP',             0, N'Views, loads, approves and edits for several departments.'),
    (N'Contract Admin', 1, N'Handles contracts for every department.'),
    (N'Legal',          1, N'Views every contract.'),
    (N'Finance',        1, N'Views every contract.'),
    (N'User Admin',     0, N'Manages users and groups. No contract permissions.');

-- Free the names for any custom group that already has one.
UPDATE g SET name = LEFT(g.name, 85) + N' (custom)'
FROM user_groups g JOIN @core c ON c.name = g.name
WHERE g.is_core = 0;

INSERT INTO user_groups (name, description, is_core, all_departments)
SELECT c.name, c.description, 1, c.all_departments
FROM @core c
WHERE NOT EXISTS (SELECT 1 FROM user_groups g WHERE g.name = c.name);

DECLARE @perm TABLE (name NVARCHAR(100), permission NVARCHAR(20));
INSERT INTO @perm VALUES
    (N'Supervisor', N'view'), (N'Supervisor', N'upload'),
    (N'Manager', N'view'), (N'Manager', N'upload'), (N'Manager', N'approve'), (N'Manager', N'edit'),
    (N'VP', N'view'), (N'VP', N'upload'), (N'VP', N'approve'), (N'VP', N'edit'),
    (N'Contract Admin', N'view'), (N'Contract Admin', N'upload'),
    (N'Contract Admin', N'approve'), (N'Contract Admin', N'edit'),
    (N'Legal', N'view'), (N'Finance', N'view');

INSERT INTO group_permissions (group_id, permission)
SELECT g.group_id, p.permission
FROM @perm p JOIN user_groups g ON g.name = p.name AND g.is_core = 1
WHERE NOT EXISTS (
    SELECT 1 FROM group_permissions x WHERE x.group_id = g.group_id AND x.permission = p.permission);

-- Everyone goes into the core group named like their role.
INSERT INTO group_members (group_id, user_id, is_core)
SELECT g.group_id, u.user_id, 1
FROM users u JOIN user_groups g ON g.name = u.role AND g.is_core = 1
WHERE NOT EXISTS (SELECT 1 FROM group_members m WHERE m.user_id = u.user_id AND m.is_core = 1);
GO
