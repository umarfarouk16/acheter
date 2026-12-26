"""
db.py — SQLite on your computer, MySQL when MYSQL_HOST is set (as on AWS).
The same file is used by payments, orders, warehouse and notify.

Write SQL for MySQL, with %s for values. The few differences are translated
for SQLite here, the same way the store does it.
"""

import contextlib, os, sqlite3

import pymysql

USE_MYSQL   = bool(os.getenv("MYSQL_HOST"))
SQLITE_PATH = None  # set by init()

# Raised when a value breaks a rule of the table, such as a duplicate key
IntegrityError = (sqlite3.IntegrityError, pymysql.err.IntegrityError)
BAD_DATA       = IntegrityError + (pymysql.err.DataError, OverflowError)


def _connect():
    if USE_MYSQL:
        return pymysql.connect(
            host=os.environ["MYSQL_HOST"], port=int(os.getenv("MYSQL_PORT") or 3306),
            user=os.environ["MYSQL_USER"], password=os.environ["MYSQL_PASSWORD"], db=os.environ["MYSQL_DB"],
            ssl_ca=os.getenv("MYSQL_SSL_CA") or None,  # set on AWS: encrypt and verify the server
            ssl_verify_identity=bool(os.getenv("MYSQL_SSL_CA")),  # without this, PyMySQL accepts any server
            charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, connect_timeout=5)
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = lambda cur, row: {c[0]: v for c, v in zip(cur.description, row)}
    return conn


def _run(conn, sql, params):
    if USE_MYSQL:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur
    return conn.execute(sql.replace("%s", "?").replace("INSERT IGNORE", "INSERT OR IGNORE"), params)


@contextlib.contextmanager
def transaction():
    """Yields run(sql, params) -> cursor. Everything run inside is saved together or not at all."""
    conn = _connect()
    try:
        yield lambda sql, params=(): _run(conn, sql, params)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def query(sql, params=(), one=False):
    with transaction() as run:
        rows = list(run(sql, params).fetchall())
    return (rows[0] if rows else None) if one else rows


def execute(sql, params=()):
    with transaction() as run:
        run(sql, params)


def init(sqlite_name, tables):
    """Create missing tables. Safe when several copies of a service start together."""
    global SQLITE_PATH
    SQLITE_PATH = os.path.join(os.getenv("DATA_DIR") or os.path.dirname(__file__), sqlite_name)
    with transaction() as run:
        for table, columns in tables.items():
            if USE_MYSQL:
                # The _bin collation compares text exactly, as SQLite does
                run(f"CREATE TABLE IF NOT EXISTS {table} ({columns.replace('AUTOINCREMENT', 'AUTO_INCREMENT')}) "
                    "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin")
            else:
                run(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
