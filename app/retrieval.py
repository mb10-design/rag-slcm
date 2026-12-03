import json
import re

from .config import settings
from .curriculum import require_node, subtree
from .embeddings import embed, identity
from .storage import connect

WORDS = re.compile(r'[^\W_]+')
STOP_WORDS = set('a an and are as at be by can could did do does for from how i in is it of on or '
                 'should that the these this to was were what when where which who why will with '
                 'would you your using explain describe'.split())


def keywords(text):
    return WORDS.findall(text.casefold())


def retrieve(query, document_ids=None, top_k=None, curriculum_id=None):
    config = settings()
    limit = top_k if top_k is not None else config['top_k']
    if limit <= 0:
        return []
    candidate_count = max(40, limit * 5)
    query_tokens = keywords(query)
    terms = list(dict.fromkeys(word for word in query_tokens if word not in STOP_WORDS))[:32]
    conditions = []
    scope_sql, scope_args = '', []
    with connect() as db:
        db.execute('BEGIN')
        if document_ids:
            placeholders = ','.join('?' for _ in document_ids)
            found = {r['id'] for r in db.execute(f'SELECT id FROM documents WHERE id IN ({placeholders})', document_ids)}
            if found != set(document_ids):
                raise ValueError('One or more document IDs do not exist')
            conditions.append(f'c.document_id IN ({placeholders})')
            scope_args.extend(document_ids)
        if curriculum_id is not None:
            require_node(db, curriculum_id)
            scope_sql = subtree
            scope_args.insert(0, curriculum_id)
            conditions.append('dc.node_id IN (SELECT id FROM scoped)')
        filters = ''.join(f' AND {condition}' for condition in conditions)
        joins = """
            JOIN documents d ON d.id=c.document_id
            LEFT JOIN document_curriculum dc ON dc.document_id=d.id
        """
        rows = db.execute(f"""
            {scope_sql} SELECT c.*, d.filename FROM chunks c {joins}
            WHERE d.status='ready' {filters}
        """, scope_args).fetchall()
        if not rows:
            return []
        match = ' OR '.join(f'"{term}"' for term in terms)
        lexical = []
        if match:
            # A recursive scope parameter precedes MATCH in SQL.
            keyword_args = [curriculum_id, match] if scope_sql else [match]
            if document_ids:
                keyword_args.extend(document_ids)
            lexical = [row['id'] for row in db.execute(f"""
                {scope_sql} SELECT c.id FROM chunk_search
                JOIN chunk_search_ids i ON i.id=chunk_search.rowid JOIN chunks c ON c.id=i.chunk_id
                {joins} WHERE chunk_search MATCH ? AND d.status='ready' {filters}
                ORDER BY bm25(chunk_search), c.id LIMIT ?
            """, (*keyword_args, candidate_count))]

    model = identity()
    if any(row['embedding_model'] != model for row in rows):
        raise ValueError('Embedding configuration changed; delete and re-upload documents')

    vector = embed([query])[0]
    by_id = {row['id']: row for row in rows}
    scores = {}
    for row in rows:
        scores[row['id']] = sum(a * b for a, b in zip(vector, json.loads(row['embedding'])))
    semantic = sorted(
        (key for key, score in scores.items() if score >= config['min_score']),
        key=lambda key: (-scores[key], key),
    )[:candidate_count]

    # Fuse the independent ranks, then rerank the shortlist by term coverage and exact wording.
    fused = {}
    for ranking in (lexical, semantic):
        for rank, key in enumerate(ranking, 1):
            fused[key] = fused.get(key, 0) + 11 / (10 + rank)
    shortlist = sorted(fused, key=lambda key: (-fused[key], -scores[key], key))[:candidate_count]
    expected = set(terms)
    phrase = ' '.join(query.strip().casefold().split()) if len(query_tokens) > 1 else ''

    def relevance(key):
        excerpt = by_id[key]['text']
        coverage = len(expected.intersection(keywords(excerpt))) / len(expected) if expected else 0
        exact = bool(phrase and phrase in ' '.join(excerpt.casefold().split()))
        return 0.5 * (fused[key] / 2) + 0.2 * max(0, scores[key]) + 0.2 * coverage + 0.1 * exact

    reranked = {key: relevance(key) for key in shortlist}
    ranked = sorted(shortlist, key=lambda key: (-reranked[key], key))[:limit]
    return [
        {'id': key, 'document_id': by_id[key]['document_id'], 'filename': by_id[key]['filename'],
         'page': by_id[key]['page'], 'excerpt': by_id[key]['text'], 'score': round(reranked[key], 4)}
        for key in ranked
    ]
