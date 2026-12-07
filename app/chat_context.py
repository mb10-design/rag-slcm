"""Hybrid chunk retrieval and selective PDF context for conversational requests."""
from array import array
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
import json
import logging
import re
from time import perf_counter

from . import context, documents
from .config import settings
from .embeddings import embed, identity
from .storage import connect

log = logging.getLogger(__name__)

FULL_REQUEST = re.compile(
    r'\b(?:whole|entire|full|complete)\s+(?:[\w-]+\s+){0,2}(?:pdfs?|documents?|files?|notes?|chapters?|material|textbooks?|worksheets?|papers?)\b'
    r'|\b(?:all|every|each)\s+(?:the\s+)?(?:pages?|questions?|exercises?|problems?|chapters?|sections?|pdfs?|documents?|worksheets?|files?)\b'
    r'|\b(?:solve|answer|work through)\b.{0,40}\b(?:the\s+)?(?:questions|problems|exercises)\s+(?:in|from|on)\s+(?:the\s+|this\s+|these\s+|my\s+|attached\s+)*(?:pdfs?|documents?|worksheets?|files?|notes?|papers?)\b'
    r'|\b(?:summari[sz]e|overview of)\s+(?:the\s+|this\s+|these\s+|my\s+|attached\s+)*(?:pdfs?|documents?|files?|notes?|material|papers?)\b',
    re.I,
)
VISUAL = re.compile(r'\b(?:figure|fig|diagram|graph|chart|plot|illustration|image|picture|table|matrix|scanned?|handwritten|equations?|formula|integral|deriv(?:e|ation))\b', re.I)
FOLLOW_UP = re.compile(r'\b(?:that|this|it|those|them|again|next|previous|above|why|instead|continue|more detail|step \d+)\b', re.I)
CITE = re.compile(r'\[(?:[^\[\]]+?\s+)?p\.?\s*(\d+)\b', re.I)
EXERCISE = re.compile(r'\b(?:question|exercise|problem|example|q)\s*\.?\s*(\d+[a-z]?)\b', re.I)


@dataclass(frozen=True)
class Document:
    id: str
    filename: str
    sha256: str
    page_count: int
    has_pdf: bool


def catalog(ids):
    sql = """SELECT d.id, d.filename, d.sha256, d.pages,
             EXISTS(SELECT 1 FROM pdf_files f WHERE f.document_id = d.id)
             FROM documents d"""
    args = tuple(dict.fromkeys(ids or ()))
    if args:
        sql += ' WHERE d.id IN (%s)' % ','.join('?' for _ in args)
    with closing(connect()) as db:
        docs = tuple(Document(*row) for row in db.execute(sql + ' ORDER BY d.created_at, d.filename, d.id', args))
    if args and len(docs) != len(args):
        raise ValueError('One or more document IDs do not exist')
    return docs


@dataclass
class PageIndex:
    pages: dict
    flags: dict


@lru_cache(maxsize=32)
def page_index(db_path, doc_id, digest, overlap):
    # These arguments identify immutable ingested content within one database.
    with closing(connect(db_path)) as db:
        pages = dict(db.execute('SELECT page,text FROM pages WHERE document_id=?', (doc_id,)).fetchall())
        flags = dict(db.execute('SELECT page,kind FROM page_features WHERE document_id=?', (doc_id,)).fetchall())
        if not pages:
            for page, text in db.execute('SELECT page,text FROM chunks WHERE document_id=? ORDER BY rowid', (doc_id,)):
                pages[page] = pages[page] + text[overlap:] if page in pages else text
    return PageIndex(pages, flags)


@lru_cache(maxsize=8)
def chunk_index(db_path, doc_id, digest):
    with closing(connect(db_path)) as db:
        rows = db.execute('SELECT page,text,embedding,embedding_model FROM chunks WHERE document_id=? ORDER BY rowid', (doc_id,)).fetchall()
    chunks = []
    for page, text, vector, model in rows:
        terms = Counter(context.tokens(text))
        chunks.append((page, text, array('f', json.loads(vector)), model, terms, sum(terms.values())))
    return chunks


class LexicalResult(Exception):
    pass


@lru_cache(maxsize=128)
def rank(db_path, versions, query, anchors, embedding_id, min_score):
    all_chunks = [(doc_id, *chunk) for doc_id, digest in versions
                  for chunk in chunk_index(db_path, doc_id, digest)]
    if not all_chunks:
        return ()
    query_terms = Counter(context.tokens(query))
    for term in context.tokens(anchors):
        query_terms.setdefault(term, 0.45)
    bm25 = context.bm25_scores([(i, chunk[-2], chunk[-1]) for i, chunk in enumerate(all_chunks)],
                               query_terms)

    semantic_query = None
    if any(chunk[4] == embedding_id for chunk in all_chunks):
        try:
            semantic_query = embed([query + ('\n' + anchors if anchors else '')])[0]
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            log.warning('Chat query embedding unavailable; using BM25 (%s)', type(exc).__name__)
            # Do not cache degraded results caused by a temporary model failure.
            raise LexicalResult(_rank_chunks(all_chunks, bm25, embedding_id, None, min_score, EXERCISE.search(query))) from exc

    return _rank_chunks(all_chunks, bm25, embedding_id, semantic_query, min_score, EXERCISE.search(query))


def _rank_chunks(chunks, bm25, embedding_id, query_vector, min_score, exercise):
    semantic, exact = {}, []
    number = re.escape(exercise.group(1)) if exercise else None
    heading = re.compile(rf'(?:^|\n)\s*(?:(?:question|exercise|problem|example|q)\.?\s*{number}\b|{number}[.):])', re.I) if number else None
    for i, (_, _, text, vector, model, _, _) in enumerate(chunks):
        if heading and heading.search(text):
            exact.append(i)
        if query_vector is not None and model == embedding_id and len(vector) == len(query_vector):
            score = sum(a * b for a, b in zip(query_vector, vector))
            if score >= min_score:
                semantic[i] = score
    if semantic and embedding_id != 'hash-v1':
        cutoff = max(min_score, .25, max(semantic.values()) * .55)
        semantic = {i: score for i, score in semantic.items() if score >= cutoff}
    fused = Counter()
    for scores in (bm25, semantic):
        for position, i in enumerate(sorted(scores, key=scores.get, reverse=True)):
            fused[i] += 1 / (20 + position)
    # Keep exact exercise headings ahead of fuzzy matches.
    ordered = dict.fromkeys(exact + [i for i, _ in fused.most_common(64)])
    return tuple((chunks[i][0], chunks[i][1], chunks[i][2]) for i in list(ordered)[:64])


def compact_history(question, history, message_limit):
    """Keep recent turns intact and retain earlier question and answer anchors when space permits."""
    messages = [m for m in history[-max(0, message_limit):] if m.text.strip()] if message_limit > 0 else []
    budget = 10000
    kept = []
    for position, message in enumerate(reversed(messages)):
        limit = min(budget, 4000 if position < 2 else (900 if message.role == 'assistant' else 650))
        if limit < 100:
            break
        text = message.text.strip()
        if len(text) > limit:
            # Keep the setup and conclusion, plus citation anchors near the tail.
            head = limit * 2 // 3
            text = text[:head] + '\n[…]\n' + text[-(limit - head - 5):]
        kept.append({'role': message.role, 'text': text})
        budget -= len(text)
    kept.reverse()
    if kept and kept[0]['role'] == 'assistant':
        kept.pop(0)

    anchors = ''
    if messages and (FOLLOW_UP.search(question) or len(context.tokens(question)) <= 3):
        latest_user = next((m.text for m in reversed(messages) if m.role == 'user'), '')
        latest_answer = next((m.text for m in reversed(messages) if m.role == 'assistant'), '')
        latest_answer = latest_answer[:450] + (' ' + latest_answer[-250:] if len(latest_answer) > 450 else '')
        anchors = (latest_user[-600:] + ' ' + latest_answer).strip()
    return kept, anchors


def _cited_pages(catalogued, anchors):
    if len(catalogued) == 1:
        for number in dict.fromkeys(CITE.findall(anchors)):
            yield catalogued[0], int(number)
        return
    for document in catalogued:
        for number in dict.fromkeys(re.findall(rf'\[{re.escape(document.filename)} p\.(\d+)', anchors)):
            yield document, int(number)


@dataclass
class Material:
    mode: str
    docs: list
    selection: dict
    pdfs: list
    retrieval_ms: float


def prepare(question, ids, anchors, full_document):
    start = perf_counter()
    c = settings()
    db_path = c['data_dir'].resolve()
    catalogued = catalog(ids)
    if not catalogued:
        return Material('general', [], {}, [], (perf_counter() - start) * 1000)
    full = full_document or bool(FULL_REQUEST.search(question))
    explicit = context.mentioned_pages(question)
    visual = bool(VISUAL.search(question))
    versions = tuple((d.id, d.sha256) for d in catalogued)
    indexes = {d.id: page_index(db_path, d.id, d.sha256, c['chunk_overlap']) for d in catalogued}
    hits = ()
    if not (full or explicit):
        try:
            hits = rank(db_path, versions, question, anchors, identity(), c['min_score'])
        except LexicalResult as exc:
            hits = exc.args[0]
    retrieval_ms = (perf_counter() - start) * 1000

    snippets = defaultdict(dict)
    visual_pages = defaultdict(set)
    mode = 'full' if full else 'pages'
    if full or explicit:
        for d in catalogued:
            idx = indexes[d.id]
            numbers = range(1, d.page_count + 1) if full else sorted(explicit)
            for page in numbers:
                if page in idx.pages or 1 <= page <= d.page_count and d.has_pdf:
                    snippets[d.id][page] = idx.pages.get(page, '')
                    if not full and (visual or idx.flags.get(page) in ('visual', 'scan') or not idx.pages.get(page)):
                        visual_pages[d.id].add(page)
    else:
        limit = min(c['chat_context_chars'], 12000)
        remaining = limit
        max_pages = max(1, min(c['chat_max_pages'], max(c['top_k'], 1) + 2))
        extra = 2 if re.search(r'\b(?:compare|contrast|derive|prove|across|explain)\b', question, re.I) else 0
        max_chunks = max(1, c['top_k']) + extra
        chosen = 0
        page_count = 0
        for doc_id, page, excerpt in hits:
            pages = snippets[doc_id]
            current = pages.get(page, '')
            if chosen >= max_chunks or remaining <= 0:
                break
            if (not current and page_count >= max_pages) or excerpt in current:
                continue
            if not current:
                page_count += 1
            snippet = excerpt[:remaining]
            pages[page] = current + '\n\n' + snippet if current else snippet
            chosen += 1
            remaining -= len(snippet)
            if visual or indexes[doc_id].flags.get(page) == 'visual':
                visual_pages[doc_id].add(page)

        # Short follow-ups often refer to the last cited exercise, even if the query has few matching terms.
        if anchors:
            for d, page in _cited_pages(catalogued, anchors):
                idx = indexes[d.id]
                if remaining <= 0 or page_count >= max_pages:
                    break
                if page in idx.pages and page not in snippets[d.id]:
                    text = idx.pages[page][:min(1500, remaining)]
                    snippets[d.id][page] = text
                    page_count += 1
                    remaining -= len(text)
                    if visual or idx.flags.get(page) == 'visual':
                        visual_pages[d.id].add(page)

        # Scanned pages without headings cannot be ranked from extracted text.
        # Prefer scanned neighbors of matched text, then bounded candidates for scan-only material.
        for d in catalogued:
            idx = indexes[d.id]
            selected = snippets[d.id]
            scan_candidates = {n for n, kind in idx.flags.items() if kind == 'scan'}
            if not idx.flags and d.has_pdf:
                scan_candidates = set(range(1, d.page_count + 1)) - idx.pages.keys()
            for page in sorted(scan_candidates):
                if page_count >= max_pages:
                    break
                if page in selected:
                    continue
                if (visual and any(abs(page - n) == 1 for n in selected)) or not hits or not idx.pages:
                    selected[page] = ''
                    visual_pages[d.id].add(page)
                    page_count += 1

        # Images on an adjacent page often carry the figure described by a matched caption.
        if visual:
            for d in catalogued:
                idx = indexes[d.id]
                selected = snippets[d.id]
                for page in list(selected):
                    for neighbor in (page + 1, page - 1):
                        if page_count >= max_pages or remaining <= 0:
                            break
                        if idx.flags.get(neighbor) in ('visual', 'scan') and neighbor not in selected:
                            text = idx.pages.get(neighbor, '')[:min(700, remaining)]
                            selected[neighbor] = text
                            page_count += 1
                            remaining -= len(text)
                            visual_pages[d.id].add(neighbor)

    selection = {d.id: set(snippets[d.id]) for d in catalogued if snippets[d.id]}
    docs = [{'id': d.id, 'filename': d.filename, 'pages': snippets[d.id], 'page_count': d.page_count}
            for d in catalogued]
    pdfs = pdf_attachments(catalogued, visual_pages, full=full)
    return Material(mode, docs, selection, pdfs, retrieval_ms)


def pdf_attachments(catalogued, visual_pages, *, full=False, page_limit=4):
    c = settings()
    if c['llm_provider'] not in ('gemini', 'hybrid') or not c['chat_native_pdf']:
        return []
    db_path = c['data_dir'].resolve()
    remaining_bytes = c['native_pdf_max_bytes']
    pdfs = []
    for i, d in enumerate(catalogued, 1):
        if not d.has_pdf or remaining_bytes <= 0:
            continue
        pages = () if full else tuple(sorted(visual_pages.get(d.id, ()))[:page_limit])
        if not full and not pages:
            continue
        try:
            data = _pdf_slice(db_path, d.id, d.sha256, pages, remaining_bytes)
        except (RuntimeError, ValueError) as exc:
            log.warning('Could not prepare selected PDF pages (%s)', type(exc).__name__)
            continue
        if not data:
            continue
        mapping = (f'Original PDF page numbers in attachment order: {", ".join(map(str, pages))}.'
                   if pages else 'Attachment page numbers match the original document.')
        pdfs.append({'label': f'Document D{i}: "{d.filename}". {mapping} Cite original page numbers.',
                     'data': data, 'doc_id': d.id, 'pages': pages})
        remaining_bytes -= len(data)
        page_limit -= len(pages)
    return pdfs


@lru_cache(maxsize=12)
def _cached_slice(db_path, doc_id, digest, pages):
    with closing(connect(db_path)) as db:
        row = db.execute('SELECT data FROM pdf_files WHERE document_id=?', (doc_id,)).fetchone()
    return documents.extract_pdf_pages(row[0], pages) if row else None


def _pdf_slice(db_path, doc_id, digest, pages, limit):
    if pages:
        data = _cached_slice(db_path, doc_id, digest, pages)
        return data if data and len(data) <= limit else None
    with closing(connect(db_path)) as db:
        row = db.execute('SELECT data FROM pdf_files WHERE document_id=? AND length(data)<=?', (doc_id, limit)).fetchone()
    return row[0] if row else None


def invalidate():
    # Other workers see fresh document identities in catalog on their next request.
    page_index.cache_clear()
    chunk_index.cache_clear()
    rank.cache_clear()
    _cached_slice.cache_clear()
