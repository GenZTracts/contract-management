-- 006_add_contract_file_hash.sql
-- Stops the same PDF from becoming two contracts. Never edit this file after it has
-- run; add a new numbered script instead.
--
-- file_sha256 is the SHA-256 of the contract's PDF (64 hex characters), copied from the
-- upload when a reviewer approves it. The UNIQUE constraint means the database itself
-- refuses a second contract with the same file, whatever the application does.
--
-- WARNING: the column is NOT NULL with no default, so SQL Server rejects this script if
-- contracts already contains rows. It assumes the table is empty (as migration 002 did).
-- Check SELECT COUNT(*) FROM contracts before running it on any database.

ALTER TABLE contracts ADD file_sha256 CHAR(64) NOT NULL;

GO

ALTER TABLE contracts ADD CONSTRAINT uq_contracts_file_sha256 UNIQUE (file_sha256);
