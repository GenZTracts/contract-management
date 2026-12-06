from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def test_migration_003_renames_column_with_sp_rename():
    path = MIGRATIONS / "003_rename_pdf_filename.sql"

    assert path.is_file()
    sql = path.read_text(encoding="utf-8")
    assert "sp_rename" in sql
    assert "pdf_filename" in sql
    assert "pdf_path" in sql


def test_migration_004_adds_nullable_password_hash_to_users():
    path = MIGRATIONS / "004_add_password_hash.sql"

    assert path.is_file()
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert "ALTER TABLE users ADD password_hash NVARCHAR(255) NULL" in sql


def test_migration_006_adds_a_required_unique_file_hash_to_contracts():
    path = MIGRATIONS / "006_add_contract_file_hash.sql"

    assert path.is_file()
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert "ALTER TABLE contracts ADD file_sha256 CHAR(64) NOT NULL" in sql
    assert "CONSTRAINT uq_contracts_file_sha256 UNIQUE (file_sha256)" in sql
    assert "WARNING" in sql and "empty" in sql  # says it assumes an empty table


def test_migrations_are_numbered_without_gaps():
    numbers = sorted(int(p.name[:3]) for p in MIGRATIONS.glob("*.sql"))

    assert numbers == list(range(1, len(numbers) + 1))


def test_migration_007_creates_an_append_only_export_log_of_who_exported():
    sql = (MIGRATIONS / "007_create_export_log.sql").read_text()

    assert "CREATE TABLE export_log" in sql
    for column in ("user_id", "exported_at", "row_count", "filters"):
        assert column in sql
    assert "REFERENCES users (user_id)" in sql and "ON DELETE" not in sql
