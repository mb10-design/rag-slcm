"""Streaming chat recovery: Gemini 503 -> Groq text fallback, friendly errors, partial-answer retry."""
import json
import logging

import fitz
import httpx
import pytest
from fastapi.testclient import TestClient

from app import generation, llm
from app.main import UNAVAILABLE, app

GEMINI_KEY, GROQ_KEY = 'gemini-secret-key', 'groq-secret-key'


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key, value in {'DATA_DIR': str(tmp_path), 'EMBEDDING_PROVIDER': 'hash', 'LLM_PROVIDER': 'hybrid',
                       'GEMINI_API_KEY': GEMINI_KEY, 'GROQ_API_KEY': GROQ_KEY,
                       'APP_REQUESTS_PER_MINUTE': '0', 'APP_GLOBAL_REQUESTS_PER_MINUTE': '0'}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(llm, '_backoff', lambda exc: 0)
    monkeypatch.setattr(llm, '_breaker', {})
    with TestClient(app) as client:
        yield client


def upload(client, name, pages):
    with fitz.open() as doc:
        for text in pages:
            page = doc.new_page()
            if text is None:
                pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 15, 15), False)
                pixmap.clear_with(90)
                page.insert_image(fitz.Rect(30, 30, 300, 300), pixmap=pixmap)
            else:
                page.insert_text((40, 50), text)
        payload = doc.tobytes()
    result = client.post('/documents', files={'files': (name, payload, 'application/pdf')}).json()['documents'][0]
    assert result['status'] == 'ready', result
    return result['id']


class Body(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


def gemini_chunk(text, reason=None):
    candidate = {'content': {'parts': [{'text': text}]}}
    if reason:
        candidate['finishReason'] = reason
    return ('data: ' + json.dumps({'candidates': [candidate]}) + '\r\n\r\n').encode()


def groq_body(text):
    def frame(delta, finish):
        return ('data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}]}) + '\n\n').encode()
    return Body(frame({'content': text}, None), frame({}, 'stop'), b'data: [DONE]\n\n')


def upstream(monkeypatch, calls, gemini=(), groq=()):
    """Scripted providers: an int is an HTTP status, a Body is a 200 stream. Records (provider, request body)."""
    queues = {'gemini': list(gemini), 'groq': list(groq)}

    def handler(request):
        name = 'groq' if request.url.host == 'api.groq.com' else 'gemini'
        calls.append((name, json.loads(request.content)))
        assert queues[name], f'unexpected extra {name} call'
        scripted = queues[name].pop(0)
        return httpx.Response(scripted) if isinstance(scripted, int) else httpx.Response(200, stream=scripted)

    monkeypatch.setattr(app.state, 'gemini_client', httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def events(response):
    assert response.status_code == 200
    return [(event.removeprefix('event: '), json.loads(data.removeprefix('data: ')))
            for frame in response.text.strip().split('\n\n') if frame.startswith('event:')
            for event, data in [frame.split('\n', 1)]]


PAGES = ['Definitions', 'A plain page', 'Figure 1. A leaf cross section', 'Index']


def test_gemini_models_unavailable_then_groq_text_fallback(client, monkeypatch, caplog):
    doc_id = upload(client, 'visual.pdf', PAGES)
    history = [{'role': 'user', 'text': 'EARLIER-QUESTION'}, {'role': 'assistant', 'text': 'EARLIER-ANSWER'}]
    calls = []
    upstream(monkeypatch, calls, gemini=[503] * 4, groq=[groq_body('Leaf cross section [D1 p.3]')])
    with caplog.at_level(logging.INFO):
        result = events(client.post('/ask/stream', json={
            'question': 'Explain the diagram on page 3', 'document_ids': [doc_id],
            'history': history, 'style': 'detailed'}))
    kinds = [kind for kind, _ in result]
    assert 'error' not in kinds and kinds[-1] == 'done'
    assert 'status' in kinds and kinds.index('status') < kinds.index('delta')
    assert [name for name, _ in calls] == ['gemini'] * 4 + ['groq']  # both Gemini models, one retry, then one Groq call
    groq = calls[-1][1]
    raw = json.dumps(groq)
    assert 'inline_data' not in raw and 'application/pdf' not in raw  # no PDF bytes reach Groq
    messages = groq['messages']
    assert messages[0]['content'] == generation.SYSTEM_PROMPT.format(style=generation.STYLES['detailed'])
    assert 'EARLIER-QUESTION' in raw and 'EARLIER-ANSWER' in raw
    assert 'Explain the diagram on page 3' in messages[-1]['content']  # the question itself is preserved
    assert '[Page 3]' in raw  # original page numbers survive in the text context
    done = result[-1][1]
    assert done['sources'][0]['page'] == 3 and done['answer'].startswith('Leaf cross section')
    # each provider attempt is logged; secrets, prompts and document text are not
    assert caplog.text.count('provider_attempt') == 5 and 'provider=groq' in caplog.text and 'status=503' in caplog.text
    for secret in (GEMINI_KEY, GROQ_KEY, 'EARLIER-QUESTION', 'leaf cross section'):
        assert secret not in caplog.text


def test_all_providers_failing_shows_friendly_retryable_error(client, monkeypatch, caplog):
    doc_id = upload(client, 'visual.pdf', PAGES)
    calls = []
    upstream(monkeypatch, calls, gemini=[503] * 4, groq=[503])
    with caplog.at_level(logging.INFO):
        result = events(client.post('/ask/stream', json={'question': 'Explain the diagram on page 3', 'document_ids': [doc_id]}))
    kind, payload = result[-1]
    assert kind == 'error' and 'delta' not in [k for k, _ in result]
    assert payload == {'message': UNAVAILABLE, 'retryable': True, 'partial': False}
    assert [name for name, _ in calls] == ['gemini'] * 4 + ['groq']  # bounded: no further attempts
    assert not any(word in json.dumps(result) for word in ('503', 'Gemini', 'Groq', 'HTTP'))
    assert 'status=503' in caplog.text and 'provider=gemini' in caplog.text  # details stay in server logs


def test_visual_only_request_does_not_use_text_fallback(client, monkeypatch):
    doc_id = upload(client, 'scan.pdf', ['Some typed notes', None])  # page 2 is an image with no extractable text
    calls = []
    upstream(monkeypatch, calls, gemini=[503] * 4, groq=[groq_body('guess')])
    result = events(client.post('/ask/stream', json={'question': 'Explain page 2', 'document_ids': [doc_id]}))
    assert [name for name, _ in calls] == ['gemini'] * 4  # Groq never sees a request it cannot answer
    assert result[-1] == ('error', {'message': UNAVAILABLE, 'retryable': True, 'partial': False})


def test_failure_after_partial_text_keeps_partial_and_retry_returns_clean_answer(client, monkeypatch):
    monkeypatch.setenv('LLM_PROVIDER', 'gemini')
    monkeypatch.setenv('LLM_API_KEY', GEMINI_KEY)
    doc_id = upload(client, 'notes.pdf', ['Chlorophyll absorbs sunlight.'])
    request = {'question': 'What does chlorophyll do?', 'document_ids': [doc_id]}
    calls = []
    upstream(monkeypatch, calls,
             gemini=[Body(gemini_chunk('Chlorophyll abs')),  # stream ends mid-answer, no STOP
                     Body(gemini_chunk('Chlorophyll absorbs sunlight [D1 p.1]', 'STOP'))],
             groq=[])
    first = events(client.post('/ask/stream', json=request))
    assert [k for k, _ in first] == ['delta', 'error']
    assert first[0][1]['text'] == 'Chlorophyll abs'
    assert first[1][1] == {'message': UNAVAILABLE, 'retryable': True, 'partial': True}
    assert [name for name, _ in calls] == ['gemini']  # no automatic retry or fallback after text was shown
    second = events(client.post('/ask/stream', json=request))  # what the Retry button re-sends
    assert [k for k, _ in second][-1] == 'done'
    streamed = ''.join(p['text'] for k, p in second if k == 'delta')
    assert streamed == 'Chlorophyll absorbs sunlight [D1 p.1]'
    assert 'Chlorophyll absChlorophyll' not in streamed  # nothing from the failed attempt leaks into the retry
    assert calls[1][1] == calls[0][1]  # identical provider request: same question, history, documents, style
