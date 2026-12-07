import json
from contextlib import contextmanager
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
    monkeypatch.setattr(llm, 'post', fake(calls, [reply({'questions': [copied, mcq('Why do leaves look green?')]}), reply({'questions': [mcq('A plant is kept in green light only. What happens to its sugar production?'), mcq('Why do leaves look green?')]})]))
    r = client.post('/quizzes', json={'topic': 'photosynthesis', 'document_ids': [d['id']], 'count': 2, 'difficulty': 'hard'})
    assert r.status_code == 201 and len(calls) == 2
    assert 'copied verbatim' in json.dumps(calls[1]['contents'][-1])
    assert calls[0]['generationConfig']['responseMimeType'] == 'application/json' and 'HARD' in calls[0]['systemInstruction']['parts'][0]['text']
    q = r.json()['questions'][0]
    assert 'correct_option' not in q and 'explanation' not in q and 'working' not in q and q['sources'][0]['page'] == 1
    attempt = client.post('/quizzes/' + r.json()['id'] + '/attempts', json={'answers': {x['id']: 'B' for x in r.json()['questions']}}).json()
    assert attempt['score'] == 2 and attempt['feedback'][0]['explanation'] == 'because'

def test_quiz_from_topic_without_documents_and_error(client, monkeypatch):
    calls = []; monkeypatch.setattr(llm, 'post', fake(calls, [reply({'questions': [mcq('What is 2+2?')]})]))
    assert client.post('/quizzes', json={'topic': 'arithmetic', 'count': 1}).status_code == 201
    assert client.post('/quizzes', json={'count': 1}).status_code == 400

def fake_stream(calls, replies):
    @contextmanager
    def post(url, *, headers, json, timeout, params):
        import json as json_module
        assert url.endswith(':streamGenerateContent') and params == {'alt': 'sse'}
        calls.append(json)
        response = replies[len(calls) - 1]
        request = httpx.Request('POST', url)
        if isinstance(response, tuple):
            status, response_headers = response
            yield httpx.Response(status, headers=response_headers, request=request)
            return
        candidate = response['candidates'][0]
        output = candidate['content']['parts'][0]['text']
        midpoint = len(output) // 2
        first = {'candidates': [{'content': {'parts': [{'text': output[:midpoint]}]}}]}
        last = {'candidates': [{'content': {'parts': [{'text': output[midpoint:]}]}, 'finishReason': 'STOP'}]}
        body = ''.join(f'data: {json_module.dumps(frame)}\r\n\r\n' for frame in (first, last))
        yield httpx.Response(200, text=body, request=request)
    return post


def test_paper_repairs_difficulty_and_returns_model_answers(client, monkeypatch):
    d = upload(client); calls = []
    def q(t, typ, marks, diff, **kw): return {'question': t, 'question_type': typ, 'marks': marks, 'topic': 'Energy', 'difficulty': diff, 'options': None, 'answer': '(1) idea (1) result', 'explanation': '', 'source_pages': [], **kw}
    mc = q('Which pigment absorbs red light best?', 'mcq', 1, 'easy', options={'A': 'a', 'B': 'b', 'C': 'c', 'D': 'd'}, answer='C', explanation='chlorophyll')
    bad = {'sections': [{'questions': [mc]}, {'questions': [q('Explain why night-time stops glucose production in leaves.', 'short', 3, 'easy')]}]}
    good = {'sections': [{'questions': [q('Explain why night-time stops glucose production in leaves.', 'short', 3, 'hard')]}]}
    monkeypatch.setattr(llm, 'stream_post', fake_stream(calls, [reply(bad), reply(good)]))
    r = client.post('/papers', json={'exam_type': 'mid-semester', 'document_ids': [d['id']], 'topics': ['energy'], 'duration_minutes': 30, 'total_marks': 4, 'difficulty_distribution': {'easy': 1, 'hard': 1}, 'sections': [{'title': 'A', 'question_type': 'mcq', 'count': 1, 'marks_per_question': 1}, {'title': 'B', 'question_type': 'short', 'count': 1, 'marks_per_question': 3}]})
    assert r.status_code == 200 and len(calls) == 2
    repair = calls[1]['contents'][-1]['parts'][-1]['text']
    assert 'Section 2 "B": 1 x short' in repair and 'Section 1 "A":' not in repair
    assert len(calls[1]['contents']) == 1
    keys = r.json()['answer_key']['answers']
    assert keys[0]['answer'] == 'C' and keys[0]['explanation'] == 'chlorophyll' and keys[1]['answer'].startswith('(1)')


def test_paper_uses_topic_evidence_and_broad_coverage_without_plain_pdf(client, monkeypatch):
    with fitz.open() as pdf:
        for page in range(1, 61):
            text = {2: 'Photosynthesis uses sunlight to produce sugar.',
                    59: 'Mitosis creates genetically identical daughter cells.'}.get(page, f'Glossary entry {page} for course review.')
            pdf.new_page().insert_text((40, 72), text)
        data = pdf.tobytes()
    d = client.post('/documents', files={'files': ('syllabus.pdf', data, 'application/pdf')}).json()['documents'][0]
    calls = []
    mock_questions = [
        {'question': 'Why might a plant produce less sugar in winter?', 'topic': 'Photosynthesis', 'difficulty': 'medium',
         'answer': 'Shorter days decrease available light (2).', 'source_pages': ['D1 p.2']},
        {'question': 'Predict what happens to chromosome count after one cell division.', 'topic': 'Mitosis', 'difficulty': 'medium',
         'answer': 'The daughter cells retain the same chromosome count (2).', 'source_pages': ['D1 p.59']},
    ]
    monkeypatch.setattr(llm, 'stream_post', fake_stream(calls, [reply({'sections': [{'questions': mock_questions}]})]))
    response = client.post('/papers', json={
        'exam_type': 'end-semester', 'document_ids': [d['id']], 'topics': ['photosynthesis', 'mitosis'],
        'duration_minutes': 15, 'total_marks': 4,
        'sections': [{'title': 'Short answers', 'question_type': 'short', 'count': 2, 'marks_per_question': 2}],
    })
    assert response.status_code == 200 and len(calls) == 1
    parts = calls[0]['contents'][0]['parts']
    assert all('inline_data' not in part for part in parts)
    prompt = parts[0]['text']
    assert '[Page 2]' in prompt and '[Page 59]' in prompt and '[Page 30]' in prompt
    assert prompt.count('[Page ') == 30
    assert calls[0]['generationConfig']['thinkingConfig'] == {'thinkingBudget': 1024}
    paper = response.json()
    assert [[ref['page'] for ref in q['sources']] for q in paper['sections'][0]['questions']] == [[2], [59]]
    assert len(paper['answer_key']['answers']) == 2


@pytest.mark.parametrize('status,headers,expected_calls,expected_status', [
    (503, {'Retry-After': '0'}, 2, 200),
    (503, {'Retry-After': '60'}, 1, 502),
    (429, {}, 1, 502),
])
def test_paper_only_retries_quick_unavailable_errors(client, monkeypatch, status, headers, expected_calls, expected_status):
    from app import tutor

    calls = []
    question = {'question': 'Which value represents one-half?', 'topic': 'Fractions', 'difficulty': 'easy',
                'answer': 'B', 'options': {'A': '0.1', 'B': '0.5', 'C': '0.2', 'D': '0.3'}}
    monkeypatch.setattr(tutor, 'sleep', lambda _: None)
    monkeypatch.setattr(llm, 'stream_post', fake_stream(calls, [(status, headers), reply({'sections': [{'questions': [question]}]})]))
    result = client.post('/papers', json={
        'exam_type': 'mid-semester', 'topics': ['fractions'], 'duration_minutes': 10, 'total_marks': 1,
        'sections': [{'title': 'A', 'question_type': 'mcq', 'count': 1, 'marks_per_question': 1}],
    })
    assert result.status_code == expected_status and len(calls) == expected_calls
    if expected_status == 502:
        assert result.json()['error']['code'] == 'provider_error'
        assert f'HTTP {status}' in result.json()['error']['message']


def test_paper_reads_selected_scan_and_keeps_original_citation(client, monkeypatch):
    import base64

    with fitz.open() as pdf:
        pdf.new_page().insert_text((40, 72), 'Plant reproduction and growth.')
        page = pdf.new_page()
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 12, 12), False)
        pixmap.clear_with(90)
        page.insert_image(fitz.Rect(50, 50, 400, 400), pixmap=pixmap)
        blob = pdf.tobytes()
    doc = client.post('/documents', files={'files': ('plant.pdf', blob, 'application/pdf')}).json()['documents'][0]
    calls = []
    question = {'question': 'Predict how this leaf shape changes the rate of water loss.',
                'topic': 'Leaf Surface Area', 'difficulty': 'medium',
                'answer': 'Greater surface area increases exposed area and may increase water loss (2).',
                'source_pages': ['D1 p.2']}
    monkeypatch.setattr(llm, 'stream_post', fake_stream(calls, [reply({'sections': [{'questions': [question]}]})]))
    result = client.post('/papers', json={
        'exam_type': 'mid-semester', 'document_ids': [doc['id']], 'duration_minutes': 10, 'total_marks': 2,
        'sections': [{'title': 'A', 'question_type': 'short', 'count': 1, 'marks_per_question': 2}],
    })
    assert result.status_code == 200 and len(calls) == 1
    parts = calls[0]['contents'][0]['parts']
    assert 'attachment order: 2.' in parts[0]['text']
    with fitz.open(stream=base64.b64decode(parts[1]['inline_data']['data']), filetype='pdf') as attached:
        assert len(attached) == 1 and attached[0].get_images()
    assert result.json()['answer_key']['answers'][0]['sources'][0]['page'] == 2
