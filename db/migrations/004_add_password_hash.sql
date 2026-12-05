-- 004_add_password_hash.sql
-- Adds the password hash used by the development login. Never edit this file after it has run.
-- NULL means the user cannot sign in with a password. The column holds an argon2 hash
-- (about 100 characters), never a plain password.

ALTER TABLE users ADD password_hash NVARCHAR(255) NULL;
