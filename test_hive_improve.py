import tempfile,unittest
from pathlib import Path
from hive_improve import PolicyStore,route,assess,HOLDOUT,identity_for

class Improvement(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'policy.sqlite3';self.s=PolicyStore(self.path)
    def tearDown(self):self.tmp.cleanup()
    def test_approval(self):self.assertRaises(PermissionError,self.s.cycle);self.assertEqual(self.s.active()['profile'],'baseline')
    def test_cycles(self):
        result=self.s.cycle(2,approved=True);self.assertEqual(result['active']['profile'],'exact_arithmetic_and_literal');self.assertEqual(len(result['rounds']),2);self.assertTrue(all(r['status']=='accepted' for r in result['rounds']));self.assertEqual(PolicyStore(self.path).active()['version'],3)
    def test_converges(self):self.s.cycle(2,approved=True);self.assertEqual(self.s.cycle(3,approved=True)['rounds'][0]['status'],'converged')
    def test_rollback(self):
        self.s.cycle(2,approved=True);self.assertRaises(PermissionError,self.s.rollback,1);self.assertEqual(self.s.rollback(1,approved=True)['profile'],'baseline');self.assertEqual(len(self.s.history()),4)
    def test_exact_routes(self):
        p='exact_arithmetic_and_literal';self.assertEqual(route(p,'What is 21 times 4?'),'84');self.assertEqual(route(p,'Return exactly the word amber'),'amber');self.assertIsNone(route(p,'What is 1/0?'));self.assertIsNone(route(p,'What is the capital of Nigeria?'));self.assertEqual(assess(p,HOLDOUT)['false_exact'],0)
    def test_identity(self):
        s=identity_for('Who created you?');self.assertIn('ChatGPT/Codex assisted',s);self.assertIn('not GPT',s);self.assertIsNone(identity_for('write a story about ChatGPT'))
    def test_round_limit(self):self.assertRaises(ValueError,self.s.cycle,4,approved=True)

if __name__=='__main__':unittest.main()
