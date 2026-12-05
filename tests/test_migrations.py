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
