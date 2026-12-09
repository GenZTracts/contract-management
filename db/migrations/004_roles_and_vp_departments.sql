-- 004_roles_and_vp_departments.sql
-- Replaces the old roles with Supervisor, Manager, Vice President and Superadmin,
-- and adds the list of departments each Vice President oversees.
-- Never edit this file after it has run; add a new numbered script instead.

-- The old rule only allowed the old role names, so it has to go before roles are moved.
ALTER TABLE users DROP CONSTRAINT ck_users_role;
GO

-- Move existing users to the closest new role. Anyone who cannot be matched exactly
-- lands on a role that sees LESS, never more:
--   Admin            -> Superadmin
--   Department Head -> Manager (keeps their department)
--   Employee         -> Supervisor (sees only contracts they loaded)
--   Legal, Finance   -> Vice President (sees nothing until departments are assigned)
UPDATE users SET role = CASE role
    WHEN 'Admin'           THEN 'Superadmin'
    WHEN 'Department Head' THEN 'Manager'
    WHEN 'Employee'        THEN 'Supervisor'
    WHEN 'Legal'           THEN 'Vice President'
    WHEN 'Finance'         THEN 'Vice President'
    ELSE 'Supervisor'
END;
GO

ALTER TABLE users ADD CONSTRAINT ck_users_role
    CHECK (role IN ('Supervisor', 'Manager', 'Vice President', 'Superadmin'));
GO

-- The departments a Vice President is listed under. Other roles do not use this table.
CREATE TABLE user_departments (
    user_id       INT NOT NULL REFERENCES users (user_id),
    department_id INT NOT NULL REFERENCES departments (department_id),
    CONSTRAINT pk_user_departments PRIMARY KEY (user_id, department_id)
);
GO

-- The dashboard filters contracts by the person who loaded them and by department.
CREATE INDEX ix_contracts_created_by ON contracts (created_by);
CREATE INDEX ix_contracts_department_id ON contracts (department_id);
