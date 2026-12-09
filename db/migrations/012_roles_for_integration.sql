-- 012_roles_for_integration.sql
-- The role model: Supervisor, Manager, VP, Contract Admin, User Admin, Legal, Finance.
-- Never edit this file after it has run; add a new numbered script instead.

ALTER TABLE users DROP CONSTRAINT ck_users_role;
GO

UPDATE users SET role = 'Supervisor'     WHERE role = 'Employee';
UPDATE users SET role = 'Manager'        WHERE role = 'Department Head';
UPDATE users SET role = 'User Admin'     WHERE role = 'Admin';
-- Approval-step roles from migration 011 are not roles any more.
UPDATE users SET role = 'Supervisor'     WHERE role IN ('Biomed', 'IT', 'Facilities');
GO

ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK (role IN (
    'Supervisor', 'Manager', 'VP', 'Contract Admin', 'User Admin', 'Legal', 'Finance'
));
GO
