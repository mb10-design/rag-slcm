import hashlib, json, uuid
from pathlib import Path
import fitz
from .config import settings
from .embeddings import embed, identity
from .storage import connect

def ingest(filename, content):
    c = settings(); filename = Path(filename or '').name
    if not filename.lower().endswith('.pdf'):
        raise ValueError('Only PDF files are supported')
    if not content: raise ValueError('File is empty')
    if len(content) > c['max_upload_bytes']: raise ValueError('File exceeds maximum upload size')
    if not content.startswith(b'%PDF-'): raise ValueError('Invalid PDF header')
    digest = hashlib.sha256(content).hexdigest()
    with connect() as db:
        duplicate = db.execute('SELECT id, filename FROM documents WHERE sha256=?', (digest,)).fetchone()
        if duplicate: raise ValueError(f"Duplicate of document {duplicate['id']} ({duplicate['filename']})")
    try:
        pdf = fitz.open(stream=content, filetype='pdf')
        if pdf.needs_pass: raise ValueError('Password-protected PDF is not supported')
        pages = [page.get_text('text').strip() for page in pdf]
        pdf.close()
    except ValueError: raise
    except Exception as e: raise ValueError('Invalid or unreadable PDF') from e
    if not any(pages): raise ValueError('No extractable text; this PDF may require OCR')
    size, overlap = c['chunk_size'], c['chunk_overlap']
    if size <= 0 or overlap < 0 or overlap >= size: raise ValueError('Invalid chunk configuration')
    pieces = []
    for page, text in enumerate(pages, 1):
        for start in range(0, len(text), size-overlap):
            part = text[start:start+size].strip()
            if part: pieces.append((page, part))
            if start+size >= len(text): break
    vectors = embed([x[1] for x in pieces]); doc_id = str(uuid.uuid4())
    with connect() as db:
        db.execute('INSERT INTO documents(id,filename,sha256,status,pages) VALUES(?,?,?,?,?)', (doc_id, filename, digest, 'ready', len(pages)))
        db.executemany('INSERT INTO pages(document_id,page,text) VALUES(?,?,?)', [(doc_id, n, t) for n, t in enumerate(pages, 1) if t])
        db.execute('INSERT INTO pdf_files(document_id,data) VALUES(?,?)', (doc_id, content))  # kept so Gemini can read figures/equations natively
        db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?)', [(str(uuid.uuid4()), doc_id, page, text, json.dumps(vector), identity()) for (page,text),vector in zip(pieces,vectors)])
    return {'id':doc_id, 'filename':filename, 'status':'ready', 'pages':len(pages), 'chunks':len(pieces), 'warning': 'Some pages contain no extractable text and may require OCR' if any(not p for p in pages) else None}
