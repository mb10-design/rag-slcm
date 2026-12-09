import asyncio
import json
import logging
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path

import httpx
from anyio import CancelScope
from fastapi import FastAPI, File, UploadFile, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from . import chat_context, documents, generation, llm, scoring, storage
from .config import settings
from .llm import ProviderError
from .schemas import Ask, QuizRequest, Answers, PaperRequest, FollowUp

logging.basicConfig(level=logging.INFO)
log=logging.getLogger(__name__)
@asynccontextmanager
async def lifespan(app):
    storage.init()
    llm.sync_client()
    try:
        async with httpx.AsyncClient(limits=llm.LIMITS) as client:
            app.state.gemini_client = client
            yield
    finally:
        llm.close()
app=FastAPI(title='RAG-SLCM API',version='1.0.0',lifespan=lifespan)

def error(status, code, message, details=None):
    return JSONResponse(status_code=status, content={'error':{'code':code,'message':message,'details':details}})
from .limits import Limiter
limiter = Limiter()

@app.middleware('http')
async def protect_generation(request, call_next):
    c = settings()
    if request.method == 'POST' and request.url.path in ('/ask','/ask/stream','/quizzes','/quizzes/follow-up','/papers','/papers/pattern'):
        if c['rate_limit'] or c['global_rate_limit']:
            key = request.client.host if request.client else 'unknown'
            if not limiter.allow(key, c['rate_limit'], c['global_rate_limit']):
                response = error(429, 'app_rate_limit', 'Too many generation requests. Please wait a minute.')
                response.headers['Retry-After'] = '60'
                return response
    return await call_next(request)

@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return error(422,'validation_error','Request validation failed', [{'location':list(e['loc']),'message':e['msg']} for e in exc.errors()])
@app.exception_handler(ValueError)
async def value_error(request, exc): return error(400,'invalid_request',str(exc))
@app.exception_handler(LookupError)
async def missing(request, exc): return error(404,'not_found',str(exc))
@app.exception_handler(ProviderError)
async def provider_error(request, exc):
    hybrid = settings()['llm_provider'] == 'hybrid'
    status = (429 if exc.status == 429 else 503) if hybrid else 502  # 502 is reserved for the hosting proxy
    response = error(status,'provider_error','The AI service is busy or temporarily unavailable. Please try again in a few seconds. ('+str(exc)+')' if hybrid else str(exc))
    if hybrid: response.headers['Retry-After'] = '10'
    return response
@app.exception_handler(generation.GenerationError)
async def generation_error(request, exc): return error(502,'invalid_model_response',str(exc))
@app.exception_handler(Exception)
async def unexpected(request, exc):
    log.exception('Unhandled error'); return error(500,'internal_error','An unexpected error occurred')

@app.get('/health')
def health(): return {'status':'ok'}
@app.post('/documents',status_code=201)
async def upload(files: list[UploadFile]=File(...)):
    results=[]
    for file in files:
        try:
            data=await file.read(settings()['max_upload_bytes']+1)
            result = await run_in_threadpool(documents.ingest, file.filename, data)
            results.append(result)
        except ValueError as e: results.append({'filename':file.filename,'status':'error','error':str(e)})
        except Exception:
            log.exception('Ingestion failed'); results.append({'filename':file.filename,'status':'error','error':'Document processing failed'})
        finally: await file.close()
    return {'documents':results}
@app.get('/documents')
def list_documents():
    with storage.connect() as db: return {'documents':[dict(r) for r in db.execute('SELECT id,filename,status,error,pages,created_at FROM documents ORDER BY created_at DESC')]}
@app.delete('/documents/{document_id}')
def delete_document(document_id: str):
    with storage.connect() as db:
        if not db.execute('DELETE FROM documents WHERE id=?',(document_id,)).rowcount: raise LookupError('Document not found')
    chat_context.invalidate()
    return {'deleted':document_id}
@app.post('/ask')
def ask(req: Ask): return generation.answer(req)


UNAVAILABLE = 'The assistant is temporarily unavailable. Try again in a moment.'


def _event(kind, payload):
    return f'event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


class ChatStreamResponse(StreamingResponse):
    media_type = 'text/event-stream'

    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            with CancelScope(shield=True):
                await self.body_iterator.aclose()


@app.post('/ask/stream', response_class=ChatStreamResponse)
async def ask_stream(req: Ask, request: Request):
    async def events():
        yield ': connected\n\n'
        async with aclosing(generation.stream_answer(req, request.app.state.gemini_client)) as answers:
            pending = asyncio.create_task(anext(answers))
            streamed = False
            try:
                while True:
                    ready, _ = await asyncio.wait((pending,), timeout=15)
                    if not ready:
                        yield ': keep-alive\n\n'
                        continue
                    kind, payload = pending.result()
                    streamed = streamed or kind == 'delta'
                    yield _event(kind, payload)
                    if kind == 'done':
                        break
                    pending = asyncio.create_task(anext(answers))
            except StopAsyncIteration:
                return
            except (ValueError, LookupError) as exc:
                yield _event('error', {'message': str(exc), 'retryable': False, 'partial': streamed})
            except (ProviderError, generation.GenerationError) as exc:
                # Status codes and provider details stay in the server log only.
                log.warning('chat_stream_failed type=%s status=%s partial=%s', type(exc).__name__,
                            getattr(exc, 'status', None), streamed)
                yield _event('error', {'message': UNAVAILABLE, 'retryable': True, 'partial': streamed})
            except Exception:
                log.exception('Chat stream failed')
                yield _event('error', {'message': UNAVAILABLE, 'retryable': True, 'partial': streamed})
            finally:
                if not pending.done():
                    pending.cancel()
                    with CancelScope(shield=True), suppress(asyncio.CancelledError):
                        await pending

    return ChatStreamResponse(events(),
                             headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})

@app.post('/quizzes',status_code=201)
def quiz(req: QuizRequest): return generation.quiz(req)
@app.post('/quizzes/follow-up',status_code=201)
def follow_up(req: FollowUp):
    known={t['topic'] for t in scoring.topics() if t['weak']}
    if not set(req.topics)<=known: raise ValueError('Select topics currently identified as weak')
    return generation.quiz(QuizRequest(document_ids=req.document_ids,topic=', '.join(req.topics),count=req.count,difficulty=req.difficulty,focus_topics=req.topics))
@app.post('/quizzes/{quiz_id}/attempts',status_code=201)
def attempt(quiz_id: str, req: Answers): return scoring.submit(quiz_id,req.answers)
@app.get('/attempts')
def attempts():
    import json
    with storage.connect() as db: return {'attempts':[{'id':r['id'],'quiz_id':r['quiz_id'],'created_at':r['created_at'],**json.loads(r['result'])} for r in db.execute('SELECT * FROM attempts ORDER BY created_at DESC')]}
@app.get('/topics/performance')
def topic_performance(): return {'topics':scoring.topics(),'note':'Topics are model-assigned labels; fewer than 60% correct is flagged for practice, not a reliable ability diagnosis.'}
@app.post('/papers')
def paper(req: PaperRequest): return generation.paper(req)

# Serve the student interface from the same origin as the API.
frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/static", StaticFiles(directory=frontend_dir), name="static")
@app.get("/", include_in_schema=False)
def frontend():
    return FileResponse(frontend_dir / "index.html")

@app.get("/api/config")
def public_config():
    return {"llm_provider": settings()["llm_provider"]}

@app.post('/papers/pattern')
async def paper_pattern(file: UploadFile = File(...)):
    from .paper_pattern import extract
    try:
        data = await file.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('Reference file must be at most 8 MB')
        return await run_in_threadpool(extract, data, file.content_type)
    finally:
        await file.close()
