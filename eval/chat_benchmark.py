"""Compare chat with a Git revision using identical fixtures and a paced Gemini stand-in.

Run from the repository root: python -m eval.chat_benchmark --baseline REVISION
"""
import argparse
import asyncio
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import socket
from statistics import median, quantiles
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter, sleep

import pymupdf as fitz
import httpx

TOPICS = {'perovskite': 3, 'photosynthesis': 12, 'eigenvector': 21, 'quasar': 30}
FIRST = 0.055
TAIL = 0.16


def fixture():
    with fitz.open() as pdf:
        for number in range(1, 37):
            page = pdf.new_page()
            topic = next((word for word, n in TOPICS.items() if n == number), f'glossary{number}')
            for row in range(36):
                page.insert_text((35, 30 + row * 19),
                                 f'{topic} evidence marker {number} section {row}. '
                                 'Practice with terminology, definitions, variables, and supporting details.')
        return pdf.tobytes()


def worker(label, runs):
    import uvicorn
    from app import llm
    from app.main import app

    logging.getLogger().setLevel(logging.WARNING)
    observed = {}

    def fake_answer(request):
        observed['upstream'] = perf_counter()
        observed['bytes'] = len(request.content)
        observed['body'] = json.loads(request.content)
        observed['topic'] = request.headers['x-benchmark-topic']
        topic = observed['topic']
        return f'{topic.title()} is covered in the material [D1 p.{TOPICS[topic]}].'

    def check_evidence():
        topic = observed['topic']
        page = TOPICS[topic]
        parts = [part for turn in observed['body']['contents'] for part in turn['parts']]
        text = '\n'.join(part.get('text', '') for part in parts)
        pages = sum(part.get('text', '').count('[Page ') for part in parts)
        attachments = [part['inline_data'] for part in parts if 'inline_data' in part]
        for attachment in attachments:
            import base64
            blob = base64.b64decode(attachment['data'])
            with fitz.open(stream=blob, filetype='pdf') as pdf:
                text += pdf[page - 1].get_text()
                pages += len(pdf)
        return f'{topic} evidence marker {page}' in text, pages

    def candidate(text, finish=None):
        return {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': finish}]}

    def complete(url, *, headers, json, timeout):
        request = httpx.Request('POST', url, json=json, headers={'x-benchmark-topic': observed['topic']})
        answer = fake_answer(request)
        sleep(FIRST + TAIL)
        return httpx.Response(200, json=candidate(answer, 'STOP'), request=request)

    class GeminiStream(httpx.AsyncByteStream):
        def __init__(self, answer):
            self.answer = answer

        async def __aiter__(self):
            await asyncio.sleep(FIRST)
            for text, finish in ((self.answer[:16], None), (self.answer[16:], 'STOP')):
                yield f'data: {json.dumps(candidate(text, finish))}\n\n'.encode()
                if not finish:
                    await asyncio.sleep(TAIL)

    def stream(request):
        request.headers['x-benchmark-topic'] = observed['topic']
        return httpx.Response(200, stream=GeminiStream(fake_answer(request)))

    if label == 'baseline':
        llm.httpx.post = complete

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', access_log=False))
        thread = Thread(target=server.run, kwargs={'sockets': [listener]})
        thread.start()
        upstream = None
        try:
            for _ in range(300):
                if server.started:
                    break
                if not thread.is_alive():
                    raise RuntimeError('Benchmark server exited during startup')
                sleep(.01)
            if label == 'current':
                upstream = httpx.AsyncClient(transport=httpx.MockTransport(stream))
                app.state.gemini_client = upstream
            records = []
            with httpx.Client(base_url=f'http://127.0.0.1:{port}', headers={'Connection': 'close'}) as client:
                upload = client.post('/documents', files={'files': ('fixture.pdf', fixture(), 'application/pdf')})
                document = upload.json()['documents'][0]
                if document['status'] != 'ready':
                    raise RuntimeError(document)
                for i in range(runs):
                    topic = tuple(TOPICS)[i % len(TOPICS)]
                    payload = {'question': f'What is {topic}?', 'document_ids': [document['id']]}
                    observed.clear()
                    observed['topic'] = topic
                    started = perf_counter()
                    first = None
                    if label == 'baseline':
                        response = client.post('/ask', json=payload)
                        response.raise_for_status()
                        result = response.json()
                        first = perf_counter()
                    else:
                        result = None
                        with client.stream('POST', '/ask/stream', json=payload) as response:
                            response.raise_for_status()
                            kind = None
                            for line in response.iter_lines():
                                if line.startswith('event: '):
                                    kind = line[7:]
                                elif line.startswith('data: '):
                                    if kind == 'delta' and first is None:
                                        first = perf_counter()
                                    elif kind == 'done':
                                        result = json.loads(line[6:])
                                    elif kind == 'error':
                                        raise RuntimeError(line)
                        if first is None or result is None:
                            raise RuntimeError('The streaming response was incomplete')
                    finished = perf_counter()
                    grounded, pages = check_evidence()
                    if not grounded or [s['page'] for s in result['sources']] != [TOPICS[topic]]:
                        raise RuntimeError(f'Relevant evidence or citation missing for {topic}')
                    records.append({'payload_bytes': observed['bytes'], 'pages': pages,
                                    'prep_ms': 1000 * (observed['upstream'] - started),
                                    'first_visible_ms': 1000 * (first - started),
                                    'total_ms': 1000 * (finished - started)})
        finally:
            server.should_exit = True
            thread.join(5)
            if upstream:
                asyncio.run(upstream.aclose())
    return records


def summarize(records):
    warm = records[len(TOPICS):]
    return {'cold_first_request': {k: round(v, 2) for k, v in records[0].items()},
            'warm_median': {k: round(median(row[k] for row in warm), 2) for k in warm[0]},
            'warm_p95_first_visible_ms': round(quantiles([row['first_visible_ms'] for row in warm],
                                                        n=100, method='inclusive')[94], 2),
            'evidence_and_citations_passed': len(records)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, help='Git revision before the chat changes')
    parser.add_argument('--runs', type=int, default=16, help='Requests per version, including four warm-up queries')
    parser.add_argument('--text-only', action='store_true', help='Disable native PDFs for both versions')
    args = parser.parse_args()
    if args.runs < 8:
        parser.error('--runs must be at least 8')

    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix='rag-bench-') as tmp:
        baseline = Path(tmp, 'baseline')
        baseline.mkdir()
        archive = subprocess.check_output(['git', 'archive', args.baseline], cwd=root)
        with tarfile.open(fileobj=BytesIO(archive)) as snapshot:
            snapshot.extractall(baseline, filter='data')
        results = {}
        for label, checkout in (('baseline', baseline), ('current', root)):
            env = os.environ | {
                'PYTHONPATH': str(checkout), 'DATA_DIR': str(Path(tmp, label + '-data')),
                'LLM_PROVIDER': 'gemini', 'LLM_API_KEY': 'benchmark-placeholder',
                'LLM_BASE_URL': 'https://generativelanguage.googleapis.com/v1beta',
                'LLM_MODEL': 'gemini-2.5-flash', 'EMBEDDING_PROVIDER': 'hash',
                'CHAT_NATIVE_PDF': str(not args.text_only).lower(), 'CHAT_CONTEXT_CHARS': '400000',
                'CHAT_MAX_PAGES': '40', 'RETRIEVAL_TOP_K': '5', 'RETRIEVAL_MIN_SCORE': '.12',
            }
            # Import the chosen app from its own checkout, with the same benchmark driver for both.
            source = repr(str(Path(__file__).resolve()))
            code = (f"import runpy, json; mod = runpy.run_path({source}); "
                    f"print(json.dumps(mod['worker']({label!r}, {args.runs})))")
            output = subprocess.check_output([sys.executable, '-c', code], cwd=checkout, env=env, text=True)
            results[label] = summarize(json.loads(output.strip().splitlines()[-1]))
        print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
