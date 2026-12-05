import json
import fitz
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import llm

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path)); monkeypatch.setenv('EMBEDDING_PROVIDER', 'hash')
    monkeypatch.setenv('LLM_PROVIDER', 'gemini'); monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.delenv('LLM_BASE_URL', raising=False); monkeypatch.delenv('LLM_MODEL', raising=False)
    with TestClient(app, raise_server_exceptions=False) as c: yield c

NOTES = 'Photosynthesis converts light energy into chemical energy stored in glucose inside the chloroplasts of green plants every day.'
def upload(c):
    doc = fitz.open(); doc.new_page().insert_text((40, 72), NOTES); data = doc.tobytes(); doc.close()
    return c.post('/documents', files={'files': ('bio.pdf', data, 'application/pdf')}).json()['documents'][0]

def reply(obj): return {'candidates': [{'content': {'parts': [{'text': json.dumps(obj)}]}, 'finishReason': 'STOP'}]}
def mcq(stem, correct='B', **kw):
    return {'question': stem, 'options': {'A': 'one', 'B': 'two', 'C': 'three', 'D': 'four'}, 'working': 'x', 'correct_option': correct, 'explanation': 'because', 'topic': 'Light Reactions', 'source_pages': ['D1 p.1'], **kw}

def fake(calls, replies):
    def post(url, *, headers, json, timeout):
        calls.append(json); return httpx.Response(200, json=replies[min(len(calls) - 1, len(replies) - 1)], request=httpx.Request('POST', url))
    return post

def test_quiz_is_original_with_repair_and_hidden_key(client, monkeypatch):
    d = upload(client); calls = []
    copied = mcq(NOTES[:70] + ' which of these is stated?')
    monkeypatch.setattr(llm.httpx, 'post', fake(calls, [reply({'questions': [copied, mcq('Why do leaves look green?')]}), reply({'questions': [mcq('A plant is kept in green light only. What happens to its sugar production?'), mcq('Why do leaves look green?')]})]))
    r = client.post('/quizzes', json={'topic': 'photosynthesis', 'document_ids': [d['id']], 'count': 2, 'difficulty': 'hard'})
    assert r.status_code == 201 and len(calls) == 2
    assert 'copied verbatim' in json.dumps(calls[1]['contents'][-1])
    assert calls[0]['generationConfig']['responseMimeType'] == 'application/json' and 'HARD' in calls[0]['systemInstruction']['parts'][0]['text']
    q = r.json()['questions'][0]
    assert 'correct_option' not in q and 'explanation' not in q and 'working' not in q and q['sources'][0]['page'] == 1
    attempt = client.post('/quizzes/' + r.json()['id'] + '/attempts', json={'answers': {x['id']: 'B' for x in r.json()['questions']}}).json()
    assert attempt['score'] == 2 and attempt['feedback'][0]['explanation'] == 'because'

def test_quiz_from_topic_without_documents_and_error(client, monkeypatch):
    calls = []; monkeypatch.setattr(llm.httpx, 'post', fake(calls, [reply({'questions': [mcq('What is 2+2?')]})]))
    assert client.post('/quizzes', json={'topic': 'arithmetic', 'count': 1}).status_code == 201
    assert client.post('/quizzes', json={'count': 1}).status_code == 400

def test_paper_repairs_difficulty_and_returns_model_answers(client, monkeypatch):
    d = upload(client); calls = []
    def q(t, typ, marks, diff, **kw): return {'question': t, 'question_type': typ, 'marks': marks, 'topic': 'Energy', 'difficulty': diff, 'options': None, 'answer': '(1) idea (1) result', 'explanation': '', 'source_pages': [], **kw}
    mc = q('Which pigment absorbs red light best?', 'mcq', 1, 'easy', options={'A': 'a', 'B': 'b', 'C': 'c', 'D': 'd'}, answer='C', explanation='chlorophyll')
    bad = {'sections': [{'questions': [mc]}, {'questions': [q('Explain why night-time stops glucose production in leaves.', 'short', 3, 'easy')]}]}
    good = {'sections': [{'questions': [mc]}, {'questions': [q('Explain why night-time stops glucose production in leaves.', 'short', 3, 'hard')]}]}
    monkeypatch.setattr(llm.httpx, 'post', fake(calls, [reply(bad), reply(good)]))
    r = client.post('/papers', json={'exam_type': 'mid-semester', 'document_ids': [d['id']], 'topics': ['energy'], 'duration_minutes': 30, 'total_marks': 4, 'difficulty_distribution': {'easy': 1, 'hard': 1}, 'sections': [{'title': 'A', 'question_type': 'mcq', 'count': 1, 'marks_per_question': 1}, {'title': 'B', 'question_type': 'short', 'count': 1, 'marks_per_question': 3}]})
    assert r.status_code == 200 and len(calls) == 2
    keys = r.json()['answer_key']['answers']
    assert keys[0]['answer'] == 'C' and keys[0]['explanation'] == 'chlorophyll' and keys[1]['answer'].startswith('(1)')
