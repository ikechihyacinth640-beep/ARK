import tempfile, unittest
from pathlib import Path
from datetime import timedelta
from hive_local import LocalLedger
from hive import run_job, HiveError, Conflict, utcnow

class LocalHiveTest(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'ledger.sqlite3';self.a=LocalLedger(self.path)
    def tearDown(self):self.tmp.cleanup()
    def test_persistence(self):
        job=self.a.enqueue('17*6','arithmetic');b=LocalLedger(self.path);run_job(b,job,approved=True);c=LocalLedger(self.path);self.assertEqual(c.get(job)[0]['answer'],'102');self.assertEqual(c.get(job)[0]['quality'],'exact')
    def test_claim_race(self):
        job=self.a.enqueue('1+1','arithmetic'); _,rev=self.a.get(job);b=LocalLedger(self.path);self.a.patch(job,rev,{'status':'running','worker':'one','leaseUntil':utcnow()+timedelta(minutes=2)});self.assertRaises(Conflict,b.patch,job,rev,{'status':'running','worker':'two','leaseUntil':utcnow()+timedelta(minutes=2)})
    def test_cannot_skip(self):
        job=self.a.enqueue('1+1','arithmetic');_,rev=self.a.get(job);self.assertRaises(Conflict,self.a.patch,job,rev,{'status':'completed','answer':'2','quality':'exact'})
    def test_memory(self):
        note=self.a.note('Prefer concise answers');self.assertEqual(LocalLedger(self.path).memory('concise please'),['Prefer concise answers']);self.assertTrue(self.a.delete_note(note));self.assertFalse(self.a.memory('concise'))
    def test_cancel(self):
        job=self.a.enqueue('Test');_,rev=self.a.get(job);self.a.patch(job,rev,{'status':'cancelled'});self.assertRaises(Conflict,run_job,self.a,job,approved=True)
    def test_no_mutation_during_lease(self):
        job=self.a.enqueue('Test');_,rev=self.a.get(job);_,rev=self.a.patch(job,rev,{'status':'running','worker':'one','leaseUntil':utcnow()+timedelta(minutes=2)});self.assertRaises(Conflict,self.a.patch,job,rev,{'status':'cancelled'});self.assertRaises(HiveError,self.a.patch,job,rev,{'status':'completed','answer':'test','quality':'model','question':'changed'})
    def test_file_permissions(self):self.assertEqual(self.path.stat().st_mode&0o777,0o600)

if __name__=='__main__':unittest.main()
