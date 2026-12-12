-- 042_contract_file_hash.sql
-- Remembers the SHA-256 of each contract's PDF so the same file cannot be added twice,
-- whatever it is named.
-- Never edit this file after it has run; add a new numbered script instead.
--
-- file_hash is 64 lowercase hex characters, or NULL when the file is not known
-- (a contract with no PDF, or a sample that scripts.load_sample_contracts has not
-- hashed yet). Uploaded files are stored as uploads/<hash>.pdf, so their hash is
-- already in pdf_path and is copied here.

IF COL_LENGTH(N'contracts', N'file_hash') IS NULL
    ALTER TABLE contracts ADD file_hash CHAR(64) NULL;
GO

UPDATE contracts
SET file_hash = SUBSTRING(pdf_path, 9, 64)
WHERE file_hash IS NULL
  AND pdf_path LIKE 'uploads/%.pdf'
  AND LEN(pdf_path) = 72;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_contracts_file_hash')
    CREATE UNIQUE INDEX ux_contracts_file_hash
        ON contracts (file_hash) WHERE file_hash IS NOT NULL;
GO
