"""Builds the document context for chat: whole documents when they fit, otherwise the most relevant whole pages."""
import json, math, re
from collections import Counter
from .config import settings
from .embeddings import embed, identity
from .storage import connect

STOP = set('a an and are as at be by for from has have how i in is it its of on or that the this to was what when where which who why will with you your me my do does did can could would should please about into than then them they their there these those not no yes if but so such also any all each'.split())
def tokens(text): return [w for w in re.findall(r'\w+', text.lower()) if w not in STOP]

def load_documents(document_ids=None):
    """Return [{id, filename, pages:{n:text}}] for the selected documents (all if none selected), oldest first."""
    with connect() as db:
        if document_ids:
            found = {r['id'] for r in db.execute('SELECT id FROM documents WHERE id IN (%s)' % ','.join('?'*len(document_ids)), document_ids)}
            if found != set(document_ids): raise ValueError('One or more document IDs do not exist')
            rows = db.execute('SELECT id,filename FROM documents WHERE id IN (%s) ORDER BY created_at, filename' % ','.join('?'*len(document_ids)), document_ids).fetchall()
        else: rows = db.execute('SELECT id,filename FROM documents ORDER BY created_at, filename').fetchall()
        docs = []
        for r in rows:
            pages = {p['page']: p['text'] for p in db.execute('SELECT page,text FROM pages WHERE document_id=? ORDER BY page', (r['id'],))}
            if not pages:  # documents uploaded before full page text was stored: rebuild from chunks
                overlap = settings()['chunk_overlap']; rebuilt = {}
                for ch in db.execute('SELECT page,text FROM chunks WHERE document_id=? ORDER BY rowid', (r['id'],)):
                    rebuilt[ch['page']] = ch['text'] if ch['page'] not in rebuilt else rebuilt[ch['page']] + ch['text'][overlap:]
                pages = rebuilt
            docs.append({'id': r['id'], 'filename': r['filename'], 'pages': pages})
    return docs

def pdf_bytes(doc_id):
    with connect() as db:
        r = db.execute('SELECT data FROM pdf_files WHERE document_id=?', (doc_id,)).fetchone()
    return bytes(r['data']) if r else None

def total_chars(docs): return sum(len(t) for d in docs for t in d['pages'].values())

def mentioned_pages(text):
    found = set()
    for m in re.finditer(r'\b(?:pages?|pg|pp?)\.?\s*(\d{1,4})(?:\s*(?:-|–|to|and|&)\s*(\d{1,4}))?', text, re.I):
        a = int(m.group(1)); b = int(m.group(2) or a)
        if a <= b and b - a <= 25: found.update(range(a, b + 1))
    return found

def bm25_scores(corpus, query_weights):
    """Score pre-tokenized chunks or pages using distinct weighted query terms."""
    count = len(corpus)
    if not count or not query_weights:
        return {}
    avg = sum(length for _, _, length in corpus) / count or 1
    df = Counter(term for _, terms, _ in corpus for term in query_weights.keys() & terms.keys())
    weights = {term: weight * math.log(1 + (count - df[term] + .5) / (df[term] + .5))
               for term, weight in query_weights.items() if df[term]}
    scores = {}
    for key, terms, length in corpus:
        norm = 1.2 * (.25 + .75 * length / avg)
        score = sum(weight * terms[term] * 2.2 / (terms[term] + norm)
                    for term, weight in weights.items() if term in terms)
        if score:
            scores[key] = score
    return scores


def select_pages(docs, query, max_pages, char_budget):
    """Hybrid (BM25 + embedding, rank-fused) page ranking. Returns {doc_id: set(pages)}."""
    keys = [(d['id'], n) for d in docs for n in d['pages']]
    texts = {(d['id'], n): t for d in docs for n, t in d['pages'].items()}
    chosen = []
    counts = {key: Counter(tokens(texts[key])) for key in keys}
    bm = bm25_scores([(key, terms, sum(terms.values())) for key, terms in counts.items()],
                     dict.fromkeys(tokens(query), 1))
    # embeddings: best chunk per page
    emb = {}
    try:
        with connect() as db:
            rows = db.execute('SELECT document_id,page,embedding,embedding_model FROM chunks WHERE document_id IN (%s)' % ','.join('?'*len(docs)), [d['id'] for d in docs]).fetchall()
        if rows and all(r['embedding_model'] == identity() for r in rows):
            qv = embed([query])[0]
            for r in rows:
                s = sum(a*b for a, b in zip(qv, json.loads(r['embedding'])))
                k = (r['document_id'], r['page']); emb[k] = max(emb.get(k, -1), s)
    except Exception: emb = {}
    fused = Counter()
    for ranking in (sorted(bm, key=bm.get, reverse=True), sorted(emb, key=emb.get, reverse=True)):
        for i, k in enumerate(ranking): fused[k] += 1 / (60 + i)
    used = 0
    for k, _ in fused.most_common():
        if len(chosen) >= max_pages or used + len(texts[k]) > char_budget: continue
        chosen.append(k); used += len(texts[k])
    out = {}
    for doc_id, n in chosen: out.setdefault(doc_id, set()).add(n)
    return out

def build_context(docs, question, history):
    """Decide what to send. Returns (mode, selection{doc_id:set(pages)}). mode is 'full' or 'pages'."""
    c = settings()
    if total_chars(docs) <= c['chat_context_chars']:
        return 'full', {d['id']: set(d['pages']) for d in docs}
    prior = ' '.join(m['text'] for m in history if m['role'] == 'user')[-1500:]
    query = question + ' ' + prior
    sel = select_pages(docs, query, c['chat_max_pages'], c['chat_context_chars'])
    explicit = mentioned_pages(question)
    for d in docs:
        for n in explicit:
            if n in d['pages']: sel.setdefault(d['id'], set()).add(n)
    return 'pages', sel

def native_pdfs(docs, mode):
    """Original PDFs for Gemini to read natively (figures, equations); None when not applicable."""
    c = settings()
    if c['llm_provider'] not in ('gemini', 'hybrid') or not c['chat_native_pdf'] or mode != 'full': return None
    blobs = [pdf_bytes(d['id']) for d in docs]
    if not blobs or not all(blobs) or sum(map(len, blobs)) > c['native_pdf_max_bytes']: return None
    return [{'label': f'Document D{i}: "{d["filename"]}" ({len(d["pages"])} pages; page numbers = PDF page numbers)', 'data': b} for i, (d, b) in enumerate(zip(docs, blobs), 1)]
