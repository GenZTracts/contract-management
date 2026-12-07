-- 008_contract_edit_history.sql
-- Lets an Admin correct an approved contract and keeps a record of every correction.
-- Never edit this file after it has run.
--
-- contracts.version starts at 1 and goes up by one with each edit; an edit form carries
-- the version it was opened on, so two people editing at once cannot overwrite each
-- other. Existing rows get version 1 and the time of this migration as updated_at.
-- contract_changes is append-only: one row per field changed.

ALTER TABLE contracts ADD
    version     INT        NOT NULL CONSTRAINT df_contracts_version DEFAULT 1,
    updated_at  DATETIME2  NOT NULL CONSTRAINT df_contracts_updated_at DEFAULT SYSUTCDATETIME();
GO

CREATE TABLE contract_changes (
    change_id    INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    contract_id  INT            NOT NULL REFERENCES contracts (contract_id),
    changed_by   INT            NOT NULL REFERENCES users (user_id),
    changed_at   DATETIME2      NOT NULL DEFAULT SYSUTCDATETIME(),
    field        NVARCHAR(30)   NOT NULL,   -- a contracts column name
    old_value    NVARCHAR(500)  NULL,       -- the value as text; NULL when it was empty
    new_value    NVARCHAR(500)  NULL
);
GO
CREATE INDEX ix_contract_changes_contract ON contract_changes (contract_id, changed_at DESC);
