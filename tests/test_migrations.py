from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def test_migration_003_renames_column_with_sp_rename():
    path = MIGRATIONS / "003_rename_pdf_filename.sql"

    assert path.is_file()
    sql = path.read_text(encoding="utf-8")
    assert "sp_rename" in sql
    assert "pdf_filename" in sql
    assert "pdf_path" in sql
