-- 007_create_export_log.sql
-- One row for every CSV export of the contracts list: who, when, how many contracts and
-- which filters. Never edit this file after it has run.
--
-- Rows are only ever added (the app has no update or delete for this table), so it is a
-- record of who took contract data out. user_id has no cascade on purpose: a user
-- with exports cannot be deleted (deactivate them instead).

CREATE TABLE export_log (
    export_id    INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    user_id      INT            NOT NULL REFERENCES users (user_id),
    exported_at  DATETIME2      NOT NULL DEFAULT SYSUTCDATETIME(),
    row_count    INT            NOT NULL,
    filters      NVARCHAR(500)  NOT NULL  -- the list's query string, e.g. category=active&q=lease; empty if none
);
GO
CREATE INDEX ix_export_log_exported_at ON export_log (exported_at DESC);
