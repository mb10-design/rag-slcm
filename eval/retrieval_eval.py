"""Evaluate expected document/page pairs using the current local index."""
import argparse, json
from app.retrieval import retrieve
from app.storage import init

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('fixture'); parser.add_argument('--top-k',type=int,default=5); args=parser.parse_args()
    init()
    with open(args.fixture,encoding='utf8') as f: cases=json.load(f)
    if not cases: raise SystemExit('Fixture must contain at least one case')
    hits=0
    for case in cases:
        results=retrieve(case['question'],case.get('document_ids'),args.top_k)
        actual={(r['document_id'],r['page']) for r in results}
        expected={(p['document_id'],p['page']) for p in case['expected_pages']}
        hit=bool(actual & expected); hits+=hit
        print(json.dumps({'question':case['question'],'hit':hit,'retrieved':list(actual)}))
    print(json.dumps({'hits':hits,'total':len(cases),'hit_rate':hits/len(cases)}))
if __name__=='__main__': main()
