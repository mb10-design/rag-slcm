import hashlib, json, re, sqlite3, uuid
from threading import Lock
from pathlib import Path
import pymupdf as fitz
from .config import settings
from .embeddings import embed, identity
from .storage import connect

# PyMuPDF requires serialized access within a process.
_pdf_lock = Lock()
_VISUAL = re.compile(r'^\s*(?:fig(?:ure)?\.?|table|diagram|chart)\s+\d|[∑∫∏√∂∇]|\ufffd', re.I | re.M)

def _page_feature(page, text):
    images = page.get_image_info()
    if not text:
        return 'scan' if images or page.get_cdrawings() else None
    has_figure = any(fitz.Rect(image['bbox']).get_area() >= page.rect.get_area() * .05 for image in images)
    if has_figure or _VISUAL.search(text) or len(page.get_cdrawings()) >= 5:
        return 'visual'
    return None

def extract_pdf_pages(content, pages):
    with _pdf_lock, fitz.open(stream=content, filetype='pdf') as source, fitz.open() as subset:
        for number in pages:
            subset.insert_pdf(source, from_page=number - 1, to_page=number - 1)
        return subset.tobytes(garbage=3, deflate=True)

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
        with _pdf_lock, fitz.open(stream=content, filetype='pdf') as pdf:
            if pdf.needs_pass: raise ValueError('Password-protected PDF is not supported')
            pages, features = [], []
            for number, page in enumerate(pdf, 1):
                text = page.get_text('text').strip()
                pages.append(text)
                feature = _page_feature(page, text)
                features.append((number, feature or 'text'))
    except ValueError: raise
    except Exception as e: raise ValueError('Invalid or unreadable PDF') from e
    if not any(pages) and not (any(kind == 'scan' for _, kind in features) and c['llm_provider'] == 'gemini' and c['chat_native_pdf']): raise ValueError('No extractable text; this PDF may require OCR')
    size, overlap = c['chunk_size'], c['chunk_overlap']
    if size <= 0 or overlap < 0 or overlap >= size: raise ValueError('Invalid chunk configuration')
    pieces = []
    for page, text in enumerate(pages, 1):
        for start in range(0, len(text), size-overlap):
            part = text[start:start+size].strip()
            if part: pieces.append((page, part))
            if start+size >= len(text): break
    vectors = embed([x[1] for x in pieces]) if pieces else []; doc_id = str(uuid.uuid4())
    with connect() as db:
        try:
            db.execute('INSERT INTO documents(id,filename,sha256,status,pages) VALUES(?,?,?,?,?)', (doc_id, filename, digest, 'ready', len(pages)))
        except sqlite3.IntegrityError:
            duplicate = db.execute('SELECT id,filename FROM documents WHERE sha256=?', (digest,)).fetchone()
            if duplicate:
                raise ValueError(f"Duplicate of document {duplicate['id']} ({duplicate['filename']})") from None
            raise
        db.executemany('INSERT INTO page_features(document_id,page,kind) VALUES(?,?,?)',
                       [(doc_id, number, kind) for number, kind in features])
        db.executemany('INSERT INTO pages(document_id,page,text) VALUES(?,?,?)', [(doc_id, n, t) for n, t in enumerate(pages, 1) if t])
        db.execute('INSERT INTO pdf_files(document_id,data) VALUES(?,?)', (doc_id, content))  # kept so Gemini can read figures/equations natively
        db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?)', [(str(uuid.uuid4()), doc_id, page, text, json.dumps(vector), identity()) for (page,text),vector in zip(pieces,vectors)])
    return {'id':doc_id, 'filename':filename, 'status':'ready', 'pages':len(pages), 'chunks':len(pieces), 'warning': 'Some pages contain no extractable text and may require OCR' if any(not p for p in pages) else None}
