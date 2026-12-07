import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from projectmind.diagnostics import create_debug_bundle, sqlite_backup


class DiagnosticsTests(unittest.TestCase):
    def test_sqlite_backup_is_consistent_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, backup = root / "source.sqlite3", root / "backup.sqlite3"
            with closing(sqlite3.connect(source)) as db:
                db.execute("CREATE TABLE values_table(value TEXT)")
                db.execute("INSERT INTO values_table VALUES('preserved')")
                db.commit()
            sqlite_backup(source, backup)
            with closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute("SELECT value FROM values_table").fetchone()[0], "preserved")
            with self.assertRaises(FileExistsError):
                sqlite_backup(source, backup)

    def test_debug_bundle_scrubs_credentials_and_excludes_source_and_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / ".projectmind"
            state.mkdir()
            (state / "contract.toml").write_text('why = "test"\napi_key = "sensitive-key-value"\n', encoding="utf-8")
            (state / "projectmind.sqlite3").write_bytes(b"database")
            (root / "secret.py").write_text("source code must stay out\n", encoding="utf-8")
            output = root / "bundle.zip"
            result = create_debug_bundle(root, output)
            self.assertFalse(result["source_included"])
            with zipfile.ZipFile(output) as bundle:
                names = bundle.namelist()
                payload = bundle.read(".projectmind/contract.toml").decode()
            self.assertNotIn("secret.py", names)
            self.assertFalse(any(name.endswith("sqlite3") for name in names))
            self.assertNotIn("sensitive-key-value", payload)
            self.assertIn("[REDACTED]", payload)


if __name__ == "__main__":
    unittest.main()
