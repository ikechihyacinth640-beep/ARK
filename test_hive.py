import base64, json, time, unittest
from datetime import datetime, timezone
from hive import Firestore, run_job, Conflict, HiveError, typed, decode, token_subject, execute

class FakeLedger:
    def __init__(self):
        self.job={'kind':'arithmetic','mode':'auto','question':'17*6','useMemory':False,'status':'queued','worker':'','quality':'','answer':''}
        self.rev=0; self.calls=[]
    def get(self,id): return dict(self.job),str(self.rev)
    def patch(self,id,rev,fields):
        if rev!=str(self.rev): raise Conflict('changed')
        self.calls.append(fields.copy()); self.rev+=1; self.job.update(fields); return dict(self.job),str(self.rev)
    def memory(self,question): return ['accepted note']

def token(project='arc-hive-test',uid='owner',exp=None):
    encoded=base64.urlsafe_b64encode(json.dumps({'sub':uid,'aud':project,'iss':'https://securetoken.google.com/'+project,'exp':exp or time.time()+3600}).encode()).decode().rstrip('=')
    return 'x.'+encoded+'.x'

class HiveTests(unittest.TestCase):
    def test_exact(self):
        ledger=FakeLedger(); r=run_job(ledger,'job',approved=True)
        self.assertEqual(r['status'],'completed'); self.assertEqual(ledger.job['answer'],'102'); self.assertEqual(r['quality'],'exact'); self.assertEqual(len(ledger.calls),2)
    def test_no_approval(self):
        ledger=FakeLedger(); self.assertRaises(PermissionError,run_job,ledger,'job'); self.assertFalse(ledger.calls)
    def test_no_replay(self):
        ledger=FakeLedger(); run_job(ledger,'job',approved=True); self.assertRaises(Conflict,run_job,ledger,'job',approved=True)
    def test_failed(self):
        ledger=FakeLedger(); ledger.job['question']='1/0'; r=run_job(ledger,'job',approved=True); self.assertEqual(r['status'],'failed'); self.assertEqual(r['quality'],'failed')
    def test_memory_explicit(self):
        ledger=FakeLedger(); ledger.job.update(kind='question',useMemory=True); seen=[]
        def run(job,memory): seen.extend(memory); return {'answer':'Hello','quality':'model'}
        run_job(ledger,'job',approved=True,executor=run); self.assertEqual(seen,['accepted note'])
    def test_memory_not_implicit(self):
        ledger=FakeLedger(); ledger.job.update(kind='question'); seen=[]
        run_job(ledger,'job',approved=True,executor=lambda j,m:(seen.extend(m) or {'answer':'hello','quality':'model'})); self.assertEqual(seen,[])
    def test_disallow_arbitrary_task(self):
        ledger=FakeLedger(); ledger.job['kind']='shell'; self.assertRaises(HiveError,run_job,ledger,'job',approved=True); self.assertFalse(ledger.calls)
    def test_quality_label(self):
        ledger=FakeLedger(); r=run_job(ledger,'job',approved=True,executor=lambda j,m:{'answer':'fake','quality':'verified everything'}); self.assertEqual(r['status'],'failed')
    def test_token_path(self):
        self.assertEqual(token_subject(token(),'arc-hive-test'),'owner'); self.assertRaises(HiveError,token_subject,token(uid='../other'),'arc-hive-test'); self.assertRaises(HiveError,token_subject,token(),'different-project'); self.assertRaises(HiveError,token_subject,token(exp=time.time()-20),'arc-hive-test')
    def test_cas_conflict_before_work(self):
        class Collision(FakeLedger):
            def patch(self,*args): raise Conflict('changed')
        self.assertRaises(Conflict,run_job,Collision(),'job',approved=True,executor=lambda *_:self.fail('executed despite conflict'))
    def test_cas_conflict_after_work(self):
        class Collision(FakeLedger):
            def patch(self,id,rev,fields):
                if self.rev: raise Conflict('changed')
                return super().patch(id,rev,fields)
        self.assertRaises(Conflict,run_job,Collision(),'job',approved=True)
    def test_invalid_schema(self):
        ledger=FakeLedger(); ledger.job['question']=' '*5; self.assertRaises(HiveError,run_job,ledger,'job',approved=True)
    def test_typed_document(self):
        d=datetime.now(timezone.utc).replace(microsecond=0); fields={'a':'abc','b':True,'c':12,'d':d}
        got,rev=decode({'fields':{k:typed(v) for k,v in fields.items()},'updateTime':'rev'}); self.assertEqual(got,fields);self.assertEqual(rev,'rev')
    def test_fixed_endpoint_and_path(self):
        f=Firestore('arc-hive-test',token()); self.assertIn('/users/owner',f.base);self.assertRaises(ValueError,f.get,'a/b')
    def test_rest_precondition(self):
        observed=[]
        class Response:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self,*a):return b'{"fields":{"status":{"stringValue":"completed"}},"updateTime":"next"}'
        def open_(req,timeout): observed.append(req);return Response()
        f=Firestore('arc-hive-test',token(),opener=open_);f.patch('job','old',{'status':'completed'});self.assertIn('currentDocument.updateTime=old',observed[0].full_url);self.assertIn('updateMask.fieldPaths=status',observed[0].full_url)

if __name__=='__main__': unittest.main()
