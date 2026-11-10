-- 002_add_contract_fields.sql
-- Adds the extracted contract fields to contracts. Never edit this file after it
-- has run; add a new numbered script instead. 001 is untouched and the existing
-- status column is kept as it is.
--
-- NOT NULL is used only where every row in sample_contracts/answer_key.csv has a
-- value. notice_period_days is blank for contracts that do not auto-renew, so it
-- stays NULL.
--
-- WARNING: the NOT NULL columns have no default, so SQL Server rejects this script
-- if contracts already contains rows. It assumes the table is empty. Check
-- SELECT COUNT(*) FROM contracts before running it on any database.

ALTER TABLE contracts ADD
    counterparty       NVARCHAR(200)  NOT NULL,
    contract_type      NVARCHAR(50)   NOT NULL,
    services           NVARCHAR(500)  NOT NULL,
    start_date         DATE           NOT NULL,
    end_date           DATE           NOT NULL,
    auto_renew         BIT            NOT NULL,
    notice_period_days INT            NULL,
    value              DECIMAL(12, 2) NOT NULL,
    pdf_filename       NVARCHAR(255)  NOT NULL;

GO

ALTER TABLE contracts ADD
    CONSTRAINT ck_contracts_dates  CHECK (end_date >= start_date),
    CONSTRAINT ck_contracts_notice CHECK (notice_period_days IS NULL OR notice_period_days >= 0),
    CONSTRAINT ck_contracts_value  CHECK (value >= 0);
