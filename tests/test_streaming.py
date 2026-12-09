import asyncio
import base64
import json
import logging

import fitz
import httpx
import pytest
from fastapi.testclient import TestClient

from app import chat_context, llm
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('EMBEDDING_PROVIDER', 'hash')
    monkeypatch.setenv('LLM_PROVIDER', 'gemini')
    monkeypatch.setenv('LLM_API_KEY', 'fixture-key')
    monkeypatch.delenv('LLM_BASE_URL', raising=False)
    monkeypatch.delenv('LLM_MODEL', raising=False)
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


def message(text='', *, thought=False, reason=None):
    candidate = {'content': {'parts': [{'text': text, 'thought': thought}]}}
    if reason:
        candidate['finishReason'] = reason
    return ('data: ' + json.dumps({'candidates': [candidate]}, ensure_ascii=False) + '\r\n\r\n').encode()


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


def transport(calls, *responses):
    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert request.url.path.endswith(':streamGenerateContent')
        assert request.url.params['alt'] == 'sse'
        assert request.headers['x-goog-api-key'] == 'fixture-key'
        response = responses[len(calls) - 1]
        return httpx.Response(response) if isinstance(response, int) else httpx.Response(200, stream=response)
    return httpx.MockTransport(handler)


def mock_upstream(monkeypatch, calls, *responses):
    upstream = httpx.AsyncClient(transport=transport(calls, *responses))
    monkeypatch.setattr(app.state, 'gemini_client', upstream)
    return upstream


def events(response):
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/event-stream')
    assert 'no-transform' in response.headers['cache-control']
    return [(event.removeprefix('event: '), json.loads(data.removeprefix('data: ')))
            for frame in response.text.strip().split('\n\n')
            if frame.startswith('event:') for event, data in [frame.split('\n', 1)]]


def test_stream_reaches_asgi_before_provider_finishes(client, caplog):
    async def check():
        first_sent = asyncio.Event()
        raw = message('Énergie $x=2$ [D1')
        split = raw.index('É'.encode()) + 1

        class Gated(Chunks):
            async def __aiter__(self):
                yield message('private reasoning', thought=True)
                yield raw[:split]
                yield raw[split:]
                await asyncio.wait_for(first_sent.wait(), timeout=2)
                yield message(' p.2]', reason='STOP')

        call = Gated([])
        calls = []
        async with httpx.AsyncClient(transport=transport(calls, call)) as upstream:
            app.state.gemini_client = upstream
            sent = []
            received = False

            async def recv():
                nonlocal received
                if received:
                    await asyncio.Future()
                received = True
                return {'type': 'http.request', 'body': json.dumps({
                    'question': 'What is chlorophyll?', 'document_ids': [doc_id],
                }).encode()}

            async def send(msg):
                if msg['type'] == 'http.response.body':
                    body = msg.get('body', b'').decode()
                    sent.append(body)
                    if 'event: delta' in body:
                        first_sent.set()

            scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'}, 'http_version': '1.1',
                     'method': 'POST', 'scheme': 'http', 'path': '/ask/stream', 'root_path': '',
                     'query_string': b'', 'headers': [(b'content-type', b'application/json')],
                     'client': ('127.0.0.1', 10000), 'server': ('127.0.0.1', 8000)}
            await app(scope, recv, send)

        assert call.closed and len(calls) == 1
        assert 'private reasoning' not in ''.join(sent)
        assert 'Énergie $x=2$ [p.2]' in ''.join(sent)
        assert 'event: done' in ''.join(sent)
        body = calls[0]
        assert body['generationConfig']['thinkingConfig'] == {'thinkingBudget': 0}
        prompt = body['contents'][0]['parts'][-1]['text']
        assert '[Page 2]' in prompt and '[Page 1]' not in prompt
        assert all('inline_data' not in part for part in body['contents'][0]['parts'])

    doc_id = upload(client, 'mixed.pdf', ['Actuarial valuation assesses pension liabilities.', 'Chlorophyll absorbs sunlight.'])
    with caplog.at_level(logging.INFO, logger='app.generation'):
        asyncio.run(check())
    assert all(metric in caplog.text for metric in ('retrieval_ms=', 'context_ms=', 'gemini_ttft_ms=', 'generation_ms='))
    assert 'gemini_ttft_ms=unavailable' not in caplog.text


def test_visual_pdf_slice_keeps_original_page_numbers(client, monkeypatch):
    doc_id = upload(client, 'visual.pdf', ['Definitions', 'A plain page', 'Figure 1. A leaf cross section', 'Index'])
    calls = []
    mock_upstream(monkeypatch, calls, Chunks([message('Leaf cross section [D1 p.3]', reason='STOP')]))
    response = events(client.post('/ask/stream', json={'question': 'Explain the diagram on page 3', 'document_ids': [doc_id]}))
    assert [name for name, _ in response] == ['delta', 'done']
    parts = calls[0]['contents'][0]['parts']
    assert 'Original PDF page numbers in attachment order: 3.' in parts[0]['text']
    with fitz.open(stream=base64.b64decode(parts[1]['inline_data']['data']), filetype='pdf') as pdf:
        assert len(pdf) == 1 and 'leaf cross section' in pdf[0].get_text()
    result = response[-1][1]
    assert result['mode'] == 'pdf-pages' and result['sources'][0]['page'] == 3


def test_image_only_scan_has_native_page_citation(client, monkeypatch):
    doc_id = upload(client, 'scan.pdf', [None, None])
    calls = []
    mock_upstream(monkeypatch, calls, Chunks([message('The notes show a sketch [D1 p.2]', reason='STOP')]))
    result = events(client.post('/ask/stream', json={'question': 'Explain page 2', 'document_ids': [doc_id]}))[-1][1]
    assert result['sources'][0]['page'] == 2
    with fitz.open(stream=base64.b64decode(calls[0]['contents'][0]['parts'][1]['inline_data']['data']), filetype='pdf') as pdf:
        assert len(pdf) == 1 and pdf[0].get_images()


@pytest.mark.parametrize('failure,attempts,expected', [
    (413, 2, 'done'), (429, 2, 'done'), (401, 1, 'error'), (503, 2, 'done'),  # 429/503 get one retry after a short wait
])
def test_controlled_attachment_fallback(client, monkeypatch, failure, attempts, expected):
    from app import llm; monkeypatch.setattr(llm, '_backoff', lambda exc: 0)
    doc_id = upload(client, 'notes.pdf', ['Read all the notes'])
    calls = []
    mock_upstream(monkeypatch, calls, failure, Chunks([message('Read them all.', reason='STOP')]))
    result = events(client.post('/ask/stream', json={'question': 'summarize', 'full_document': True, 'document_ids': [doc_id]}))
    assert result[-1][0] == expected and len(calls) == attempts
    if failure == 413:
        assert '[Page 1]' in calls[1]['contents'][0]['parts'][0]['text']
        assert result[-1][1]['mode'] == 'full'


def test_partial_reply_ends_with_error_without_retry(client, monkeypatch):
    doc_id = upload(client, 'notes.pdf', ['Read all the notes'])
    broken = Chunks([message('Partial answer')])
    calls = []
    mock_upstream(monkeypatch, calls, broken)
    result = events(client.post('/ask/stream', json={'question': 'summarize the entire pdf', 'document_ids': [doc_id]}))
    assert len(calls) == 1 and broken.closed
    assert [kind for kind, _ in result] == ['delta', 'error']
    assert result[0][1]['text'] == 'Partial answer'


def test_retrieval_cache_scoping_and_invalidation(client):
    one = upload(client, 'one.pdf', ['Quasars contain energetic accretion disks.'])
    two = upload(client, 'two.pdf', ['Fermentation produces lactic acid.'])
    query = 'What are quasars?'
    cache_before = chat_context.rank.cache_info().hits
    for _ in range(2):
        result = chat_context.prepare(query, [one], '', False)
        assert result.selection == {one: {1}}
    assert chat_context.rank.cache_info().hits == cache_before + 1
    assert chat_context.prepare(query, [two], '', False).selection == {}
    assert client.delete('/documents/' + one).status_code == 200
    assert chat_context.prepare(query, None, '', False).selection == {}
    three = upload(client, 'three.pdf', ['Quasars are luminous galactic nuclei.'])
    assert chat_context.prepare(query, None, '', False).selection == {three: {1}}


def test_followup_uses_history_anchor_and_limits_payload(client, monkeypatch):
    doc_id = upload(client, 'math.pdf', ['Vectors have magnitude.', 'The eigenvector equation is Av = λv.'])
    calls = []
    mock_upstream(monkeypatch, calls, Chunks([message('Still page 2 [D1 p.2]', reason='STOP')]))
    old = 'earlier concept ' * 500
    recent = 'The eigenvector equation means scaling a vector. [p.2]'
    history = [{'role': role, 'text': text} for role, text in (
        ('user', old), ('assistant', old), ('user', 'Explain eigenvectors.'), ('assistant', recent),
    )]
    result = events(client.post('/ask/stream', json={'question': 'Explain that again.', 'history': history,
                                                     'document_ids': [doc_id], 'style': 'detailed'}))
    contents = calls[0]['contents']
    assert result[-1][1]['sources'][0]['page'] == 2
    assert any(recent in part['text'] for turn in contents for part in turn['parts'] if 'text' in part)
    assert len(json.dumps(contents)) < 5000
    assert 'Selected explanation style: Detailed.' in calls[0]['systemInstruction']['parts'][0]['text']


def test_thinking_increases_with_complexity():
    flash = 'gemini-2.5-flash'
    assert llm.thinking_config(flash, 'complex')['thinkingBudget'] > llm.thinking_config(flash, 'medium')['thinkingBudget'] > 0
    assert llm.thinking_config('gemini-2.5-pro', 'simple')['thinkingBudget'] >= 128
    assert llm.thinking_config('gemini-3-pro-preview', 'complex') == {'thinkingLevel': 'HIGH'}
    assert llm.thinking_config('gemini-2.0-flash', 'simple') == {}


def test_browser_disconnect_closes_pending_provider_stream(client, monkeypatch):
    async def simulate():
        provider_started = asyncio.Event()
        disconnect = asyncio.Event()

        class Waiting(Chunks):
            async def __aiter__(self):
                provider_started.set()
                await asyncio.Future()
                yield b''

        response = Waiting([])
        calls = []
        async with httpx.AsyncClient(transport=transport(calls, response)) as upstream:
            monkeypatch.setattr(app.state, 'gemini_client', upstream)
            received = False

            async def recv():
                nonlocal received
                if not received:
                    received = True
                    return {'type': 'http.request', 'body': b'{"question":"What is a matrix?"}'}
                await disconnect.wait()
                return {'type': 'http.disconnect'}

            async def send(message):
                pass

            scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.3'}, 'http_version': '1.1',
                     'method': 'POST', 'scheme': 'http', 'path': '/ask/stream', 'root_path': '',
                     'query_string': b'', 'headers': [(b'content-type', b'application/json')],
                     'client': ('127.0.0.1', 10000), 'server': ('127.0.0.1', 8000)}
            task = asyncio.create_task(app(scope, recv, send))
            await asyncio.wait_for(provider_started.wait(), 2)
            disconnect.set()
            await asyncio.wait_for(task, 2)
            assert response.closed and len(calls) == 1

    asyncio.run(simulate())


def test_hybrid_retrieval_preserves_semantic_matches_without_keyword_overlap(client, monkeypatch):
    from app import documents

    def semantic_model(texts):
        return [[1.0, 0.0] if 'felines' in text.lower() or 'cats' in text.lower() else [0.0, 1.0] for text in texts]

    monkeypatch.setattr(documents, 'embed', semantic_model)
    monkeypatch.setattr(chat_context, 'embed', semantic_model)
    doc_id = upload(client, 'species.pdf', ['Lemons are citrus fruits.', 'Felines have retractable claws.'])
    result = chat_context.prepare('Tell me about cats', [doc_id], '', False)
    assert result.selection == {doc_id: {2}}
