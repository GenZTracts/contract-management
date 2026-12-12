-- 041_contract_decision.sql
-- Records who approved or rejected a contract, when, and (for a rejection) why.
-- Never edit this file after it has run; add a new numbered script instead.
--
-- contracts.status becomes 'Approved' or 'Rejected' when a Manager, VP or Contract
-- admin decides a Draft. rejection_reason is kept only while the contract is Rejected;
-- an edit sends the contract back to Draft and clears it.

IF COL_LENGTH(N'contracts', N'rejection_reason') IS NULL
    ALTER TABLE contracts ADD rejection_reason NVARCHAR(500) NULL;
GO

IF COL_LENGTH(N'contracts', N'decided_by') IS NULL
    ALTER TABLE contracts ADD decided_by INT NULL REFERENCES users (user_id);
GO

IF COL_LENGTH(N'contracts', N'decided_at') IS NULL
    ALTER TABLE contracts ADD decided_at DATETIME2 NULL;
GO
