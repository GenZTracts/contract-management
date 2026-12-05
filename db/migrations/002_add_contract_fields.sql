
ALTER TABLE contracts ADD
    counterparty NVARCHAR(200) NOT NULL,
    contract_type NVARCHAR(50) NOT NULL,
    services NVARCHAR(500) NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    auto_renew BIT NOT NULL,
    notice_period_days INT NULL,
    value DECIMAL(12,2) NOT NULL,
    pdf_path NVARCHAR(255) NOT NULL;
GO

ALTER TABLE contracts ADD CONSTRAINT ck_contracts_dates CHECK (end_date >= start_date);
ALTER TABLE contracts ADD CONSTRAINT ck_contracts_notice CHECK (notice_period_days IS NULL OR notice_period_days >= 0);
ALTER TABLE contracts ADD CONSTRAINT ck_contracts_value CHECK (value >= 0);
CREATE UNIQUE INDEX ux_contracts_pdf_path ON contracts (pdf_path);
