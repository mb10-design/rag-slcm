import sqlite3
from contextlib import closing, contextmanager

from .config import settings


@contextmanager
def connect():
    path = settings()['data_dir']
    path.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path / 'rag.db', timeout=30)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        yield db

def init():
    with connect() as db:
        db.executescript('''
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT UNIQUE NOT NULL, status TEXT NOT NULL, error TEXT, pages INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER NOT NULL, text TEXT NOT NULL, embedding TEXT NOT NULL, embedding_model TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS quizzes(id TEXT PRIMARY KEY, questions TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes(id), answers TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id);
        CREATE TABLE IF NOT EXISTS curriculum(
            id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('course','subject','unit')),
            parent_id TEXT REFERENCES curriculum(id), name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK((kind = 'course') = (parent_id IS NULL))
        );
        CREATE UNIQUE INDEX IF NOT EXISTS curriculum_names
            ON curriculum(kind, coalesce(parent_id, ''), name COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS curriculum_parent ON curriculum(parent_id);
        CREATE TABLE IF NOT EXISTS document_curriculum(
            document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            node_id TEXT NOT NULL REFERENCES curriculum(id)
        );
        CREATE INDEX IF NOT EXISTS document_curriculum_node ON document_curriculum(node_id);
        CREATE TABLE IF NOT EXISTS uploads(
            id TEXT PRIMARY KEY, filename TEXT NOT NULL, content BLOB,
            node_id TEXT REFERENCES curriculum(id),
            curriculum_id TEXT,
            status TEXT NOT NULL CHECK(status IN ('queued','processing','ready','error')),
            error TEXT, warning TEXT, pages INTEGER, chunks INTEGER,
            claim TEXT, lease_until INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS uploads_pending ON uploads(status, lease_until);
        CREATE TABLE IF NOT EXISTS chat_history(
            id TEXT PRIMARY KEY, request TEXT NOT NULL, result TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS papers(
            id TEXT PRIMARY KEY, result TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS llm_cache(
            key TEXT PRIMARY KEY, response TEXT NOT NULL, expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chunk_search_ids(
            id INTEGER PRIMARY KEY, chunk_id TEXT NOT NULL UNIQUE
        );
        ''')
        if not any(column['name'] == 'curriculum_id' for column in db.execute('PRAGMA table_info(uploads)')):
            db.execute('ALTER TABLE uploads ADD COLUMN curriculum_id TEXT')
            db.execute('UPDATE uploads SET curriculum_id=node_id WHERE node_id IS NOT NULL')
        needs_backfill = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='chunk_search'"
        ).fetchone() is None
        for sql in (
            """CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search USING fts5(text, content='')""",
            """CREATE TRIGGER IF NOT EXISTS chunk_search_insert AFTER INSERT ON chunks BEGIN
                   INSERT INTO chunk_search_ids(chunk_id) VALUES (new.id);
                   INSERT INTO chunk_search(rowid, text)
                       SELECT id, new.text FROM chunk_search_ids WHERE chunk_id=new.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS chunk_search_delete AFTER DELETE ON chunks BEGIN
                   INSERT INTO chunk_search(chunk_search, rowid, text)
                       SELECT 'delete', id, old.text FROM chunk_search_ids WHERE chunk_id=old.id;
                   DELETE FROM chunk_search_ids WHERE chunk_id=old.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS chunk_search_update AFTER UPDATE OF text, id ON chunks BEGIN
                   INSERT INTO chunk_search(chunk_search, rowid, text)
                       SELECT 'delete', id, old.text FROM chunk_search_ids WHERE chunk_id=old.id;
                   UPDATE chunk_search_ids SET chunk_id=new.id WHERE chunk_id=old.id;
                   INSERT INTO chunk_search(rowid, text)
                       SELECT id, new.text FROM chunk_search_ids WHERE chunk_id=new.id;
               END""",
        ):
            db.execute(sql)
        if needs_backfill:
            db.execute('INSERT OR IGNORE INTO chunk_search_ids(chunk_id) SELECT id FROM chunks')
            db.execute("""
                INSERT INTO chunk_search(rowid, text)
                SELECT i.id, c.text FROM chunk_search_ids i JOIN chunks c ON c.id=i.chunk_id
            """)
