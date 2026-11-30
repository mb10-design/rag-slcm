import httpx
import pytest
from app import llm

@pytest.mark.parametrize('task,result', [
    ('answer', {'answer':'answer','source_ids':['chunk']}),
    ('quiz', {'questions':[]}),
    ('paper', {'sections':[]}),
])
def test_gemini_openai_compatible_request(monkeypatch, task, result):
    import json
    monkeypatch.setenv('LLM_PROVIDER','gemini')
    monkeypatch.setenv('LLM_API_KEY','test-key')
    monkeypatch.delenv('LLM_BASE_URL',raising=False)
    monkeypatch.delenv('LLM_MODEL',raising=False)
    def post(url, *, headers, json, timeout):
        assert url == 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions'
        assert headers['Authorization'] == 'Bearer test-key'
        assert json['model'] == 'gemini-2.5-flash'
        assert json['response_format'] == {'type':'json_object'}
        return httpx.Response(200, json={'choices':[{'message':{'content':__import__('json').dumps(result)}}]}, request=httpx.Request('POST',url))
    monkeypatch.setattr(llm.httpx,'post',post)
    assert llm.generate(task, {'topic':'test'}, [{'id':'chunk','excerpt':'test'}]) == result

def test_gemini_invalid_output(monkeypatch):
    monkeypatch.setenv('LLM_PROVIDER','gemini'); monkeypatch.setenv('LLM_API_KEY','test-key')
    monkeypatch.setattr(llm.httpx,'post',lambda url, **kw: httpx.Response(200,json={'choices':[{'message':{'content':'bad json'}}]},request=httpx.Request('POST',url)))
    with pytest.raises(llm.ProviderError): llm.generate('answer',{},[])
