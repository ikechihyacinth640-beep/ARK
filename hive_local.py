"""ARC Hive's GitHub-only persistent ledger, kept inside the private Codespace.

Each invocation is bounded. No raw task data, tokens or results are committed to
GitHub. GitHub Actions runs reviewed repository tests, not personal job payloads.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from hive import run_job, validate_job, Conflict, HiveError, KIND, MODES, ID, utcnow, iso

DEFAULT = Path(__file__).resolve().parent / '.ark-private' / 'hive' / 'ledger.sqlite3'

class LocalLedger:
    def __init__(self, path=DEFAULT):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise HiveError('Unsafe Hive database path')
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS memory (id TEXT PRIMARY KEY, note TEXT NOT NULL, created TEXT NOT NULL)')
        os.chmod(self.path,0o600)

    @contextmanager
    def db(self):
        # Set mode before SQLite opens the file; avoid inheriting public perms.
        fd=os.open(self.path,os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW,0o600); os.close(fd)
        db=sqlite3.connect(self.path,timeout=5)
        try:
            with db: yield db
        finally: db.close()

    def enqueue(self, question, kind='question', mode='auto', use_memory=False):
        job={'kind':kind,'mode':mode,'question':question.strip(),'useMemory':use_memory,'status':'queued','worker':'','quality':'','answer':'','leaseUntil':iso(datetime.fromtimestamp(0,timezone.utc))}
        validate_job(job); job_id=uuid.uuid4().hex
        with self.db() as db:
            db.execute('INSERT INTO jobs VALUES (?,?,?,?)',(job_id,0,json.dumps(job),iso(utcnow())))
        return job_id

    def get(self, job_id):
        if not ID.fullmatch(job_id): raise ValueError('Invalid job ID')
        with self.db() as db:
            row=db.execute('SELECT payload,revision FROM jobs WHERE id=?',(job_id,)).fetchone()
        if row is None: raise HiveError('Job not found')
        job=json.loads(row[0]); job['leaseUntil']=datetime.fromisoformat(job['leaseUntil'].replace('Z','+00:00'))
        return job,str(row[1])

    def patch(self, job_id, revision, fields):
        # The local backend enforces the same monotonic transitions as rules.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT payload,revision FROM jobs WHERE id=?',(job_id,)).fetchone()
            if row is None or str(row[1])!=revision: raise Conflict('The job revision changed')
            job=json.loads(row[0]); current=job['status']; target=fields.get('status'); now=utcnow()
            if current=='queued' and target=='running':
                lease=fields.get('leaseUntil')
                if set(fields)!={'status','worker','leaseUntil'} or not ID.fullmatch(fields.get('worker','')) or not isinstance(lease,datetime) or not 0<(lease-now).total_seconds()<1200:
                    raise HiveError('Invalid claim')
            elif current=='running' and target in ('completed','failed'):
                lease=datetime.fromisoformat(job['leaseUntil'].replace('Z','+00:00'))
                allowed=('exact','model','provisional') if target=='completed' else ('failed',)
                if set(fields)!={'status','answer','quality'} or fields.get('quality') not in allowed or type(fields.get('answer')) is not str or len(fields['answer'])>6000 or lease<=now:
                    raise HiveError('Invalid or expired completion')
            elif target=='cancelled' and (current=='queued' or (current=='running' and datetime.fromisoformat(job['leaseUntil'].replace('Z','+00:00'))<=now)):
                if set(fields)!={'status'}: raise HiveError('Invalid cancellation')
            else: raise Conflict('Invalid job transition')
            job.update({k:iso(v) if isinstance(v,datetime) else v for k,v in fields.items()})
            changed=db.execute('UPDATE jobs SET payload=?,revision=revision+1 WHERE id=? AND revision=?',(json.dumps(job),job_id,row[1])).rowcount
            if changed!=1: raise Conflict('Job changed before update')
            newrev=str(row[1]+1)
        job['leaseUntil']=datetime.fromisoformat(job['leaseUntil'].replace('Z','+00:00'))
        return job,newrev

    def list(self):
        with self.db() as db:
            rows=db.execute('SELECT id,payload,created FROM jobs ORDER BY created DESC LIMIT 20').fetchall()
        return [{'id':id,'status':json.loads(payload)['status'],'kind':json.loads(payload)['kind'],'created':created} for id,payload,created in rows]

    def note(self, text):
        text=text.strip()
        if not 1<=len(text)<=1000: raise ValueError('Note must be 1–1000 characters')
        entry=uuid.uuid4().hex
        with self.db() as db: db.execute('INSERT INTO memory VALUES (?,?,?)',(entry,text,iso(utcnow())))
        return entry

    def memory(self, question):
        words=set(re.findall(r'\w+',question.lower()))
        with self.db() as db: rows=db.execute('SELECT note FROM memory ORDER BY created DESC LIMIT 100').fetchall()
        matched=[(len(words & set(re.findall(r'\w+',note.lower()))),note) for note, in rows]
        return [note for score,note in sorted(matched,reverse=True)[:3] if score]

    def delete_note(self, entry):
        if not ID.fullmatch(entry): raise ValueError('Invalid note ID')
        with self.db() as db: return db.execute('DELETE FROM memory WHERE id=?',(entry,)).rowcount==1


def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='command',required=True)
    q=sub.add_parser('queue'); q.add_argument('question'); q.add_argument('--kind',choices=sorted(KIND),default='question'); q.add_argument('--mode',choices=sorted(MODES),default='auto'); q.add_argument('--use-memory',action='store_true');q.add_argument('--source',help='One explicit public URL for a reference task')
    sub.add_parser('list')
    for name in ('show','run','cancel'):
        a=sub.add_parser(name);a.add_argument('job');
        if name!='show':a.add_argument('--approve',action='store_true')
    a=sub.add_parser('note');a.add_argument('text');a.add_argument('--approve',action='store_true')
    a=sub.add_parser('forget');a.add_argument('entry');a.add_argument('--approve',action='store_true')
    args=p.parse_args()
    try:
        ledger=LocalLedger()
        if args.command=='queue':
            if bool(args.source)!=(args.kind=='reference') or (args.source and args.use_memory):raise ValueError('Reference tasks require a public --source and no private memory')
            question=args.question
            if args.source:
                from browser_workspace import validate_url
                question=args.question+'\nURL: '+validate_url(args.source)
            result={'id':ledger.enqueue(question,args.kind,args.mode,args.use_memory),'status':'queued'}
        elif args.command=='list':result=ledger.list()
        elif args.command=='show':result=ledger.get(args.job)[0]
        elif not args.approve:raise PermissionError('Supply --approve after reviewing this operation')
        elif args.command=='run': result=run_job(ledger,args.job,approved=True)
        elif args.command=='cancel':
            _,revision=ledger.get(args.job);result=ledger.patch(args.job,revision,{'status':'cancelled'})[0]
        elif args.command=='note':result={'id':ledger.note(args.text),'status':'saved'}
        elif args.command=='forget':result={'deleted':ledger.delete_note(args.entry)}
        print(json.dumps(result,indent=2,default=iso))
    except (ValueError,HiveError,PermissionError) as exc:p.exit(1,str(exc)+'\n')

if __name__=='__main__':main()
