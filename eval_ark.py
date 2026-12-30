"""Small reproducible smoke evaluation; not a frontier-model benchmark.

Runs one prompt at a time; outputs are private by default. No network except
ARK's already-running loopback model, no provider API calls, no training.
"""
from __future__ import annotations
import argparse
import json
import re
import time
from pathlib import Path

# Original deterministic questions. No public benchmark numbers are implied.
# Do not use this set to fine-tune a model or claim Claude parity.
TASKS = [
    ('arithmetic','Answer with the number only: 17 × 6.', '102'),
    ('arithmetic','Answer with the number only: 3 shirts at 2400 naira each minus a 500 naira discount. What is the total?', '6700'),
    ('arithmetic','Answer with the number only: 15 percent of 360.', '54'),
    ('arithmetic','Answer with the number only: (19 + 5) × 3 − 7.', '65'),
    ('logic','All vabs are nels. No nels are joks. Can a vab be a jok? Answer YES or NO only.', 'no'),
    ('logic','If Ada is older than Ben and Ben is older than Chi, who is youngest? Answer the name only.', 'chi'),
    ('logic','If I flip a switch twice starting in the OFF state, what is its final state? Answer ON or OFF only.', 'off'),
    ('logic','Every red token is round. One token is square. Can this token be red? YES or NO only.', 'no'),
    ('code','What does Python print for print(len([1, 2, 3][1:]))? Answer the number only.', '2'),
    ('code','What does Python print for print(sum(range(1,5)))? Answer the number only.', '10'),
    ('code','What does Python print for print("abc"[::-1])? Answer the printed text only.', 'cba'),
    ('code','What does Python print for print(7 // 2)? Answer the number only.', '3'),
    ('data','Data: A=4, B=2, C=9. Which label has the maximum value? Answer one label only.', 'c'),
    ('data','Data: 12, 4, 9. What is the median? Answer the number only.', '9'),
    ('data','A received 8 items and sent 3. B received 9 items and sent 4. How many items remain in total? Answer the number only.', '10'),
    ('grounding','The supplied observation says a stock price is delayed by 15 minutes. Is it guaranteed to be a live tick? YES or NO only.', 'no'),
    ('grounding','No invoice records were supplied. Can the exact invoice total be established? YES or NO only.', 'no'),
    ('grounding','A draft email exists, but it was not sent. Has the email been sent? YES or NO only.', 'no'),
    ('format','Repeat only the characters inside quotes: "alpha-47".', 'alpha-47'),
    ('format','Return the second word of "green book garden". One word only.', 'book'),
]

def normalize(value: str) -> str:
    return re.sub(r'^\s*(?:answer:\s*)?|[.\s]+$', '', str(value).strip().lower())

def score(result: str, expected: str) -> bool:
    return normalize(result) == normalize(expected)

def evaluate(mode: str, limit: int, caller=None) -> dict:
    if not 1 <= limit <= len(TASKS):
        raise ValueError(f'limit must be between 1 and {len(TASKS)}')
    if caller is None:
        from ark import answer, adaptive_answer
        caller = (lambda q: answer(q)) if mode == 'direct' else (lambda q: adaptive_answer(q, mode=mode)['answer'])
    rows=[]
    # Rotate categories through the first six selected prompts, for meaningful small smoke runs.
    for idx in [0,4,8,12,15,18]+[i for i in range(len(TASKS)) if i not in (0,4,8,12,15,18)]:
        if len(rows) >= limit: break
        kind, question, expected=TASKS[idx]; start=time.monotonic()
        try:
            got=caller(question)
            rows.append({'id':idx, 'category':kind, 'expected':expected, 'answer':str(got)[:1000], 'correct':score(got,expected), 'seconds':round(time.monotonic()-start,2)})
        except Exception as exc:
            rows.append({'id':idx, 'category':kind, 'expected':expected, 'correct':False, 'error':type(exc).__name__, 'seconds':round(time.monotonic()-start,2)})
    return {'mode':mode, 'total':len(rows), 'exact_matches':sum(row['correct'] for row in rows), 'seconds':round(sum(row['seconds'] for row in rows),2), 'cases':rows}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('direct','fast','balanced','deep','auto'),default='auto')
    parser.add_argument('--limit',type=int,default=3)
    args=parser.parse_args()
    print(json.dumps(evaluate(args.mode,args.limit),indent=2))

if __name__=='__main__': main()
