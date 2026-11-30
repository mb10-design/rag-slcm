import json, uuid
from collections import defaultdict
from .storage import connect

def submit(quiz_id, answers):
    with connect() as db:
        row=db.execute('SELECT questions FROM quizzes WHERE id=?',(quiz_id,)).fetchone()
        if not row: raise LookupError('Quiz not found')
        questions=json.loads(row['questions'])
        if set(answers) != {q['id'] for q in questions}: raise ValueError('Answers must contain exactly one answer for each question ID')
        feedback=[{'question_id':q['id'],'topic':q['topic'],'selected':answers[q['id']],'correct_option':q['correct_option'],'correct':answers[q['id']]==q['correct_option'],'explanation':q['explanation'],'sources':q['sources']} for q in questions]
        score=sum(x['correct'] for x in feedback)
        result={'score':score,'total':len(feedback),'feedback':feedback}
        attempt_id=str(uuid.uuid4())
        db.execute('INSERT INTO attempts(id,quiz_id,answers,result) VALUES(?,?,?,?)',(attempt_id,quiz_id,json.dumps(answers),json.dumps(result)))
        return {'id':attempt_id,'quiz_id':quiz_id,**result}

def topics():
    stats=defaultdict(lambda:{'correct':0,'total':0})
    with connect() as db:
        for row in db.execute('SELECT result FROM attempts'):
            for f in json.loads(row['result'])['feedback']:
                stats[f['topic']]['correct'] += int(f['correct']); stats[f['topic']]['total']+=1
    return [{'topic':k,**v,'accuracy':round(v['correct']/v['total'],3),'weak':v['correct']/v['total']<0.6} for k,v in sorted(stats.items())]
