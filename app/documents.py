import hashlib
import json
import uuid
from pathlib import Path

from . import extraction
from .config import settings
from .curriculum import require_node, subtree
from .embeddings import embed, identity
from .storage import connect

SUPPORTED_EXTENSIONS = {'.pdf', '.pptx', '.docx'}


def validate_upload(filename, content):
    filename = Path((filename or '').replace('\\', '/')).name
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError('Only PDF, PPTX and DOCX files are supported')
    if not content:
        raise ValueError('File is empty')
    if len(content) > settings()['max_upload_bytes']:
        raise ValueError('File exceeds maximum upload size')
    if extension == '.pdf' and not content.startswith(b'%PDF-'):
        raise ValueError('Invalid PDF header')
    if extension != '.pdf' and not content.startswith(b'PK\x03\x04'):
        raise ValueError('Invalid Office document header')
    return filename, extension


def duplicate(db, digest):
    existing = db.execute('SELECT id, filename FROM documents WHERE sha256=?', (digest,)).fetchone()
    if existing:
        raise ValueError(f"Duplicate of document {existing['id']} ({existing['filename']})")


def ingest(filename, content, node_id=None, job=None):
    filename, extension = validate_upload(filename, content)
    digest = hashlib.sha256(content).hexdigest()
    with connect() as db:
        duplicate(db, digest)

    config = settings()
    size, overlap = config['chunk_size'], config['chunk_overlap']
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError('Invalid chunk configuration')

    passages, page_count, warning = extraction.extract(extension, content, config)
    pieces = [(passage.location, text) for passage in passages
              for text in extraction.chunk_passage(passage, size, overlap)]
    if not pieces:
        raise ValueError('No extractable text')
    vectors = embed([text for _, text in pieces])
    doc_id = job['id'] if job else str(uuid.uuid4())
    model = identity()

    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if job:
            updated = db.execute("""
                UPDATE uploads SET status='ready', content=NULL, node_id=NULL, claim=NULL,
                    lease_until=NULL, warning=?, pages=?, chunks=?
                WHERE id=? AND claim=?
            """, (warning, page_count, len(pieces), doc_id, job['claim'])).rowcount
            if not updated:
                return None
        duplicate(db, digest)
        if node_id is not None:
            require_node(db, node_id)
        db.execute('INSERT INTO documents(id,filename,sha256,status,pages) VALUES(?,?,?,?,?)',
                   (doc_id, filename, digest, 'ready', page_count))
        db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?)', [
            (str(uuid.uuid4()), doc_id, page, text, json.dumps(vector), model)
            for (page, text), vector in zip(pieces, vectors, strict=True)
        ])
        if node_id is not None:
            db.execute('INSERT INTO document_curriculum VALUES(?,?)', (doc_id, node_id))
    return {'id': doc_id, 'filename': filename, 'status': 'ready', 'pages': page_count,
            'chunks': len(pieces), 'warning': warning}


def list_documents(node_id=None):
    with connect() as db:
        sql = """
            SELECT d.id,d.filename,d.status,d.error,d.pages,d.created_at,dc.node_id AS curriculum_id
            FROM documents d LEFT JOIN document_curriculum dc ON dc.document_id=d.id
        """
        if node_id is not None:
            require_node(db, node_id)
            return {'documents': [dict(row) for row in db.execute(
                f'{subtree} {sql} WHERE dc.node_id IN (SELECT id FROM scoped) ORDER BY d.created_at DESC, d.rowid DESC',
                (node_id,)
            )]}
        return {'documents': [dict(row) for row in db.execute(f'{sql} ORDER BY d.created_at DESC, d.rowid DESC')]}
