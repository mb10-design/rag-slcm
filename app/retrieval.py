import json
from .config import settings
from .embeddings import embed, identity
from .storage import connect

def retrieve(query, document_ids=None, top_k=None):
    with connect() as db:
        if document_ids:
            found = {r['id'] for r in db.execute('SELECT id FROM documents WHERE id IN (%s)' % ','.join('?'*len(document_ids)), document_ids)}
            if found != set(document_ids): raise ValueError('One or more document IDs do not exist')
        sql = 'SELECT c.*, d.filename FROM chunks c JOIN documents d ON d.id=c.document_id'
        args = []
        if document_ids:
            sql += ' WHERE c.document_id IN (%s)' % ','.join('?'*len(document_ids)); args = document_ids
        rows = db.execute(sql, args).fetchall()
    if not rows: return []
    if any(row['embedding_model'] != identity() for row in rows): raise ValueError('Embedding configuration changed; delete and re-upload documents')
    q = embed([query])[0]; results = []
    for row in rows:
        v = json.loads(row['embedding']); score = sum(a*b for a,b in zip(q,v))
        if score >= settings()['min_score']:
            results.append({'id':row['id'], 'document_id':row['document_id'], 'filename':row['filename'], 'page':row['page'], 'excerpt':row['text'], 'score':round(score, 4)})
    return sorted(results, key=lambda x:x['score'], reverse=True)[:top_k or settings()['top_k']]
