import json
import uuid

from fastapi import APIRouter, Query, Response

from .storage import connect

router = APIRouter(tags=['history'])


def save_chat(request, result):
    record_id = str(uuid.uuid4())
    with connect() as db:
        row = db.execute("""
            INSERT INTO chat_history(id, request, result) VALUES (?, ?, ?)
            RETURNING created_at
        """, (record_id, json.dumps(request), json.dumps(result))).fetchone()
    return {**result, 'id': record_id, 'created_at': row['created_at']}


def save_paper(result):
    record_id = str(uuid.uuid4())
    with connect() as db:
        row = db.execute("""
            INSERT INTO papers(id, result) VALUES (?, ?) RETURNING created_at
        """, (record_id, json.dumps(result))).fetchone()
    return {**result, 'id': record_id, 'created_at': row['created_at']}


@router.get('/chat/history')
def chat_history(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    with connect() as db:
        rows = db.execute("""
            SELECT * FROM chat_history ORDER BY rowid DESC LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
    return {'turns': [
        {'id': row['id'], 'created_at': row['created_at'], 'request': json.loads(row['request']),
         'result': json.loads(row['result'])}
        for row in rows
    ]}


@router.delete('/chat/history/{turn_id}', status_code=204)
def delete_turn(turn_id: str):
    with connect() as db:
        if not db.execute('DELETE FROM chat_history WHERE id=?', (turn_id,)).rowcount:
            raise LookupError('Chat turn not found')
    return Response(status_code=204)


@router.get('/papers')
def list_papers(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    with connect() as db:
        rows = db.execute("""
            SELECT id, created_at,
                json_extract(result, '$.exam_type') AS exam_type,
                json_extract(result, '$.duration_minutes') AS duration_minutes,
                json_extract(result, '$.total_marks') AS total_marks
            FROM papers ORDER BY rowid DESC LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
    return {'papers': [dict(row) for row in rows]}


@router.get('/papers/{paper_id}')
def get_paper(paper_id: str):
    with connect() as db:
        row = db.execute('SELECT * FROM papers WHERE id=?', (paper_id,)).fetchone()
    if row is None:
        raise LookupError('Paper not found')
    return {**json.loads(row['result']), 'id': row['id'], 'created_at': row['created_at']}


@router.delete('/papers/{paper_id}', status_code=204)
def delete_paper(paper_id: str):
    with connect() as db:
        if not db.execute('DELETE FROM papers WHERE id=?', (paper_id,)).rowcount:
            raise LookupError('Paper not found')
    return Response(status_code=204)
