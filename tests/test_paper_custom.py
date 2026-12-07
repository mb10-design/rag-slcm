import json
import pytest
from app.schemas import PaperRequest
from app.tutor import validate_parts
from app.generation import GenerationError
from app import paper_pattern


def pattern():
    return dict(exam_type='mid-semester', duration_minutes=60, total_marks=2.5, sections=[dict(title='A',question_type='short',count=1,marks_per_question=2.5,parts=[dict(marks=1.5,parts=[dict(marks=.5),dict(marks=1)]),dict(marks=1)])])


def test_nested_decimal():
    req=PaperRequest.model_validate(pattern())
    def output(parts):
        return [dict(question='Explain',marks=p.marks,parts=output(p.parts)) for p in parts]
    specs=req.sections[0].parts
    raw=output(specs)
    assert validate_parts(raw,specs,'Q')[0]['parts'][0]['marks']==.5
    raw[0]['parts'][0]['marks']=1
    with pytest.raises(GenerationError): validate_parts(raw,specs,'Q')


def test_invalid_sum():
    p=pattern();p['sections'][0]['parts'][0]['marks']=2
    with pytest.raises(ValueError): PaperRequest.model_validate(p)


def test_reference(monkeypatch):
    monkeypatch.setattr(paper_pattern,'settings',lambda:{'llm_provider':'gemini'})
    def fake(system,turns,pdfs,**kwargs):
        assert pdfs[0]['mime_type']=='image/png'
        return json.dumps(pattern())
    monkeypatch.setattr(paper_pattern.llm,'chat_complete',fake)
    assert paper_pattern.extract(b'\x89PNG\r\n\x1a\n','image/png')['total_marks']==2.5
    with pytest.raises(ValueError): paper_pattern.extract(b'bad','image/png')
