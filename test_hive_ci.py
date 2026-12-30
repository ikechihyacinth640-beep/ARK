import json,tempfile,unittest
from pathlib import Path
from hive_ci import read_run,save_receipt,REPO,WORKFLOWS
from hive import HiveError

SHA='a'*40

def stub(**overrides):
    payload={'id':123,'repository':{'full_name':REPO},'head_sha':SHA,'path':WORKFLOWS['hive'],'head_branch':'main','event':'push','status':'completed','conclusion':'success'};payload.update(overrides)
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,*args):return json.dumps(payload).encode()
    def opener(req,timeout):
        if req.full_url!=f'https://api.github.com/repos/{REPO}/actions/runs/123':raise Exception('unexpected request')
        return Response()
    return opener

class CIReceiptTest(unittest.TestCase):
    def test_success(self):self.assertTrue(read_run(123,SHA,'hive',opener=stub())['verified_success'])
    def test_pending_failure(self):
        for change in ({'status':'in_progress','conclusion':None},{'conclusion':'failure'}):
            r=read_run(123,SHA,'hive',opener=stub(**change));self.assertFalse(r['verified_success']);self.assertRaises(HiveError,save_receipt,r)
    def test_binding(self):
        for change in ({'id':124},{'repository':{'full_name':'other/repo'}},{'head_sha':'b'*40},{'path':'other.yml'},{'head_branch':'other'},{'event':'pull_request'}):
            self.assertRaises(HiveError,read_run,123,SHA,'hive',opener=stub(**change))
    def test_receipt_persistence(self):
        r=read_run(123,SHA,'hive',opener=stub());
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(save_receipt(r,tmp),'saved');self.assertEqual(save_receipt(r,tmp),'already_recorded');p=Path(tmp)/'hive-123.json';self.assertEqual(p.stat().st_mode&0o777,0o600);self.assertEqual(json.loads(p.read_text()),r)

if __name__=='__main__':unittest.main()
