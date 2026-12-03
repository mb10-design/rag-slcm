import io
import json
import shutil
import sqlite3
import threading
import time

import fitz
import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.util import Inches

from app import documents, llm, retrieval, storage, uploads
from app.main import app


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('EMBEDDING_PROVIDER', 'hash')
    monkeypatch.setenv('LLM_PROVIDER', 'mock')
    return tmp_path


@pytest.fixture
def client(database):
    with TestClient(app) as api:
        yield api


def pdf(text):
    with fitz.open() as document:
        document.new_page().insert_text((60, 80), text)
        return document.tobytes()


def upload(client, name, data, params=None):
    response = client.post('/documents', files={'files': (name, data)}, params=params)
    assert response.status_code in (201, 202), response.text
    return response.json()['documents'][0]


def wait_for_upload(client, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = client.get('/uploads/' + job_id).json()
        if job['status'] in ('ready', 'error'):
            return job
        time.sleep(0.025)
    pytest.fail('Upload did not reach a terminal state')


def test_legacy_fts_backfill_and_phrase_reranking(database, monkeypatch):
    monkeypatch.setenv('RETRIEVAL_MIN_SCORE', '1.1')
    with sqlite3.connect(database / 'rag.db') as db:
        db.executescript("""
            CREATE TABLE documents(id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL, error TEXT, pages INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE chunks(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                page INTEGER NOT NULL, text TEXT NOT NULL, embedding TEXT NOT NULL, embedding_model TEXT NOT NULL);
            INSERT INTO documents(id, filename, sha256, status) VALUES ('old', 'legacy.pdf', 'old', 'ready');
            INSERT INTO chunks VALUES ('other', 'old', 2, 'MC2 versus E', '[]', 'hash-v1');
            INSERT INTO chunks VALUES ('exact', 'old', 1, 'Einstein derived E = MC2 as the relationship between mass and energy.', '[]', 'hash-v1');
        """)
    with TestClient(app) as client:
        result = client.post('/ask', json={'question': 'E = MC2'}).json()
        assert result['sources'][0]['id'] == 'exact'
        assert client.delete('/documents/old').status_code == 200
        assert client.post('/ask', json={'question': 'E = MC2'}).json()['insufficient_material']
    storage.init()
    with storage.connect() as db:
        assert not db.execute("SELECT rowid FROM chunk_search WHERE chunk_search MATCH 'MC2'").fetchall()


def test_course_tree_assignment_and_scope(client):
    def create(path, name, parent_id=None):
        response = client.post(path, json={'name': name, 'parent_id': parent_id})
        assert response.status_code == 201, response.text
        return response.json()['id']

    course = create('/courses', 'Science')
    subject = create('/subjects', 'Physics', course)
    unit = create('/units', 'Wave motion', subject)
    assert client.post('/units', json={'name': 'Bad parent', 'parent_id': course}).status_code == 404
    assert client.post('/courses', json={'name': 'science'}).status_code == 409

    scoped = upload(client, 'physics.pdf', pdf('Oscillation and amplitude in a pendulum.'), {'curriculum_id': unit})
    other = upload(client, 'general.pdf', pdf('Oscillation and amplitude in an electrical circuit.'))
    assert scoped['status'] == other['status'] == 'ready'
    response = client.post('/ask', json={'question': 'oscillation amplitude', 'curriculum_id': course})
    assert response.status_code == 200, response.text
    assert {source['document_id'] for source in response.json()['sources']} == {scoped['id']}
    response = client.post('/ask', json={'question': 'oscillation', 'curriculum_id': course,
                                        'document_ids': [other['id']]})
    assert response.json()['insufficient_material']
    assert client.get('/documents', params={'curriculum_id': subject}).json()['documents'][0]['id'] == scoped['id']
    assert client.delete('/units/' + unit).status_code == 409
    assignment = '/documents/' + scoped['id'] + '/curriculum'
    assert client.put(assignment, json={'curriculum_id': None}).status_code == 200
    assert client.patch('/units/' + unit, json={'name': 'Waves'}).json()['name'] == 'Waves'
    assert client.delete('/units/' + unit).status_code == 204


def test_background_upload_status_and_duplicate(client, monkeypatch):
    original = documents.ingest
    entered = threading.Event()
    released = threading.Event()

    def blocked_ingest(*args, **kwargs):
        entered.set()
        assert released.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(documents, 'ingest', blocked_ingest)
    content = pdf('Electromagnetism studies electric and magnetic fields.')
    try:
        job = upload(client, 'lecture.pdf', content, {'background': True})
        assert job['status'] == 'queued'
        assert entered.wait(2)
        assert client.get('/uploads/' + job['id']).json()['status'] == 'processing'
        assert client.get('/documents').json() == {'documents': []}
        assert client.get('/health').json() == {'status': 'ok'}
    finally:
        released.set()
    assert wait_for_upload(client, job['id'])['status'] == 'ready'
    assert client.get('/documents').json()['documents'][0]['id'] == job['id']
    course = client.post('/courses', json={'name': 'Physics'}).json()
    duplicate = upload(client, 'duplicate.pdf', content, {'background': True, 'curriculum_id': course['id']})
    failed = wait_for_upload(client, duplicate['id'])
    assert failed['status'] == 'error' and 'Duplicate' in failed['error']
    assert failed['curriculum_id'] == course['id']
    assert client.get('/uploads').json()['uploads'] == []
    failed_upload, = client.get('/uploads?include_errors=true').json()['uploads']
    assert failed_upload['id'] == failed['id']
    assert failed_upload['error'] == failed['error']
    assert failed_upload['curriculum_id'] == course['id']
    with storage.connect() as db:
        assert db.execute('SELECT count(*) FROM uploads WHERE content IS NOT NULL').fetchone()[0] == 0


def test_upload_scope_is_backfilled_from_an_existing_queue(database):
    storage.init()
    with storage.connect() as db:
        db.execute('ALTER TABLE uploads DROP COLUMN curriculum_id')
        db.execute("INSERT INTO curriculum(id, kind, name) VALUES ('course', 'course', 'Physics')")
        db.execute("""
            INSERT INTO uploads(id, filename, content, node_id, status)
            VALUES ('upload', 'notes.pdf', ?, 'course', 'queued')
        """, (pdf('A lecture on thermodynamics.'),))
    storage.init()
    assert uploads.status('upload')['curriculum_id'] == 'course'


def test_expired_upload_claim_is_recovered_on_restart(database):
    storage.init()
    job = uploads.enqueue('recovered.pdf', pdf('A recovered lecture on thermodynamics.'), None)
    expired = uploads.claim_next()
    assert expired['id'] == job['id']
    with storage.connect() as db:
        db.execute('UPDATE uploads SET lease_until=0')
    with TestClient(app) as client:
        assert wait_for_upload(client, job['id'])['status'] == 'ready'
        assert documents.ingest(expired['filename'], pdf('Different content'), job=expired) is None
        assert len(client.get('/documents').json()['documents']) == 1


def test_office_uploads_use_heading_and_slide_boundaries(client, monkeypatch):
    monkeypatch.setenv('CHUNK_SIZE', '90')
    monkeypatch.setenv('CHUNK_OVERLAP', '15')
    word = Document()
    word.add_heading('Cell division and mitosis', 1)
    word.add_paragraph('The parent cell duplicates its chromosomes before moving them into daughter cells. ' * 2)
    word.add_heading('Photosynthesis', 1)
    word.add_paragraph('Plants use sunlight to produce carbohydrates.')
    buffer = io.BytesIO()
    word.save(buffer)
    docx = upload(client, 'lecture.docx', buffer.getvalue())

    slides = Presentation()
    for title, text in [('Newton', 'Inertia keeps bodies in their state of motion.'),
                        ('Maxwell', 'Electromagnetic waves propagate through space.')]:
        slide = slides.slides.add_slide(slides.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = text
    buffer = io.BytesIO()
    slides.save(buffer)
    pptx = upload(client, 'slides.pptx', buffer.getvalue())
    assert (docx['status'], docx['pages']) == ('ready', 2)
    assert (pptx['status'], pptx['pages']) == ('ready', 2)
    source = client.post('/ask', json={'question': 'Maxwell electromagnetic waves',
                                       'document_ids': [pptx['id']]}).json()['sources'][0]
    assert source['page'] == 2 and 'Maxwell' in source['excerpt'] and 'Newton' not in source['excerpt']

    with storage.connect() as db:
        parts = db.execute('SELECT page, text FROM chunks WHERE document_id=?', (docx['id'],)).fetchall()
    assert sum(part['page'] == 1 for part in parts) > 1
    assert all(part['text'].startswith('Cell division and mitosis') for part in parts if part['page'] == 1)
    assert [part['page'] for part in parts if 'Photosynthesis' in part['text']] == [2]


@pytest.mark.skipif(not shutil.which('tesseract'), reason='Tesseract OCR is optional outside the cloud setup')
def test_scanned_pdf_and_picture_slide_are_searchable(client):
    with fitz.open() as source:
        page = source.new_page(width=650, height=160)
        page.insert_text((30, 80), 'THERMODYNAMICS AND ENERGY', fontsize=28)
        bitmap = page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes('png')
    with fitz.open() as scanned:
        page = scanned.new_page(width=650, height=160)
        page.insert_image(page.rect, stream=bitmap)
        assert not page.get_text()
        document = upload(client, 'scan.pdf', scanned.tobytes())
    assert document['status'] == 'ready', document

    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    slide.shapes.add_picture(io.BytesIO(bitmap), Inches(1), Inches(1))
    buffer = io.BytesIO()
    slides.save(buffer)
    document = upload(client, 'picture.pptx', buffer.getvalue())
    assert document['status'] == 'ready', document

    word = Document()
    word.add_picture(io.BytesIO(bitmap))
    buffer = io.BytesIO()
    word.save(buffer)
    document = upload(client, 'picture.docx', buffer.getvalue())
    assert document['status'] == 'ready', document

    sources = retrieval.retrieve('THERMODYNAMICS AND ENERGY')
    assert {source['filename'] for source in sources} == {'scan.pdf', 'picture.pptx', 'picture.docx'}


def test_chat_and_papers_survive_restart(database):
    with TestClient(app) as client:
        upload(client, 'lecture.pdf', pdf('Photosynthesis converts sunlight into stored energy.'))
        answer = client.post('/ask', json={'question': 'photosynthesis'}).json()
        paper = client.post('/papers', json={
            'exam_type': 'mid-semester', 'duration_minutes': 30, 'total_marks': 2,
            'topics': ['photosynthesis'], 'sections': [
                {'title': 'Short questions', 'question_type': 'short', 'count': 1, 'marks_per_question': 2}
            ],
        }).json()
    with TestClient(app) as client:
        turns = client.get('/chat/history').json()['turns']
        assert turns[0]['id'] == answer['id']
        assert turns[0]['request']['question'] == 'photosynthesis'
        assert turns[0]['result']['answer'] == answer['answer']
        summary = client.get('/papers').json()['papers'][0]
        assert summary['id'] == paper['id'] and 'answer_key' not in summary
        assert client.get('/papers/' + paper['id']).json() == paper
        assert client.delete('/chat/history/' + answer['id']).status_code == 204
        assert client.delete('/papers/' + paper['id']).status_code == 204


def test_llm_retries_and_caches_only_validated_responses(client, monkeypatch):
    upload(client, 'lecture.pdf', pdf('Photosynthesis converts sunlight into stored energy.'))
    monkeypatch.setenv('LLM_PROVIDER', 'gemini')
    monkeypatch.setenv('LLM_API_KEY', 'test-only')
    calls = []
    sleeps = []

    def post(url, **kwargs):
        request = httpx.Request('POST', url)
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={'Retry-After': '2'}, request=request)
        passages = json.loads(kwargs['json']['messages'][1]['content'])['passages']
        out = {'answer': 'Collected solar energy.', 'source_ids': ['wrong' if len(calls) == 2 else passages[0]['id']]}
        return httpx.Response(200, request=request, json={'choices': [{'message': {'content': json.dumps(out)}}]})

    monkeypatch.setattr(llm.httpx, 'post', post)
    monkeypatch.setattr(llm, 'time', type('TestClock', (), {'sleep': sleeps.append}))
    query = {'question': 'photosynthesis'}
    assert client.post('/ask', json=query).status_code == 502
    first = client.post('/ask', json=query).json()
    second = client.post('/ask', json=query).json()
    assert first['answer'] == second['answer'] == 'Collected solar energy.'
    assert first['id'] != second['id']
    assert len(calls) == 3 and sleeps == [2]
