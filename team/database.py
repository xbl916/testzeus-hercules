"""Database selection and one-time import into a dedicated PostgreSQL database."""

import os
import secrets
import sqlite3

URL = os.getenv("TEAM_DATABASE_URL", "")
if URL and not URL.startswith(("postgresql://", "postgres://")):
    raise ValueError("TEAM_DATABASE_URL must be a PostgreSQL URL or empty")

CORE = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE,password TEXT,admin INTEGER,enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,name TEXT UNIQUE,engine TEXT,profile TEXT);
CREATE TABLE IF NOT EXISTS grants(pid INTEGER,uid INTEGER,role TEXT,PRIMARY KEY(pid,uid));
CREATE TABLE IF NOT EXISTS audit(at TEXT DEFAULT CURRENT_TIMESTAMP,uid INTEGER,pid INTEGER,event TEXT);
"""


def schema(pid):
    return f"hercules_project_{int(pid)}" if pid else "hercules_core"


class Postgres:
    """Only for the fixed, parameterised statements in server and RunStore."""

    def __init__(self, pid=0):
        import psycopg
        from psycopg.rows import dict_row

        self.conn = psycopg.connect(
            URL, autocommit=True, row_factory=dict_row, connect_timeout=5
        )
        self.select(pid)

    def select(self, pid):
        self.pid = pid
        self.conn.execute(f"SET search_path TO {schema(pid)}")

    def initialize(self, pid, ddl):
        self.conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema(pid)}")
        self.select(pid)
        ddl = ddl.replace("id INTEGER PRIMARY KEY", "id SERIAL PRIMARY KEY")
        ddl = ddl.replace(
            "runs (\n    id TEXT", "runs (\n    rowid BIGSERIAL UNIQUE, id TEXT"
        )
        self.conn.execute(ddl)

    def execute(self, sql, args=()):
        import psycopg

        if self.conn.broken:
            self.__init__(self.pid)
        try:
            return self.conn.execute(sql.replace("?", "%s"), args)
        except psycopg.errors.UniqueViolation as exc:
            raise sqlite3.IntegrityError("duplicate") from exc

    def close(self):
        self.conn.close()


def copy_rows(db, path, tables):
    from contextlib import closing

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
        for table in tables:
            rows = src.execute(f"SELECT * FROM {table} ORDER BY rowid")
            columns = [c[0] for c in rows.description]
            with db.conn.cursor() as cur:
                with cur.copy(f"COPY {table} ({','.join(columns)}) FROM STDIN") as out:
                    for row in rows:
                        out.write_row(row)
            if table in ("users", "projects"):
                db.conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE(MAX(id),0)+1,false) FROM {table}"
                )


def platform(root):
    marker = root / ".postgres-id"
    old = root / "team.db"
    if not URL:
        if marker.exists():
            raise RuntimeError(
                "This data directory belongs to PostgreSQL. Restore its connection or a SQLite backup."
            )
        db = sqlite3.connect(old, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.executescript(CORE)
        return db

    db = Postgres()
    with db.conn.transaction():
        db.initialize(0, CORE)
        db.execute(
            "CREATE TABLE IF NOT EXISTS storage(singleton integer PRIMARY KEY CHECK(singleton=1), token text NOT NULL)"
        )
        rec = db.execute("SELECT token FROM storage").fetchone()
        if rec:
            if not marker.exists() or marker.read_text() != rec["token"]:
                raise RuntimeError("PostgreSQL and data directory do not match")
        else:
            if marker.exists() or db.execute("SELECT id FROM users LIMIT 1").fetchone():
                raise RuntimeError("Refusing to pair mismatched data")
            if old.exists():
                if os.getenv("TEAM_IMPORT_SQLITE") != "1":
                    raise RuntimeError(
                        "Back up SQLite first, then set TEAM_IMPORT_SQLITE=1 to import"
                    )
                from testzeus_hercules.daemon.store import _SCHEMA

                copy_rows(db, old, ("users", "projects", "grants", "audit"))
                for project in db.execute("SELECT id FROM projects").fetchall():
                    pid = project["id"]
                    path = root / str(pid) / "work/.hercules/history.db"
                    if path.exists():
                        db.initialize(pid, _SCHEMA)
                        copy_rows(db, path, ("runs", "run_events"))
                db.select(0)
            token = secrets.token_hex(24)
            db.execute("INSERT INTO storage VALUES(1,?)", (token,))
            marker.write_text(token)
    return db
