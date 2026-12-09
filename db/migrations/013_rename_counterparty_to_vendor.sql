-- 013_rename_counterparty_to_vendor.sql
-- "Counterparty" is not a word the hospital staff use. The column is called vendor.
-- Never edit this file after it has run; add a new numbered script instead.

EXEC sp_rename 'contracts.counterparty', 'vendor', 'COLUMN';
GO
