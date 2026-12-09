-- seed_dev.sql
-- DEVELOPMENT ONLY. Synthetic data only. Not a migration; the runner applies it
-- only with --seed-dev and only when APP_ENV=development.
-- Safe to run more than once.
-- Dev login users are created by `python -m scripts.create_dev_users`, not here,
-- because their password comes from DEV_USER_PASSWORD and must be hashed.

IF NOT EXISTS (SELECT 1 FROM departments WHERE name = N'Synthetic Cardiology')
    INSERT INTO departments (name) VALUES (N'Synthetic Cardiology');

IF NOT EXISTS (SELECT 1 FROM departments WHERE name = N'Synthetic Radiology')
    INSERT INTO departments (name) VALUES (N'Synthetic Radiology');

IF NOT EXISTS (SELECT 1 FROM departments WHERE name = N'Synthetic Emergency')
    INSERT INTO departments (name) VALUES (N'Synthetic Emergency');

IF NOT EXISTS (SELECT 1 FROM departments WHERE name = N'Synthetic Laboratory')
    INSERT INTO departments (name) VALUES (N'Synthetic Laboratory');

IF NOT EXISTS (SELECT 1 FROM departments WHERE name = N'Synthetic Pharmacy')
    INSERT INTO departments (name) VALUES (N'Synthetic Pharmacy');
