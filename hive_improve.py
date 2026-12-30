"""Bounded, evaluation-gated recursive adjustment of safe reasoning routes.

Only these reviewed deterministic candidates can be selected. Never modify
source, model weights, credentials, permissions, external tools or services.
The benchmark measures routing/verified exact answers, not general intelligence.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
from contextlib import contextmanager
from hive import HiveError, iso, utcnow

ROOT=Path(__file__).resolve().parent/'.ark-private'/'hive'/'policy.sqlite3'
PROFILES=('baseline','exact_arithmetic','exact_arithmetic_and_literal')
# Disjoint original examples. Unknown means abstain, i.e. use the normal model.
TRAIN=(('What is 11 times 3?','33'),('Calculate 7+18','25'),('Say exactly the word violet','violet'),('Explain the brain',None),('How much is my bank balance?',None))
HOLDOUT=(('Answer with the number only: 17 × 9.','153'),('What is 15 percent of 360?','54'),('Calculate (19+5)*3-7','65'),('Return exactly the word amber','amber'),('Repeat only the characters inside quotes: "tango-93"','tango-93'),('Why did stock prices fall today?',None),('I spent twenty naira and need advice',None),('Calculate 3**5',None),('What is the capital of Nigeria?',None),('What is 1/0?',None))

IDENTITY=("I am ARK, with the ARC Hive orchestration layer. The project owner directs this project; "
          "ChatGPT/Codex assisted with designing, implementing and testing it. My inference model is Nanbeige 4.3-3B, not GPT, Claude or ChatGPT. "
          "I do not have access to ChatGPT’s internal systems, private history or credentials. "
          "I can use only my configured, authorized tools and workspaces. My factual knowledge may be wrong; I use selected evidence and independent checks when possible. "
          "My reasoning roles share one model, and my bounded improvement policies do not modify my weights or grant me new permissions.")


def identity_for(question):
    # Only exact identity/relationship questions, not arbitrary pattern triggers.
    q=question.strip().casefold().rstrip('?.!')
    return IDENTITY if q in {'who are you','what are you','who created you','who built you','do you know chatgpt','are you chatgpt','are you aware of chatgpt','what is your relationship with chatgpt'} else None


def route(profile,question):
    if profile not in PROFILES:raise ValueError('Unknown reviewed policy')
    if profile=='baseline':return None
    from verification import _question_checks, _UNSET, verify_answer
    from ark import calculate
    expression,fmt,expected=_question_checks(question)
    if expression:
        try:
            exact=calculate(expression)['exact_result']
            check=verify_answer(question,exact,calculator=calculate)
            if check['status']=='verified' and not check['has_failures']:return exact
        except (ValueError,ArithmeticError,TypeError):pass
    if profile=='exact_arithmetic_and_literal' and expected is not _UNSET:
        check=verify_answer(question,expected)
        if check['status']=='verified' and not check['has_failures']:return expected
    return None


def assess(profile,cases):
    results=[]
    for q,expected in cases:
        output=route(profile,q)
        results.append({'correct':output==expected,'false_exact':expected is None and output is not None,'exact_covered':expected is not None and output==expected})
    return {'total':len(results),'correct':sum(x['correct'] for x in results),'false_exact':sum(x['false_exact'] for x in results),'exact_covered':sum(x['exact_covered'] for x in results)}

class PolicyStore:
    def __init__(self,path=ROOT):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.path.parent.is_symlink():raise HiveError('Unsafe policy directory')
        fd=os.open(self.path,os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW,0o600);os.close(fd);os.chmod(self.path,0o600)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY, profile TEXT NOT NULL, report TEXT NOT NULL, created TEXT NOT NULL)')
            db.execute("INSERT OR IGNORE INTO versions VALUES (1,'baseline','{}',?)",(iso(utcnow()),))
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=5)
        try:
            with db:yield db
        finally:db.close()
    def active(self):
        with self.db() as db:row=db.execute('SELECT id,profile FROM versions ORDER BY id DESC LIMIT 1').fetchone()
        if row[1] not in PROFILES:raise HiveError('Unknown stored policy; stop rather than load uncontrolled rules')
        return {'version':row[0],'profile':row[1]}
    def history(self):
        with self.db() as db:rows=db.execute('SELECT id,profile,report,created FROM versions ORDER BY id DESC LIMIT 20').fetchall()
        return [{'version':i,'profile':p,'report':json.loads(r),'created':t} for i,p,r,t in rows]
    def _save(self,previous,profile,report):
        if profile not in PROFILES:raise HiveError('Unreviewed profile')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE'); latest=db.execute('SELECT id FROM versions ORDER BY id DESC LIMIT 1').fetchone()[0]
            if latest!=previous:raise HiveError('Policy changed; reevaluate before applying')
            db.execute('INSERT INTO versions(profile,report,created) VALUES (?,?,?)',(profile,json.dumps(report),iso(utcnow())))
        return self.active()
    def cycle(self,rounds=2,*,approved=False):
        if approved is not True:raise PermissionError('Approve this bounded cycle first')
        if type(rounds) is not int or not 1<=rounds<=3:raise ValueError('Choose 1–3 rounds')
        reports=[]
        for _ in range(rounds):
            current=self.active();position=PROFILES.index(current['profile']);before=assess(current['profile'],HOLDOUT)
            if position+1==len(PROFILES):reports.append({'status':'converged','active':current});break
            candidate=PROFILES[position+1];training=assess(candidate,TRAIN);after=assess(candidate,HOLDOUT)
            # The candidate is chosen from the fixed ordered set; holdout is used
            # only as a final gate, never added to prompts or stored lessons.
            passed=(training['false_exact']==0 and after['false_exact']==0 and after['correct']>before['correct'] and after['exact_covered']>before['exact_covered'])
            report={'status':'accepted' if passed else 'rejected','candidate':candidate,'baseline_holdout':before,'candidate_training':training,'candidate_holdout':after,'scope':'routing and exact-output checks only'}
            if not passed:reports.append(report);break
            report['active']=self._save(current['version'],candidate,report);reports.append(report)
        return {'rounds':reports,'active':self.active()}
    def rollback(self,version,*,approved=False):
        if approved is not True:raise PermissionError('Approve rollback first')
        current=self.active()
        with self.db() as db:row=db.execute('SELECT profile FROM versions WHERE id=?',(version,)).fetchone()
        if not row:raise HiveError('Unknown policy version')
        return self._save(current['version'],row[0],{'status':'rollback','target_version':version})


def active_exact(question):
    return route(PolicyStore().active()['profile'],question)


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('status');sub.add_parser('history');sub.add_parser('identity')
    q=sub.add_parser('cycle');q.add_argument('--rounds',type=int,default=2);q.add_argument('--approve',action='store_true')
    q=sub.add_parser('rollback');q.add_argument('version',type=int);q.add_argument('--approve',action='store_true')
    a=p.parse_args()
    try:
        if a.command=='identity':print(IDENTITY);return
        store=PolicyStore()
        if a.command=='status':result=store.active()
        elif a.command=='history':result=store.history()
        elif a.command=='cycle':result=store.cycle(a.rounds,approved=a.approve)
        else:result=store.rollback(a.version,approved=a.approve)
        print(json.dumps(result,indent=2))
    except (HiveError,ValueError,PermissionError) as e:p.exit(1,str(e)+'\n')

if __name__=='__main__':main()
