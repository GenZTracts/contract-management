-- 003_rename_pdf_filename.sql
-- Renames contracts.pdf_filename to pdf_path. The value is now a path relative to
-- the PDF_BASE_DIR folder, using forward slashes (for example 2025/acme/c01.pdf).
-- Existing bare file names are already valid relative paths. The column stays
-- NVARCHAR(255). Never edit this file after it has run.
--
-- sp_rename prints "Caution: Changing any part of an object name could break scripts
-- and stored procedures." That is expected and harmless here.

EXEC sp_rename N'contracts.pdf_filename', N'pdf_path', N'COLUMN';
