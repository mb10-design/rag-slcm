import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, StringConstraints

from .storage import connect

subtree = """
WITH RECURSIVE scoped(id) AS (
    SELECT id FROM curriculum WHERE id=?
    UNION ALL
    SELECT c.id FROM curriculum c JOIN scoped s ON c.parent_id=s.id
)
"""
router = APIRouter(tags=['curriculum'])
PARENT_KINDS = {'course': None, 'subject': 'course', 'unit': 'subject'}
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]


class CurriculumCreate(BaseModel):
    name: Name
    parent_id: str | None = None


class CurriculumRename(BaseModel):
    name: Name


class DocumentAssignment(BaseModel):
    curriculum_id: str | None


class ConflictError(Exception):
    pass


def require_node(db, node_id, kind=None):
    node = db.execute('SELECT * FROM curriculum WHERE id=?', (node_id,)).fetchone()
    if not node or (kind and node['kind'] != kind):
        raise LookupError(f'{(kind or "curriculum item").capitalize()} not found')
    return dict(node)


def ensure_unique_name(db, kind, parent_id, name, exclude_id):
    existing = db.execute("""
        SELECT 1 FROM curriculum
        WHERE kind=? AND parent_id IS ? AND name=? COLLATE NOCASE AND id<>?
    """, (kind, parent_id, name, exclude_id)).fetchone()
    if existing:
        raise ConflictError(f'A {kind} with that name already exists here')


def create(kind, body):
    parent_kind = PARENT_KINDS[kind]
    if (parent_kind and not body.parent_id) or (not parent_kind and body.parent_id is not None):
        message = f'A {kind} requires a {parent_kind} parent_id' if parent_kind else 'Courses cannot have a parent'
        raise ValueError(message)
    node_id = str(uuid.uuid4())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if parent_kind:
            require_node(db, body.parent_id, parent_kind)
        ensure_unique_name(db, kind, body.parent_id, body.name, node_id)
        db.execute('INSERT INTO curriculum(id,kind,parent_id,name) VALUES (?,?,?,?)',
                   (node_id, kind, body.parent_id, body.name))
        return require_node(db, node_id)


def rename(kind, node_id, body):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        node = require_node(db, node_id, kind)
        ensure_unique_name(db, kind, node['parent_id'], body.name, node_id)
        db.execute('UPDATE curriculum SET name=? WHERE id=?', (body.name, node_id))
        return require_node(db, node_id)


def delete(kind, node_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        require_node(db, node_id, kind)
        in_use = db.execute("""
            SELECT 1 FROM curriculum WHERE parent_id=?
            UNION ALL SELECT 1 FROM document_curriculum WHERE node_id=?
            UNION ALL SELECT 1 FROM uploads WHERE node_id=?
            LIMIT 1
        """, (node_id, node_id, node_id)).fetchone()
        if in_use:
            raise ConflictError('Remove child items or reassign documents and pending uploads first')
        db.execute('DELETE FROM curriculum WHERE id=?', (node_id,))


def assign(document_id, node_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM documents WHERE id=?', (document_id,)).fetchone():
            raise LookupError('Document not found')
        if node_id is not None:
            require_node(db, node_id)
            db.execute("""
                INSERT INTO document_curriculum VALUES (?,?)
                ON CONFLICT(document_id) DO UPDATE SET node_id=excluded.node_id
            """, (document_id, node_id))
        else:
            db.execute('DELETE FROM document_curriculum WHERE document_id=?', (document_id,))
    return {'id': document_id, 'curriculum_id': node_id}


def register_routes(path, kind):
    def list_nodes(parent_id: str | None = None, limit: int = Query(100, ge=1, le=200),
                   offset: int = Query(0, ge=0)):
        with connect() as db:
            sql = 'SELECT * FROM curriculum WHERE kind=?'
            args = [kind]
            if parent_id is not None:
                parent_kind = PARENT_KINDS[kind]
                if parent_kind is None:
                    raise ValueError('Courses cannot have a parent')
                require_node(db, parent_id, parent_kind)
                sql += ' AND parent_id=?'
                args.append(parent_id)
            sql += ' ORDER BY name COLLATE NOCASE, id LIMIT ? OFFSET ?'
            return {path[1:]: [dict(row) for row in db.execute(sql, (*args, limit, offset))]}

    def create_node(body: CurriculumCreate):
        return create(kind, body)

    def get_node(node_id: str):
        with connect() as db:
            return require_node(db, node_id, kind)

    def rename_node(node_id: str, body: CurriculumRename):
        return rename(kind, node_id, body)

    def delete_node(node_id: str):
        delete(kind, node_id)
        return Response(status_code=204)

    router.add_api_route(path, list_nodes, methods=['GET'], name=f'list_{kind}s')
    router.add_api_route(path, create_node, methods=['POST'], status_code=201, name=f'create_{kind}')
    item = path + '/{node_id}'
    router.add_api_route(item, get_node, methods=['GET'], name=f'get_{kind}')
    router.add_api_route(item, rename_node, methods=['PATCH'], name=f'rename_{kind}')
    router.add_api_route(item, delete_node, methods=['DELETE'], status_code=204, name=f'delete_{kind}')


for route, item_kind in (('/courses', 'course'), ('/subjects', 'subject'), ('/units', 'unit')):
    register_routes(route, item_kind)
