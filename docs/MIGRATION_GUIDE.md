# Migration Guide — KhDiamond Premium vNext

**Phase:** Phase 4 — Core Engine, Domain Models and Database  
**Policy:** Additive, transactional, checksum-verified migrations. Existing user databases (`history.db`), `queue.json`, `config.ini`, and `accounts.txt` are **never** deleted or destructively overwritten.

---

## 1. Running Schema Migrations

### Via CLI
```bash
python main.py db status
python main.py db migrate
```

### Via Python (`CoreEngine` / `storage.migrations`)
```python
from pathlib import Path
from khdiamon.storage import Database, run_migrations

with Database("data/khdiamond.db") as db:
    applied = run_migrations(db, backup_dir=Path("data/backups"))
```

### Safety Guarantees
1. **Pre-migration snapshot**: When `backup_dir` is provided and an existing non-empty database has pending migrations, `run_migrations()` creates a consistent online SQLite backup (`db_pre_migration_<version>_<utc>.db`) via `sqlite3.Connection.backup()` + atomic `os.replace()` before altering anything.
2. **Atomic per-migration transaction**: Every migration executes inside `BEGIN IMMEDIATE` ... `COMMIT`. Any SQL failure triggers an automatic `ROLLBACK`, leaving the previous schema version intact.
3. **Checksum verification**: Every applied migration stores a SHA-256 digest of its SQL statements in `schema_migrations`. Re-running after a file tamper/mismatch raises `DatabaseError`.
4. **Secret-column audit**: After migrations complete, `verify_no_secret_columns(db)` verifies that no table contains disallowed secret column names (`password`, `cookie`, `token`, `secret`, etc.).

---

## 2. Migrating Legacy v0.2.0 Data Safely

### 2.1 Existing `history.db` (`downloads` table)
- Running vNext migrations against a copy of an existing `history.db` is **additive**: the legacy `downloads` table and all its rows remain untouched.
- Use `inspect_legacy_downloads_count(path)` (read-only SQLite URI mode) to verify row counts before and after.

### 2.2 Existing `queue.json`
```bash
python main.py db import-legacy-queue --file queue.json
```
- Reads `queue.json` read-only without deleting or modifying it.
- Canonicalizes movie URLs via `canonical_movie_url()` (rejecting off-site/malformed URLs).
- Maps interrupted `running` items safely to `queued`, scrubs error strings via `safe_error_text()`, and is idempotent if run multiple times.

### 2.3 Creating Manual Online Backups & Rollback
```bash
python main.py db backup --output data/backups/manual_backup.db
```
To roll back after a failed upgrade:
1. Stop any running CLI/API process.
2. Preserve the current `khdiamond.db` (plus `-wal`/`-shm`) to a quarantine copy.
3. Copy the verified pre-migration snapshot `db_pre_migration_<version>_<utc>.db` back to `khdiamond.db`.
4. Run `python main.py db status` to confirm `Integrity: OK` and expected applied versions.
