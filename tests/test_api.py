import fitz
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import llm

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('DATA_DIR',str(tmp_path)); monkeypatch.setenv('RETRIEVAL_MIN_SCORE','0.12')
    monkeypatch.setenv('EMBEDDING_PROVIDER','hash'); monkeypatch.setenv('LLM_PROVIDER','mock')
    with TestClient(app,raise_server_exceptions=False) as c: yield c

def pdf():
    doc=fitz.open()
    for text in ['Photosynthesis converts sunlight into energy in plants.', 'Mitosis divides a cell into two daughter cells.']:
        page=doc.new_page(); page.insert_text((72,72),text)
    data=doc.tobytes(); doc.close(); return data

def upload(c):
    return c.post('/documents',files={'files':('lecture.pdf',pdf(),'application/pdf')}).json()['documents'][0]

def test_ingestion_retrieval_delete(client):
    data=pdf()
    d=client.post('/documents',files={'files':('lecture.pdf',data,'application/pdf')}).json()['documents'][0]; assert d['status']=='ready' and d['pages']==2
    assert client.post('/documents',files={'files':('again.pdf',data,'application/pdf')}).json()['documents'][0]['status']=='error'
    assert client.post('/documents',files={'files':('bad.pdf',b'%PDF- broken','application/pdf')}).json()['documents'][0]['status']=='error'
    r=client.post('/ask',json={'question':'How does mitosis divide cells?', 'document_ids':[d['id']]}).json()
    assert r['sources'][0]['page']==2 and r['sources'][0]['document_id']==d['id']
    assert client.post('/ask',json={'question':'quantum galaxies nebula'}).json()['insufficient_material']
    assert client.delete('/documents/'+d['id']).status_code==200
    assert client.post('/ask',json={'question':'mitosis','document_ids':[d['id']]}).status_code==400
    assert client.get('/documents').json()['documents']==[]

def test_empty_pdf_and_filters(client):
    doc=fitz.open(); doc.new_page(); data=doc.tobytes(); doc.close()
    result=client.post('/documents',files={'files':('scan.pdf',data,'application/pdf')}).json()['documents'][0]
    assert 'OCR' in result['error']
    d=upload(client)
    assert client.post('/ask',json={'question':'photosynthesis','document_ids':['missing']}).status_code==400
    assert client.post('/ask',json={'question':'photosynthesis','document_ids':[d['id']]}).json()['sources'][0]['page']==1

def test_quiz_attempt_topics_and_paper(client):
    d=upload(client)
    quiz=client.post('/quizzes',json={'topic':'photosynthesis','document_ids':[d['id']],'count':2}).json()
    assert len(quiz['questions'])==2 and 'correct_option' not in quiz['questions'][0]
    answers={q['id']:'B' for q in quiz['questions']}
    attempt=client.post('/quizzes/'+quiz['id']+'/attempts',json={'answers':answers}).json()
    assert attempt['score']==0 and attempt['total']==2
    assert client.get('/topics/performance').json()['topics'][0]['weak']
    assert client.post('/quizzes/follow-up',json={'topics':['photosynthesis'],'document_ids':[d['id']],'count':1}).status_code==201
    request={'exam_type':'mid-semester','topics':['photosynthesis'],'document_ids':[d['id']],'duration_minutes':60,'total_marks':6,'sections':[{'title':'A','question_type':'mcq','count':2,'marks_per_question':1},{'title':'B','question_type':'short','count':1,'marks_per_question':4}]}
    result=client.post('/papers',json=request); assert result.status_code==200
    assert len(result.json()['answer_key']['answers'])==3
    request['total_marks']=7; assert client.post('/papers',json=request).status_code==422

def test_invalid_model_output(client,monkeypatch):
    d=upload(client)
    monkeypatch.setattr(llm,'generate',lambda *a: {'questions':[{'question':'broken'}]})
    assert client.post('/quizzes',json={'topic':'photosynthesis','document_ids':[d['id']],'count':1}).status_code==502
    monkeypatch.setattr(llm,'generate',lambda *a: {'answer':'made up','source_ids':['fake']})
    assert client.post('/ask',json={'question':'photosynthesis'}).status_code==502

def test_multiple_files_and_persistence(client):
    data=pdf()
    response=client.post('/documents',files=[('files',('ok.pdf',data,'application/pdf')),('files',('empty.pdf',b'','application/pdf')),('files',('wrong.txt',b'hello','text/plain'))])
    docs=response.json()['documents']; assert [d['status'] for d in docs]==['ready','error','error']
    doc_id=docs[0]['id']
    with TestClient(app,raise_server_exceptions=False) as restarted:
        assert restarted.get('/documents').json()['documents'][0]['id']==doc_id
        assert restarted.post('/ask',json={'question':'mitosis cells','style':'detailed','document_ids':[doc_id]}).json()['sources'][0]['page']==2
        assert restarted.delete('/documents/'+doc_id).status_code==200
        assert restarted.post('/ask',json={'question':'mitosis cells'}).json()['insufficient_material']

def test_invalid_paper_and_attempt(client,monkeypatch):
    d=upload(client)
    q=client.post('/quizzes',json={'topic':'photosynthesis','count':1,'document_ids':[d['id']]}).json()
    assert client.post('/quizzes/'+q['id']+'/attempts',json={'answers':{}}).status_code==400
    assert client.post('/quizzes/missing/attempts',json={'answers':{}}).status_code==404
    monkeypatch.setattr(llm,'generate',lambda *a: {'sections':[{'questions':[]}]})
    request={'exam_type':'end-semester','topics':['photosynthesis'],'document_ids':[d['id']],'duration_minutes':60,'total_marks':2,'sections':[{'title':'A','question_type':'long','count':1,'marks_per_question':2}]}
    assert client.post('/papers',json=request).status_code==502
