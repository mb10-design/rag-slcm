import base64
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

def pdf():
    doc = fitz.open()
    for text in ['Exercise 1. Solve 2x + 3 = 7 for x.', 'Mitosis divides a cell into two daughter cells.']:
        page = doc.new_page(); page.insert_text((72, 72), text)
    data = doc.tobytes(); doc.close(); return data

def upload(c):
    return c.post('/documents', files={'files': ('worksheet.pdf', pdf(), 'application/pdf')}).json()['documents'][0]

def gemini_reply(text):
    return {'candidates': [{'content': {'parts': [{'text': 'hidden thinking', 'thought': True}, {'text': text}]}, 'finishReason': 'STOP'}]}

def fake_post(calls, replies):
    def post(url, *, headers, json, timeout):
        calls.append((url, headers, json)); r = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(r, int): return httpx.Response(r, json={'error': {'message': 'boom'}}, request=httpx.Request('POST', url))
        return httpx.Response(200, json=r, request=httpx.Request('POST', url))
    return post

def test_whole_pdf_sent_natively_and_solved(client, monkeypatch):
    d = upload(client); calls = []
    monkeypatch.setattr(llm.httpx, 'post', fake_post(calls, [gemini_reply('**Q1.** $2x+3=7 \\Rightarrow x=2$ [D1 p.1]')]))
    r = client.post('/ask', json={'question': 'solve the questions in the pdf', 'document_ids': [d['id']]}).json()
    url, headers, body = calls[0]
    assert url == 'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent'
    assert headers['x-goog-api-key'] == 'test-key'
    parts = body['contents'][0]['parts']
    assert base64.b64decode(parts[1]['inline_data']['data']).startswith(b'%PDF')
    assert 'NOT a limit' in body['systemInstruction']['parts'][0]['text']
    assert r['answer'] == '**Q1.** $2x+3=7 \\Rightarrow x=2$ [p.1]' and r['mode'] == 'pdf' and not r['insufficient_material']
    assert r['sources'][0]['page'] == 1 and 'Solve 2x' in r['sources'][0]['excerpt']

def test_falls_back_to_extracted_text_with_history(client, monkeypatch):
    d = upload(client); calls = []
    monkeypatch.setattr(llm.httpx, 'post', fake_post(calls, [400, gemini_reply('x = 2 [D1 p.1]')]))
    history = [{'role': 'user', 'text': 'hi'}, {'role': 'assistant', 'text': 'hello'}]
    r = client.post('/ask', json={'question': 'now solve exercise 1', 'history': history, 'document_ids': [d['id']]}).json()
    assert r['mode'] == 'full' and r['sources'][0]['page'] == 1
    contents = calls[1][2]['contents']
    assert [c['role'] for c in contents] == ['user', 'model', 'user']
    assert '<document id="D1"' in contents[0]['parts'][0]['text'] and 'Exercise 1' in contents[0]['parts'][0]['text'] and 'hi' in contents[0]['parts'][0]['text']
    assert contents[2]['parts'][0]['text'] == 'now solve exercise 1'

def test_general_chat_without_documents(client, monkeypatch):
    calls = []; monkeypatch.setattr(llm.httpx, 'post', fake_post(calls, [gemini_reply('Paris')]))
    r = client.post('/ask', json={'question': 'capital of France?'}).json()
    assert r['answer'] == 'Paris' and r['mode'] == 'general' and r['sources'] == [] and not r['insufficient_material']

def test_explanation_style_switches_on_followups(client, monkeypatch):
    calls = []
    monkeypatch.setattr(llm.httpx, 'post', fake_post(calls, [gemini_reply('Example reply')]))
    document = upload(client)
    history = [
        {'role': 'user', 'text': 'Solve the exercise.'},
        {'role': 'assistant', 'text': 'x = 2.'},
    ]
    styles = {
        'simple': ('Simple & clear', 'essential steps'),
        'detailed': ('Detailed', 'Start with the intuition'),
        'exam-oriented': ('Exam-oriented', 'model exam answer'),
    }

    for style, (label, instruction) in styles.items():
        response = client.post('/ask', json={
            'question': 'Explain that again.',
            'document_ids': [document['id']],
            'history': history,
            'style': style,
        })
        assert response.status_code == 200
        body = calls[-1][2]
        system_prompt = body['systemInstruction']['parts'][0]['text']
        assert f'Selected explanation style: {label}.' in system_prompt
        assert instruction in system_prompt
        assert 'even if they used a different style' in system_prompt
        assert body['contents'][1]['parts'][0]['text'] == 'x = 2.'

def test_large_documents_use_relevant_pages(client, monkeypatch):
    d = upload(client); calls = []
    monkeypatch.setenv('CHAT_CONTEXT_CHARS', '60'); monkeypatch.setenv('CHAT_MAX_PAGES', '1')
    monkeypatch.setattr(llm.httpx, 'post', fake_post(calls, [gemini_reply('Cells split [D1 p.2]')]))
    r = client.post('/ask', json={'question': 'how does mitosis divide a cell?', 'document_ids': [d['id']]}).json()
    text = calls[0][2]['contents'][0]['parts'][0]['text']
    assert r['mode'] == 'pages' and '[Page 2]' in text and '[Page 1]' not in text
    client.post('/ask', json={'question': 'explain page 1', 'document_ids': [d['id']]})
    assert '[Page 1]' in calls[1][2]['contents'][0]['parts'][0]['text']

def test_provider_errors_are_explained(client, monkeypatch):
    monkeypatch.setattr(llm.httpx, 'post', fake_post([], [429]))
    r = client.post('/ask', json={'question': 'hello'})
    assert r.status_code == 502 and 'HTTP 429' in r.json()['error']['message'] and 'test-key' not in r.text
