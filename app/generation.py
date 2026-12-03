import json, uuid
from collections import Counter
from pydantic import ValidationError
from . import llm
from .retrieval import retrieve
from .schemas import MCQ, PaperQuestion
from .storage import connect

class GenerationError(Exception): pass

def sources_for(query, req):
    sources = retrieve(query, req.document_ids, curriculum_id=req.curriculum_id)
    if not sources: raise ValueError('Insufficient relevant material; upload or select relevant documents')
    return sources

def references(ids, sources):
    by_id = {s['id']:s for s in sources}
    if not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in by_id for i in ids): raise GenerationError('Model returned invalid source references')
    return [by_id[i] for i in dict.fromkeys(ids)]

def answer(req):
    sources = retrieve(req.question, req.document_ids, curriculum_id=req.curriculum_id)
    if not sources:
        return {'answer':'Insufficient relevant material to answer this question.', 'sources':[], 'insufficient_material':True}

    def validate(out):
        if not isinstance(out, dict) or not isinstance(out.get('answer'), str) or not out['answer'].strip():
            raise GenerationError('Model returned an invalid answer')
        return {'answer': out['answer'], 'sources': references(out.get('source_ids'), sources),
                'insufficient_material': False}

    return llm.generate_validated('answer', req.model_dump(), sources, validate)


def quiz(req):
    sources = sources_for(req.topic or 'course lecture study material', req)
    questions = llm.generate_validated(
        'quiz', req.model_dump(), sources, lambda out: validate_quiz(out, req, sources)
    )
    quiz_id = str(uuid.uuid4())
    with connect() as db:
        db.execute('INSERT INTO quizzes(id,questions) VALUES(?,?)', (quiz_id, json.dumps(questions)))
    return {'id': quiz_id, 'questions': [
        {key: value for key, value in question.items() if key not in ('correct_option', 'explanation')}
        for question in questions
    ]}


def validate_quiz(out, req, sources):
    try:
        raw = out['questions']
        if not isinstance(raw,list) or len(raw)!=req.count: raise ValueError()
        questions = [MCQ.model_validate(q).model_dump() for q in raw]
        if len({q['question'].strip().casefold() for q in questions}) != len(questions): raise ValueError()
        for q in questions:
            q['sources'] = references(q.pop('source_ids'),sources); q['id'] = str(uuid.uuid4())
    except (KeyError, TypeError, ValueError, ValidationError) as e: raise GenerationError('Model returned an invalid or duplicate quiz') from e
    return questions


def paper(req):
    sources = sources_for(' '.join(req.topics) or 'course lecture study material', req)
    return llm.generate_validated(
        'paper', req.model_dump(), sources, lambda out: validate_paper(out, req, sources)
    )


def validate_paper(out, req, sources):
    try:
        sections = out['sections']
        if not isinstance(sections,list) or len(sections)!=len(req.sections): raise ValueError()
        result=[]; answers=[]; seen=set(); difficulties=Counter()
        for section, spec in zip(sections, req.sections):
            if len(section['questions']) != spec.count: raise ValueError()
            qs=[]
            for raw in section['questions']:
                q=PaperQuestion.model_validate(raw).model_dump()
                if q['question_type']!=spec.question_type or q['marks']!=spec.marks_per_question or q['question'].strip().casefold() in seen: raise ValueError()
                seen.add(q['question'].strip().casefold()); difficulties[q['difficulty']]+=1
                refs=references(q.pop('source_ids'),sources); key=q.pop('answer'); q['sources']=refs
                q['id']=str(uuid.uuid4()); answers.append({'question_id':q['id'],'answer':key,'sources':refs}); qs.append(q)
            result.append({'title':spec.title,'questions':qs})
        if req.difficulty_distribution is not None and any(difficulties[k] != req.difficulty_distribution.get(k,0) for k in ('easy','medium','hard')): raise ValueError()
    except (KeyError, TypeError, ValueError, ValidationError) as e: raise GenerationError('Model returned a paper that does not match the requested structure') from e
    return {'exam_type':req.exam_type,'duration_minutes':req.duration_minutes,'total_marks':req.total_marks,'sections':result,'topics_covered':sorted({q['topic'] for s in result for q in s['questions']}),'answer_key':{'label':'AI-generated; subject to review','answers':answers}}
