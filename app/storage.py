import sqlite3
from .config import settings

def connect(path=None):
    path = path if path is not None else settings()['data_dir']
    path.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path / 'rag.db', timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db

def init():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT UNIQUE NOT NULL, status TEXT NOT NULL, error TEXT, pages INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER NOT NULL, text TEXT NOT NULL, embedding TEXT NOT NULL, embedding_model TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS pages(document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY(document_id,page));
        CREATE TABLE IF NOT EXISTS pdf_files(document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE, data BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS page_features(document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(document_id,page));
        CREATE INDEX IF NOT EXISTS chunks_document_page ON chunks(document_id,page);
        CREATE TABLE IF NOT EXISTS quizzes(id TEXT PRIMARY KEY, questions TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes(id), answers TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        ''')
