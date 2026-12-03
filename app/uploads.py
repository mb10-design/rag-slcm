import asyncio
import logging
import uuid

from . import documents
from .curriculum import require_node
from .storage import connect

log = logging.getLogger(__name__)
LEASE_SECONDS = 15 * 60


def enqueue(filename, content, node_id):
    filename, _ = documents.validate_upload(filename, content)
    job_id = str(uuid.uuid4())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if node_id is not None:
            require_node(db, node_id)
        db.execute(
            "INSERT INTO uploads(id,filename,content,node_id,curriculum_id,status) VALUES (?,?,?,?,?,'queued')",
            (job_id, filename, content, node_id, node_id),
        )
    return {'id': job_id, 'filename': filename, 'status': 'queued', 'curriculum_id': node_id}


def status(job_id):
    with connect() as db:
        row = db.execute("""
            SELECT id, filename, status, error, warning, pages, chunks, created_at, curriculum_id
            FROM uploads WHERE id=?
        """, (job_id,)).fetchone()
    if row is None:
        raise LookupError('Upload not found')
    return dict(row)

def list_uploads(include_errors=False):
    with connect() as db:
        db.execute('BEGIN')
        rows = db.execute("""
            SELECT id, filename, status, curriculum_id FROM uploads
            WHERE status IN ('queued','processing') ORDER BY rowid
        """).fetchall()
        if include_errors:
            rows += db.execute("""
                SELECT id, filename, status, curriculum_id, error FROM uploads
                WHERE status='error' ORDER BY rowid DESC LIMIT 100
            """).fetchall()
    return {'uploads': [dict(row) for row in rows]}


def claim_next():
    claim = str(uuid.uuid4())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return db.execute("""
            UPDATE uploads SET status='processing', claim=?, lease_until=unixepoch() + ?
            WHERE id=(
                SELECT id FROM uploads
                WHERE status='queued' OR (status='processing' AND lease_until <= unixepoch())
                ORDER BY rowid LIMIT 1
            ) RETURNING id, filename, content, node_id, claim
        """, (claim, LEASE_SECONDS)).fetchone()


def renew(job):
    with connect() as db:
        db.execute('UPDATE uploads SET lease_until=unixepoch() + ? WHERE id=? AND claim=?',
                   (LEASE_SECONDS, job['id'], job['claim']))


def process(job):
    try:
        documents.ingest(job['filename'], job['content'], job['node_id'], job)
        return
    except ValueError as exc:
        message = str(exc)
    except Exception:
        log.exception('Upload processing failed for %s', job['id'])
        message = 'Document processing failed'
    with connect() as db:
        db.execute("""
            UPDATE uploads SET status='error', content=NULL, node_id=NULL,
                error=?, claim=NULL, lease_until=NULL WHERE id=? AND claim=?
        """, (message, job['id'], job['claim']))


async def work(stop):
    while not stop.is_set():
        try:
            job = await asyncio.to_thread(claim_next)
            if job:
                task = asyncio.create_task(asyncio.to_thread(process, job))
                while not task.done():
                    done, _ = await asyncio.wait({task}, timeout=LEASE_SECONDS / 3)
                    if not done:
                        try:
                            await asyncio.to_thread(renew, job)
                        except Exception:
                            log.exception('Could not renew upload lease for %s', job['id'])
                await task
                continue
        except Exception:
            log.exception('Upload queue processing failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.25)
        except asyncio.TimeoutError:
            pass
