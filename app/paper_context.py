"""Bound the evidence sent to the paper generator while retaining syllabus coverage."""
from collections import defaultdict, deque
from itertools import zip_longest

from . import chat_context
from .config import settings
from .embeddings import identity

MAX_PAGES = 30
MAX_CHARS = 30000
MAX_PAGE_CHARS = 1800
MAX_NATIVE_PAGES = 8


def _interleave(groups):
    return (key for row in zip_longest(*groups) for key in row if key is not None)


def _spread(pages, count):
    """Sample across page ranges, starting near the middle."""
    remaining = deque([(0, len(pages) - 1)])
    selected = []
    while remaining and len(selected) < count:
        left, right = remaining.popleft()
        if left > right:
            continue
        midpoint = (left + right) // 2
        selected.append(pages[midpoint])
        remaining.extend(((left, midpoint - 1), (midpoint + 1, right)))
    return selected


def prepare(req):
    c = settings()
    db_path = c['data_dir'].resolve()
    catalog = chat_context.catalog(req.document_ids)
    versions = tuple((d.id, d.sha256) for d in catalog)
    indexes = {d.id: chat_context.page_index(db_path, d.id, d.sha256, c['chunk_overlap']) for d in catalog}
    excerpt_by_page = {}
    matches = []
    if versions:
        for topic in dict.fromkeys(topic.strip() for topic in req.topics if topic.strip()):
            try:
                ranked = chat_context.rank(db_path, versions, topic, '', identity(), c['min_score'])
            except chat_context.LexicalResult as exc:
                ranked = exc.args[0]
            highest = {}
            for document_id, page, excerpt in ranked:
                key = document_id, page
                highest.setdefault(key, excerpt)
                excerpt_by_page.setdefault(key, excerpt)
            matches.append(list(highest)[:4])

    question_count = sum(section.count for section in req.sections)
    coverage_pages = max(MAX_PAGES, min(60, question_count))
    coverage = []
    for doc in catalog:
        idx = indexes[doc.id]
        scans = {page for page, kind in idx.flags.items() if kind == 'scan'}
        if doc.has_pdf and not idx.flags:
            scans = set(range(1, doc.page_count + 1)) - idx.pages.keys()
        available = sorted(set(idx.pages) | scans)
        coverage.append([(doc.id, page) for page in _spread(available, coverage_pages)])

    # Give every requested topic an opportunity before filling with broad document coverage.
    ranked_pages = list(dict.fromkeys(_interleave(matches)))
    representative_pages = list(_interleave(coverage))
    prioritized = list(dict.fromkeys(
        [pages[0] for pages in matches if pages] + list(_interleave((representative_pages, ranked_pages)))
    ))
    page_limit = max(1, min(coverage_pages, c['chat_max_pages']))
    selected = prioritized[:page_limit]
    budget = max(1, min(MAX_CHARS * coverage_pages // MAX_PAGES, c['chat_context_chars']))
    per_page = min(MAX_PAGE_CHARS, max(1, budget // max(1, len(selected))))

    snippets = defaultdict(dict)
    scans, visual = [], []
    for doc_id, page in selected:
        idx = indexes[doc_id]
        page_text = idx.pages.get(page, '')
        text = page_text if len(page_text) <= per_page else excerpt_by_page.get((doc_id, page), page_text)
        snippets[doc_id][page] = text[:per_page]
        if not page_text:
            scans.append((doc_id, page))
        elif idx.flags.get(page) == 'visual':
            visual.append((doc_id, page))

    native_pages = defaultdict(set)
    for doc_id, page in (scans + visual)[:MAX_NATIVE_PAGES]:
        native_pages[doc_id].add(page)
    pdfs = chat_context.pdf_attachments(catalog, native_pages, page_limit=MAX_NATIVE_PAGES)
    attached = {f['doc_id']: set(f['pages']) for f in pdfs}
    docs = []
    for doc in catalog:
        pages = {page: text for page, text in snippets[doc.id].items()
                 if text or page in attached.get(doc.id, ())}
        docs.append({'id': doc.id, 'filename': doc.filename, 'pages': pages, 'page_count': doc.page_count})
    return docs, pdfs
