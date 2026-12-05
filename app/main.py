import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, File, UploadFile, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from . import documents, generation, scoring, storage
from .config import settings
from .llm import ProviderError
from .schemas import Ask, QuizRequest, Answers, PaperRequest, FollowUp

logging.basicConfig(level=logging.INFO)
log=logging.getLogger(__name__)
@asynccontextmanager
async def lifespan(app):
    storage.init(); yield
app=FastAPI(title='RAG-SLCM API',version='1.0.0',lifespan=lifespan)

def error(status, code, message, details=None):
    return JSONResponse(status_code=status, content={'error':{'code':code,'message':message,'details':details}})
@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return error(422,'validation_error','Request validation failed', [{'location':list(e['loc']),'message':e['msg']} for e in exc.errors()])
@app.exception_handler(ValueError)
async def value_error(request, exc): return error(400,'invalid_request',str(exc))
@app.exception_handler(LookupError)
async def missing(request, exc): return error(404,'not_found',str(exc))
@app.exception_handler(ProviderError)
async def provider_error(request, exc): return error(502,'provider_error',str(exc))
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
            results.append(documents.ingest(file.filename,data))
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
    return {'deleted':document_id}
@app.post('/ask')
def ask(req: Ask): return generation.answer(req)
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
