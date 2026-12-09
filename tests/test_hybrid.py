import pytest
from app import llm
from app.limits import Limiter

@pytest.fixture
def hybrid(monkeypatch):
    monkeypatch.setattr(llm, '_breaker', {})
    monkeypatch.setenv('LLM_PROVIDER','hybrid')
    monkeypatch.setenv('GROQ_API_KEY','groq-test')
    monkeypatch.setenv('GEMINI_API_KEY','gemini-test')

@pytest.mark.parametrize('status',[429,503])
def test_fallback(hybrid,monkeypatch,status):
    calls=[]
    def complete(*args):
        calls.append(args[-1]['llm_provider'])
        if len(calls)==1: raise llm.ProviderError('temporary',status)
        return 'ok'
    monkeypatch.setattr(llm,'_complete',complete)
    assert llm.chat_complete('system',[])=='ok'
    assert calls==['openai','gemini']

def test_visual_only(hybrid, monkeypatch):
    monkeypatch.setenv('GEMINI_MODEL', 'gemini-2.5-flash')
    monkeypatch.setenv('GEMINI_FALLBACK_MODEL', 'gemini-2.5-flash-lite')
    routes = llm.routes([{'data': b'x'}])
    assert [(route['llm_provider'], route['llm_model']) for route in routes] == [
        ('gemini', 'gemini-2.5-flash'), ('gemini', 'gemini-2.5-flash-lite'),
    ]

def test_no_auth_retry(hybrid,monkeypatch):
    calls=[]
    def complete(*args):
        calls.append(1)
        raise llm.ProviderError('bad key',401)
    monkeypatch.setattr(llm,'_complete',complete)
    with pytest.raises(llm.ProviderError): llm.chat_complete('system',[])
    assert len(calls)==1

def test_limits():
    l=Limiter()
    assert l.allow('a',1,2)
    assert not l.allow('a',1,2)
    assert l.allow('b',1,2)
    assert not l.allow('c',1,2)
