# Migrating from SQLite to PostgreSQL

NyaaClone runs on **SQLite (WAL + FTS5)** by default for zero-configuration deployment and low memory overhead. Because the application uses **SQLAlchemy**, you can migrate to **PostgreSQL** later without changing the core data models or replacing the sharded `uploads/` storage directory.

## When Should You Migrate?

Stay on **SQLite** if:
- Your instance has fewer than ~300,000–500,000 torrents.
- Concurrent write operations (uploads, comments, user registrations) are under ~30–50 writes/second.

Migrate to **PostgreSQL** if:
- You experience frequent `database is locked` errors under heavy concurrent write traffic.
- You scale beyond ~500,000 indexed torrents or split the web application across multiple servers.

---

## Step 1: Install PostgreSQL & Psycopg 3 Driver

On your Linux server (Ubuntu/Debian), install PostgreSQL, `pgloader` (for automated data migration), and the **Psycopg 3** adapter with prebuilt binaries and connection pooling:

```bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib pgloader

# Activate your virtual environment and install Psycopg 3
source /var/www/nyaaclone/venv/bin/activate
pip install "psycopg[binary,pool]"
```

Add `psycopg[binary,pool]` to `requirements.txt` to keep dependencies tracked.

---

## Step 2: Create the PostgreSQL Database & User

Log into the PostgreSQL shell and create a dedicated database and role:

```bash
sudo -u postgres psql
```

```sql
CREATE USER nyaauser WITH PASSWORD 'replace_with_strong_password';
CREATE DATABASE nyaaclone OWNER nyaauser ENCODING 'UTF8';
GRANT ALL PRIVILEGES ON DATABASE nyaaclone TO nyaauser;
\q
```

---

## Step 3: Code Adjustments (`database.py` / `app.py`)

Before importing data, update the database connection and SQLite-specific logic in `database.py`:

### 1. Conditional SQLite `PRAGMA` Settings
Ensure `PRAGMA` statements only execute when the engine connects to SQLite:

```python
@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    if "sqlite" not in app.config["SQLALCHEMY_DATABASE_URI"]:
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA cache_size=-32000")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.close()
```

### 2. Switch Search from SQLite `FTS5` to PostgreSQL Full-Text Search
SQLite `FTS5` virtual tables and triggers are SQLite-specific. When switching to PostgreSQL:
- Skip creating the `item_fts` virtual table and SQLite triggers during startup in `database.py`.
- Create a `GIN` index on the `item` table in PostgreSQL:
  ```sql
  CREATE INDEX idx_item_title_fts ON item USING GIN (to_tsvector('simple', titlu));
  ```
- Update the search query filter to use PostgreSQL's `websearch_to_tsquery` (which natively supports `"exact phrases"`, `OR`, and `-exclusions`):
  ```python
  stmt = stmt.filter(
      db.func.to_tsvector("simple", Item.titlu).op("@@")(
          db.func.websearch_to_tsquery("simple", query)
      )
  )
  ```

### 3. Update `DATABASE_URL`
Set the Psycopg 3 SQLAlchemy connection URI via environment variable (in `/etc/systemd/system/nyaaclone.service`):

```ini
Environment="DATABASE_URL=postgresql+psycopg://nyaauser:replace_with_strong_password@127.0.0.1:5432/nyaaclone"
```

And read it in your configuration:
```python
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL",
    f"sqlite:///{BASE_DIR / 'nyaaclone.db'}"
)
```

---

## Step 4: Migrate Existing Data with `pgloader`

1. **Stop the web service and scraper** so no writes occur during migration:
   ```bash
   sudo systemctl stop nyaaclone
   ```

2. **Create a clean SQLite snapshot** (merges any pending `-wal` data):
   ```bash
   sqlite3 /var/www/nyaaclone/nyaaclone.db ".backup '/tmp/nyaaclone_clean.db'"
   ```

3. **Initialize the schema in PostgreSQL** by running `db.create_all()` once against the new `DATABASE_URL`.

4. **Transfer all rows** (excluding the SQLite-only `item_fts` shadow tables) using `pgloader`:
   ```bash
   pgloader --with "data only" \
     --excluding table names matching ~/^item_fts/ \
     sqlite:///tmp/nyaaclone_clean.db \
     postgresql://nyaauser:replace_with_strong_password@127.0.0.1:5432/nyaaclone
   ```

5. **Reset PostgreSQL primary key sequences** so new uploads and users don't hit ID conflicts:
   ```bash
   sudo -u postgres psql -d nyaaclone -c "
   SELECT setval(pg_get_serial_sequence('\"user\"', 'id'), COALESCE(MAX(id), 1)) FROM \"user\";
   SELECT setval(pg_get_serial_sequence('item', 'id'), COALESCE(MAX(id), 1)) FROM item;
   SELECT setval(pg_get_serial_sequence('comment', 'id'), COALESCE(MAX(id), 1)) FROM comment;
   SELECT setval(pg_get_serial_sequence('report', 'id'), COALESCE(MAX(id), 1)) FROM report;
   "
   ```

6. **Clean up temporary files and restart the service:**
   ```bash
   rm -f /tmp/nyaaclone_clean.db
   sudo systemctl start nyaaclone
   ```

*(Note: The `uploads/` directory requires no changes—all existing sharded `.torrent` files will continue to resolve by `info_hash`.)*
