"""SQLite storage. Only ciphertext is written: files and their details."""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

KEEP_SECONDS = 24 * 60 * 60        # uploads are deleted after a day
PER_VISITOR = 20                   # files one visitor can keep
TOTAL_BYTES = 200 * 1024 * 1024    # oldest files are removed beyond this


class Store:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "medcrypt.db"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
                    size INTEGER NOT NULL, meta BLOB NOT NULL, data BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS records_owner ON records (owner, created);
                CREATE TABLE IF NOT EXISTS benchmarks (
                    owner TEXT PRIMARY KEY, created REAL NOT NULL, result BLOB NOT NULL);
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:                       # commits, or rolls back on error
                yield db
        finally:
            db.close()

    def purge(self):
        cutoff = time.time() - KEEP_SECONDS
        with self._db() as db:
            db.execute("DELETE FROM records WHERE created < ?", (cutoff,))
            db.execute("DELETE FROM benchmarks WHERE created < ?", (cutoff,))

    def count(self, owner):
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM records WHERE owner = ?", (owner,)).fetchone()[0]

    def add(self, record_id, owner, size, meta, data):
        with self._db() as db:
            used = db.execute("SELECT COALESCE(SUM(LENGTH(data)), 0) FROM records").fetchone()[0]
            for row in db.execute("SELECT id, LENGTH(data) AS n FROM records ORDER BY created").fetchall():
                if used + len(data) <= TOTAL_BYTES:
                    break
                db.execute("DELETE FROM records WHERE id = ?", (row["id"],))
                used -= row["n"]
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?, ?, ?)",
                       (record_id, owner, time.time(), size, meta, data))

    def list(self, owner):
        with self._db() as db:
            return db.execute("SELECT id, created, size, meta FROM records WHERE owner = ? "
                              "ORDER BY created DESC", (owner,)).fetchall()

    def get(self, record_id, owner):
        with self._db() as db:
            return db.execute("SELECT * FROM records WHERE id = ? AND owner = ?",
                              (record_id, owner)).fetchone()

    def delete(self, record_id, owner):
        with self._db() as db:
            db.execute("DELETE FROM records WHERE id = ? AND owner = ?", (record_id, owner))
            # A stored benchmark names the files it measured, so drop it too.
            db.execute("DELETE FROM benchmarks WHERE owner = ?", (owner,))

    def save_benchmark(self, owner, result: bytes):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO benchmarks VALUES (?, ?, ?)", (owner, time.time(), result))

    def get_benchmark(self, owner):
        with self._db() as db:
            row = db.execute("SELECT result FROM benchmarks WHERE owner = ?", (owner,)).fetchone()
        return row["result"] if row else None
