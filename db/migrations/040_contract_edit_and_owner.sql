-- 040_contract_edit_and_owner.sql
-- Lets a contract be corrected and given an owner, and keeps a record of every change.
-- Never edit this file after it has run; add a new numbered script instead.
--
-- version starts at 1 and goes up by one with each edit. An edit form carries the
-- version it was opened on, so an old form cannot overwrite a newer edit.
-- owner_user_id is a Supervisor of the contract's department (checked by the app).
-- contract_changes is append-only: one row for each field that changed.

IF COL_LENGTH(N'contracts', N'owner_user_id') IS NULL
    ALTER TABLE contracts ADD owner_user_id INT NULL REFERENCES users (user_id);
GO

IF COL_LENGTH(N'contracts', N'version') IS NULL
    ALTER TABLE contracts ADD version INT NOT NULL
        CONSTRAINT df_contracts_version DEFAULT 1;
GO

IF COL_LENGTH(N'contracts', N'updated_at') IS NULL
    ALTER TABLE contracts ADD updated_at DATETIME2 NOT NULL
        CONSTRAINT df_contracts_updated_at DEFAULT SYSUTCDATETIME();
GO

IF OBJECT_ID(N'contract_changes', N'U') IS NULL
BEGIN
    CREATE TABLE contract_changes (
        change_id   INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        contract_id INT            NOT NULL REFERENCES contracts (contract_id),
        changed_by  INT            NOT NULL REFERENCES users (user_id),
        changed_at  DATETIME2      NOT NULL DEFAULT SYSUTCDATETIME(),
        field       NVARCHAR(30)   NOT NULL,  -- a contracts column name, or "owner"
        old_value   NVARCHAR(500)  NULL,      -- the value as text; NULL when it was empty
        new_value   NVARCHAR(500)  NULL
    );
    CREATE INDEX ix_contract_changes_contract
        ON contract_changes (contract_id, changed_at DESC);
END
GO
