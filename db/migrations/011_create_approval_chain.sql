-- 011_create_approval_chain.sql
-- Step-by-step approval of account requests, the reviewer roles, and VPs with
-- more than one department.
-- Never edit this file after it has run; add a new numbered script instead.

-- Keeps every role already allowed and adds Biomed, IT and Facilities.
ALTER TABLE users DROP CONSTRAINT ck_users_role;
GO

ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK (role IN (
    'Employee', 'Department Head', 'VP', 'Legal', 'Finance', 'Admin',
    'Biomed', 'IT', 'Facilities'
));
GO

-- Departments beyond users.department_id (used for VPs).
CREATE TABLE user_departments (
    user_id       INT NOT NULL REFERENCES users (user_id),
    department_id INT NOT NULL REFERENCES departments (department_id),
    PRIMARY KEY (user_id, department_id)
);

-- One decision per step per request.
CREATE TABLE request_approvals (
    request_id INT           NOT NULL REFERENCES access_requests (request_id),
    step       NVARCHAR(20)  NOT NULL,
    decision   NVARCHAR(10)  NOT NULL,
    decided_by NVARCHAR(255) NOT NULL,
    decided_at DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
    note       NVARCHAR(500) NULL,
    PRIMARY KEY (request_id, step),
    CONSTRAINT ck_request_approvals_step CHECK (step IN
        ('Manager', 'VP', 'Biomed', 'IT', 'Facilities', 'Finance')),
    CONSTRAINT ck_request_approvals_decision CHECK (decision IN ('Approved', 'Denied'))
);

-- When the new person was first told their account was approved.
ALTER TABLE access_requests ADD notified_at DATETIME2 NULL;
