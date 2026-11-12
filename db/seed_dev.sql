-- seed_dev.sql
-- DEVELOPMENT ONLY. Synthetic data only. Not a migration; the runner applies it
-- only with --seed-dev and only when APP_ENV=development.
-- Safe to run more than once.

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

IF NOT EXISTS (SELECT 1 FROM users WHERE email = N'seed.admin@example.test')
    INSERT INTO users (email, display_name, role)
    VALUES (N'seed.admin@example.test', N'Synthetic Admin', N'Admin');
