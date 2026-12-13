-- 045_direct_grants_to_groups.sql
-- Permissions given straight to a person become custom groups ("Extra: approve"), because
-- permissions now come from groups only. Only grants the person's role does not already
-- give are copied. The old user_permissions table stays, no longer read or written.
-- Never edit this file after it has run; add a new numbered script instead.

DECLARE @p TABLE (permission NVARCHAR(20));
INSERT INTO @p VALUES (N'view'), (N'upload'), (N'approve'), (N'edit');

INSERT INTO user_groups (name, description, is_core, all_departments)
SELECT N'Extra: ' + p.permission,
       N'Made from permissions once given to single people.', 0, 0
FROM @p p
WHERE EXISTS (SELECT 1 FROM user_permissions up WHERE up.permission = p.permission)
  AND NOT EXISTS (SELECT 1 FROM user_groups g WHERE g.name = N'Extra: ' + p.permission);

INSERT INTO group_permissions (group_id, permission)
SELECT g.group_id, p.permission
FROM @p p JOIN user_groups g ON g.name = N'Extra: ' + p.permission AND g.is_core = 0
WHERE NOT EXISTS (
    SELECT 1 FROM group_permissions x WHERE x.group_id = g.group_id AND x.permission = p.permission);

INSERT INTO group_members (group_id, user_id, is_core)
SELECT g.group_id, up.user_id, 0
FROM user_permissions up
JOIN user_groups g ON g.name = N'Extra: ' + up.permission AND g.is_core = 0
JOIN users u ON u.user_id = up.user_id
WHERE NOT EXISTS (SELECT 1 FROM group_members m WHERE m.group_id = g.group_id AND m.user_id = up.user_id)
  AND NOT EXISTS (
      SELECT 1 FROM group_members cm
      JOIN group_permissions cp ON cp.group_id = cm.group_id
      WHERE cm.user_id = up.user_id AND cm.is_core = 1 AND cp.permission = up.permission);
GO
