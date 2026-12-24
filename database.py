import re
import sqlite3

from sqlalchemy import column, select, table
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateIndex, CreateTable

ADDED_COLUMNS = {
    "user": {
        "is_trusted": "BOOLEAN NOT NULL DEFAULT 0",
        "is_mod": "BOOLEAN NOT NULL DEFAULT 0",
        "is_banned": "BOOLEAN NOT NULL DEFAULT 0",
    },
    "torrent": {
        "status": "VARCHAR(20) NOT NULL DEFAULT 'normal'",
        "seeders": "INTEGER NOT NULL DEFAULT 0",
        "leechers": "INTEGER NOT NULL DEFAULT 0",
        "uploader": "VARCHAR(32) NOT NULL DEFAULT 'Anonymous'",
        "last_scraped": "DATETIME",
    },
}

FTS = table("item_fts", column("rowid"), column("item_fts"))
TERM_RE = re.compile(r'(-?)(?:"([^"]*)"|(\S+))')
UNSEGMENTED_RE = re.compile(
    "[\u0e00-\u0eff\u1100-\u11ff\u3040-\u30ff\u3400-\u9fff"
    "\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f]")


def set_sqlite_pragmas(dbapi_connection, _record):
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA cache_size=-32000")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()



def _columns(connection, name):
    return {row[1]: row for row in connection.execute(f'PRAGMA table_info("{name}")')}


def _add_columns(connection):
    for name, columns in ADDED_COLUMNS.items():
        existing = _columns(connection, name)
        for field, definition in columns.items():
            if field in existing:
                continue
            connection.execute(f'ALTER TABLE "{name}" ADD COLUMN {field} {definition}')
            if field == "uploader":
                connection.execute(
                    'UPDATE torrent SET uploader = COALESCE((SELECT username FROM "user" '
                    "WHERE id = torrent.user_id), 'Anonymous')")


def _rebuild_items(connection, item_table, dialect):
    sequence = connection.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'torrent'").fetchone()
    ddl = str(CreateTable(item_table).compile(dialect=dialect))
    connection.execute(ddl.replace("CREATE TABLE torrent", "CREATE TABLE torrent_new", 1))
    names = ", ".join(field.name for field in item_table.columns)
    connection.execute(f"INSERT INTO torrent_new ({names}) SELECT {names} FROM torrent")
    connection.execute("DROP TABLE torrent")
    connection.execute("ALTER TABLE torrent_new RENAME TO torrent")
    
    if sequence:
        connection.execute("DELETE FROM sqlite_sequence WHERE name = 'torrent'")
        connection.execute(
            "INSERT INTO sqlite_sequence (name, seq) VALUES ('torrent', ?)", sequence)


def _setup_search(connection):
    existing = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE name LIKE 'item_fts%'")}
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS item_fts USING fts5("
            "title, content='torrent', content_rowid='id', "
            "tokenize='unicode61 remove_diacritics 2')")
    except sqlite3.OperationalError:
        return False 

    if {"item_fts", "item_fts_ai", "item_fts_ad", "item_fts_au"} <= existing:
        return True

    add = "INSERT INTO item_fts(rowid, title) VALUES (new.id, new.title);"
    remove = ("INSERT INTO item_fts(item_fts, rowid, title) "
              "VALUES ('delete', old.id, old.title);")
    for name, when, body in (
            ("item_fts_ai", "AFTER INSERT", add),
            ("item_fts_ad", "AFTER DELETE", remove),
            ("item_fts_au", "AFTER UPDATE OF title", remove + add)):
        connection.execute(
            f"CREATE TRIGGER IF NOT EXISTS {name} {when} ON torrent BEGIN {body} END")
    connection.execute("INSERT INTO item_fts(item_fts) VALUES ('rebuild')")
    return True


def upgrade_database(path, item_table, dialect):
    """Bring an older SQLite database up to date and report whether FTS5 is available."""
    if dialect.name != "sqlite":
        return False

    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        _add_columns(connection)
        if _columns(connection, "torrent")["user_id"][3]:
            _rebuild_items(connection, item_table, dialect)
        for index in item_table.indexes:
            ddl = CreateIndex(index, if_not_exists=True).compile(dialect=dialect)
            connection.execute(str(ddl))
        fts_enabled = _setup_search(connection)
        connection.execute("COMMIT")
        return fts_enabled
    finally:
        connection.close()



def parse_terms(search):
    include, exclude = [], []
    for minus, phrase, word in TERM_RE.findall(search.replace("\x00", "")):
        value = (phrase or word).strip()
        if any(char.isalnum() for char in value):
            (exclude if minus else include).append((value, bool(phrase)))
    return include[:12], exclude[:12]


def _quote(value):
    return '"' + value.replace('"', '""') + '"'


def _matching_ids(session, expression):
    statement = select(FTS.c.rowid).where(FTS.c.item_fts.op("MATCH")(expression))
    session.execute(statement.limit(1))  
    return statement


def _contains(field, value):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return field.ilike(f"%{escaped}%", escape="\\")


def apply_search(query, model, search, session, fts_enabled):
    include, exclude = parse_terms(search)

    if fts_enabled and (include or exclude) and not UNSEGMENTED_RE.search(search):
        try:
            clauses = []
            if include:
                expression = " AND ".join(
                    _quote(value) + ("" if phrase else "*") for value, phrase in include)
                clauses.append(model.id.in_(_matching_ids(session, expression)))
            if exclude:
                expression = " OR ".join(_quote(value) for value, _ in exclude)
                clauses.append(model.id.not_in(_matching_ids(session, expression)))
            return query.filter(*clauses)
        except OperationalError:
            session.rollback()

    if not include and not exclude:
        include = [(search, True)]
    return query.filter(
        *[_contains(model.title, value) for value, _ in include],
        *[~_contains(model.title, value) for value, _ in exclude])